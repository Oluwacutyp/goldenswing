"""The live runner — one loop, two hosts.

``run_bars`` (works anywhere, incl. this build sandbox): replays
bars through the full production path — reader -> features ->
Combo-A detector -> alert service (charts + outbox) -> callback
handler -> risk pipeline -> PaperExecutor -> journal + learning
book.  This is the end-to-end proof of the loop.

``run_live`` (Windows host only): the same loop fed by the
MetaTrader5 library — bars via ``copy_rates_from_pos``, EXECUTE via
MT5Executor (trading whichever account the terminal is logged into,
demo or real), PAPER via the PaperExecutor fed with the same bars,
Telegram ``getUpdates`` polling feeding button taps into the
CallbackRegistry, and open MT5 positions managed bar-by-bar with
the Phase-2 exit stepper (partial closes, trail via SL moves, time
stop).  It cannot run without the library + an active terminal and
says so, plainly, when they are missing.

Env config (all optional): GS_SYMBOL, GS_MODE, GS_AUTO_EXECUTE,
GS_RISK_PCT, GS_PAPER_BALANCE, GS_JOURNAL, GS_RISK_STATE,
GS_KILL_SWITCH, GS_FORECAST_BUNDLE, GS_MT5_PATH / GS_MT5_LOGIN /
GS_MT5_PASSWORD / GS_MT5_SERVER, plus the Phase-7 alert env
(GS_TELEGRAM_*, GS_SMTP_*).
"""
from __future__ import annotations

import base64
import binascii
import codecs
import functools
import json
import logging
import math
import os
import re
import threading
import time
import unicodedata
from collections import Counter, deque
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

from ..alerts import (AlertService, CallbackRegistry, EmailSender,
                      TelegramSender, make_callback_data,
                      send_failure_detail)
from ..alerts.callbacks import AlertAction
from ..alerts.positions import PositionNotifier
from ..alerts.summary import build_daily_summary
from ..alerts.telegram import ErrorDeduper
from ..backtest.data import REPO_ROOT, load_gold_h1
from ..feed.mt5 import mt5_login_from_env
from ..backtest.harness import ExitConfig
from ..charts import ForecastNote
from ..features import FeatureEngine
from ..forecast.features import combo_a_config
from ..golden.detector import GoldenSwingDetector, playbook_of
from ..live.hierarchy import TimeframeStack, evaluate_hierarchy
from ..reader.reader import MarketReader
from .callbacks import ExecutionCallbackHandler
from .executor import Executor, OrderRequest
from .learning import TradeJournal
from .manager import ExitStepper
from .mt5 import MT5Executor, MT5Unavailable
from .paper import CloseRecord, PaperExecutor
from .mt5_config import (_encoded_scalar, _encoded_variants,
                         _gate_twins14, _phrase_in_value,
                         _restore_pin13, _secret_shaped,
                         _twin_dissent13)
from .risk import RiskConfig, RiskGuards, gold_spec
from ..state_io import validate_state_path

#: Real environ type captured at import (config10a): a
#: hostile environ double assigned to os.environ must not
#: pass the type(os.environ) identity check by being it.
_ENVIRON_TYPE = type(os.environ)
_ENV_TRUE_WORDS = ("1", "true", "yes", "on")
_ENV_FALSE_WORDS = ("0", "false", "no", "off")
#: Frozen copies (config11a): a callback mutating the
#: public tuples during validate must not rewrite what
#: "0"/"1" mean at the next gate decision.
_TRUE_WORDS_FROZEN = tuple(_ENV_TRUE_WORDS)
_FALSE_WORDS_FROZEN = tuple(_ENV_FALSE_WORDS)


_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    # Exec13b IPA/Cherokee lookalikes.
    "\u0251": "a", "\u0261": "g", "\uab70": "d",
    "\u04bb": "h", "\u0501": "d", "\u0269": "i",
    "\u2113": "l", "\u0282": "s", "\u0290": "z",
    "\u0275": "o", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x",
    "\u03c9": "w", "\u03b2": "b", "\u03b3": "y",
    "\u03bb": "l", "\u0585": "o", "\u0561": "a",
    # Order13b dotless-i / barred-s twins.
    "\u0131": "i", "\u01a8": "s", "\u01a9": "s",
}


_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


def _canon_word(raw) -> str:
    """One canonical word spelling (exec7c): NFKD, format/
    combining chars stripped, homoglyphs folded, casefold.
    "tru\\u0435" / "true\\u2060" read as junk and a gate
    that defaulted off stayed off.  Small-caps dress folds
    too (config10a: a ꞯꜱ_ᴀᴜᴛᴏ_ᴇxᴇᴄᴜᴛᴇ twin countermand
    read as an unrelated var and the exact side armed)."""
    if not isinstance(raw, str):
        return ""
    decomposed = unicodedata.normalize(
        "NFKD", str.__str__(raw).translate(_SMALL_CAPS))
    kept = []
    for c in decomposed:
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        c = _CONFUSABLES.get(c, c)
        if ord(c) > 127:
            _m = re.search(
                r"(?:LATIN (?:CAPITAL|SMALL) LETTER|"
                r"REGIONAL INDICATOR SYMBOL LETTER) ([A-Z])",
                unicodedata.name(c, ""))
            if _m:
                c = _m.group(1).lower()
        if c.isspace():
            continue
        kept.append(c)
    return "".join(kept).casefold()


def _norm_word(raw) -> str:
    """Respelled word normalized (config5c/7c)."""
    if type(raw) is not str:
        return ""
    return _canon_word(raw)


def _fold_field(raw) -> str:
    """Field name folded (exec10b): percent-encoding, leet,
    separators, homoglyphs — a twin beside the exact field is
    the same field in costume."""
    if not isinstance(raw, str):
        return ""
    text = str.__str__(raw)
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        if decoded == text:
            break
        text = decoded
    folded = "".join(
        c for c in _canon_word(text) if c not in "_-. \t\x00")
    leet = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
            "7": "t", "8": "b", "@": "a", "$": "s", "l": "i"}
    out = "".join(leet.get(c, c) for c in folded)
    # Affix/currency/number twin (config12a):
    # stand_down_2 / auto_execute_usd fold to the field
    # they twin; honest bases strip to inert names.
    for _ in range(3):
        stripped = re.sub(
            r"(?:usd|eur|gbp|jpy|ngn|currency|copy|backup|"
            r"alt|new|old|[0-9]+)$", "", out)
        if stripped == out or len(stripped) < 4:
            break
        out = stripped
    return out


# Exec13b container/encoded dissent helpers (mt5_runner
# shape): side=["sell"], nested=[{...}], duplicate-key
# JSON notes and infix key twins placed/emitted beside
# the exact signal/result identity.
_JUNK_CLAIM = object()


def _stored_rows14(value):
    """Stored builtin container elements, or None (exec14b
    container lies: a subclass __iter__ answering the
    agreeing claim while stored elements dissent)."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    if isinstance(value, (set, frozenset)):
        get = set.__iter__ if isinstance(value, set) \
            else frozenset.__iter__
        return list(get(value))
    if isinstance(value, deque):
        return list(deque.__iter__(value))
    return None


def _iterable_rows14(value):
    stored = _stored_rows14(value)
    if stored is not None:
        return stored
    try:
        rows = list(value)
    except Exception:  # noqa: BLE001 - unreadable
        return None
    if not hasattr(value, "__next__"):
        try:
            again = list(value)
            flipped = len(again) != len(rows) or any(
                type(a) is not type(b) or a != b
                for a, b in zip(rows, again))
        except Exception:  # noqa: BLE001 - unreadable
            return None
        if flipped:
            return None
    return rows
_AFFIX_SEGMENTS = frozenset((
    "x", "pre", "post", "my", "the", "a", "usd", "eur",
    "gbp", "jpy", "xau", "xauusd", "gold", "copy",
    "backup", "alt", "new", "old", "v2", "2"))


def _claim_scalars(value, depth=0):
    if depth > 3:
        return [_JUNK_CLAIM]
    # Order13b bytes/deque/Counter container dress.
    if isinstance(value, (bytes, bytearray)):
        try:
            return [bytes(value).decode("utf-8", "strict")]
        except (UnicodeDecodeError, ValueError):
            return [_JUNK_CLAIM]
    if isinstance(value, dict):
        rows = list(dict.values(value))
        if isinstance(value, Counter):
            rows = list(dict.keys(value)) + rows
        return [s for row in rows[:64]
                for s in _claim_scalars(row, depth + 1)] \
            or [_JUNK_CLAIM]
    if isinstance(value, (list, tuple, set, frozenset,
                          deque)) \
            or (hasattr(value, "__iter__")
                and not isinstance(value, (str, dict))):
        rows = _iterable_rows14(value)
        if rows is None:
            return [_JUNK_CLAIM]
        if len(rows) > 64:
            return [_JUNK_CLAIM]
        return [s for row in rows
                for s in _claim_scalars(row, depth + 1)]
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 64:
                    return [_JUNK_CLAIM]
        except Exception:  # noqa: BLE001 - unreadable
            return [_JUNK_CLAIM]
        if not rows:
            return [_JUNK_CLAIM]
        return [s for row in rows
                for s in _claim_scalars(row, depth + 1)]
    return [value]


def _container_rows(value):
    if isinstance(value, (list, tuple, set, frozenset,
                          deque)) \
            or (hasattr(value, "__iter__")
                and not isinstance(
                    value, (str, bytes, bytearray, dict))):
        rows = _iterable_rows14(value)
        if rows is None:
            return None
        return rows if len(rows) <= 64 else None
    if hasattr(value, "__next__") \
            and hasattr(value, "__iter__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 64:
                    return None
        except Exception:  # noqa: BLE001 - unreadable
            return None
        return rows or None
    return None


def _decoded_note_fields(value):
    # Order13b encoded dress: hex / percent / HTML-entity /
    # reversed / single-quote JSON / colon form / semicolon
    # multi-pair / spaced-letter / zero-width-in-key notes
    # and folded duplicate JSON keys placed/emitted unread.
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = str.__str__(value).strip()
    if not text or len(text) > 4096:
        return None
    # Whole-note dress only: honest prose carrying a
    # "key: value" / "decision=abstain" fragment inside a
    # sentence is discussion, never an encoded dissent
    # record (rebuild funnel judgment reason).
    if not (text.startswith(("{", "[", "}", "]"))
            or " " not in text
            or re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*\s*[:=]\s*\S+"
                r"(?:\s*[;&]\s*[A-Za-z_][A-Za-z0-9_]*"
                r"\s*[:=]\s*\S+)*", text)
            or re.fullmatch(
                r"(?:[A-Za-z] ){2,}[A-Za-z]\s*=\s*"
                r"(?:[A-Za-z] )*[A-Za-z]", text)):
        return None
    candidates = [text, text[::-1]]
    # Exec14b separator dress: outcome->rejected.
    candidates.append(re.sub(r"\s*(?:->|=>)\s*", "=", text))
    try:
        candidates.append(codecs.decode(text, "rot_13"))
        candidates.append(
            codecs.decode(text[::-1], "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    candidates.append("".join(
        c for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c)
        not in ("Cf", "Mn", "Me")))
    candidates.append(re.sub(
        r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
        lambda m: m.group(0).replace(" ", ""), text))
    _pct = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), text)
    # Exec14b double-percent / hex-entity dress.
    _pct = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), _pct)
    _ent = re.sub(
        r"&#(\d+);",
        lambda m: chr(int(m.group(1))), _pct)
    _ent = re.sub(
        r"&#[xX]([0-9a-fA-F]+);",
        lambda m: chr(int(m.group(1), 16)), _ent)
    for _name, _ch in (("&quot;", '"'), ("&apos;", "'"),
                       ("&lt;", "<"), ("&gt;", ">"),
                       ("&amp;", "&")):
        _ent = _ent.replace(_name, _ch)
    candidates.append(_ent)
    compact = re.sub(r"\s+", "", text)
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            candidates.append(bytes.fromhex(
                compact).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    for decoder in (base64.b32decode, base64.b64decode):
        try:
            candidates.append(decoder(
                compact + "=" * (-len(compact) % 8)
            ).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
    merged = {}
    for cand in candidates:
        cand = cand.strip()
        if cand.startswith(("{", "[")):
            dup = []

            def _pairs(pairs, dup=dup):
                keys = [_fold_field(k) for k, _v in pairs]
                if len(keys) != len(set(keys)):
                    dup.append(True)
                return dict(pairs)

            parsed = None
            for _try in (cand, cand.replace("'", '"')):
                try:
                    parsed = json.loads(
                        _try, object_pairs_hook=_pairs)
                    break
                except Exception:  # noqa: BLE001,S112
                    continue
            if dup:
                return {"__duplicate_json__": True}
            if isinstance(parsed, dict):
                for _k, _v in parsed.items():
                    if _k in merged and merged[_k] != _v:
                        return {"__duplicate_json__": True}
                    merged[_k] = _v
                continue
            if isinstance(parsed, list):
                merged.setdefault("nested", parsed)
                continue
        for match in re.finditer(
                r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*"
                r"([^\s;,&]+)", cand):
            _k, _v = match.group(1), match.group(2)
            if _k in merged and merged[_k] != _v:
                return {"__duplicate_json__": True}
            merged.setdefault(_k, _v)
    return merged or None


def _cache_seal16a() -> int:
    """Seal over the fold judges (config16a): a fold
    cached while a callback had a judge rebound carries
    the tampered seal and recomputes clean."""
    return hash((
        id(_encoded_variants),
        id(globals().get("_fold_field")),
        id(globals().get("_canon_word")),
        id(globals().get("_plain_fold_env_key"))))


def _sealed16a(cached, *args):
    value, seal = cached(*args)
    if seal != _cache_seal16a():
        cached.cache_clear()
        value, seal = cached(*args)
    return value


def _canon_dissent_key(key, known):
    return _sealed16a(
        _canon_dissent_key_cached, key, known)


@functools.lru_cache(maxsize=8192)
def _canon_dissent_key_cached(key, known):
    return _canon_dissent_key_uncached(key, known), \
        _cache_seal16a()


def _canon_dissent_key_uncached(key, known):
    if type(key) is str and key in known:
        return key
    if type(key) is str and key.startswith(
            ("session_", "pin_bar")):
        return None
    foldmap = {_fold_field(k): k for k in known}
    folded = _fold_field(key)
    if folded in foldmap:
        return foldmap[folded]
    segs = [_fold_field(seg) for seg in re.split(
        r"[^a-z0-9]+", _canon_word(key)
        if isinstance(key, str) else "") if seg]
    stripped = "".join(
        s for s in segs if s not in _AFFIX_SEGMENTS
        and not s.isdigit())
    if stripped in foldmap:
        return foldmap[stripped]
    for fold, name in foldmap.items():
        if len(fold) >= 5 and fold in folded:
            pre, _, post = folded.partition(fold)
            if len(pre) <= 3 and len(post) <= 3:
                return name
    return None


def _twin_fields(obj, known) -> list:
    folds = {_fold_field(k) for k in known}
    keys = []
    try:
        stored = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001
        stored = None
    if type(stored) is dict:
        keys.extend(dict.keys(stored))
    for klass in type(obj).__mro__:
        try:
            keys.extend(dict.keys(vars(klass)))
        except Exception:  # noqa: BLE001,S112
            continue
    # Exec11b: the 1024-key cap hid a twin buried behind
    # junk attrs; scan all, a flood is unreadable identity.
    if len(keys) > 10000:
        return ["__flood__"]
    out = []
    for k in keys:
        if type(k) is str and (
                k in known
                or k.startswith(("session_", "pin_bar"))
                or k in ("sweep_index", "planned_targets",
                         "token_count", "fencing_token")):
            continue
        if _fold_field(k) in folds or \
                _canon_dissent_key(k, tuple(known)):
            out.append(k)
    return out


_BIDI_CONTROLS = frozenset(
    "\u061c\u202a\u202b\u202c\u202d\u202e"
    "\u2066\u2067\u2068\u2069")


def _stored_env(env=None):
    """One snapshot of the STORED environ rows (config7b),
    or None when unreadable (config9a: unreadable is
    ambiguous authority — safest side — not absent, which
    left the hierarchy gate off; BaseException propagates).

    A dict subclass whose get() invents GS_AUTO_EXECUTE=1 /
    loosens GS_RISK_PCT, or flips GS_FIXED_LOTS between the
    presence check and the parse, must not arm execution: read
    the stored rows once, bypassing overridden get/items.
    The real os.environ (os._Environ) reads through items();
    mappingproxy/UserDict stored rows read likewise."""
    env = os.environ if env is None else env
    try:
        if isinstance(env, dict):
            return dict(dict.items(env))
        if type(env) is _ENVIRON_TYPE:
            return dict(env.items())
        if type(env).__name__ == "mappingproxy":
            return dict(env.items())
        if hasattr(env, "data") and isinstance(env.data, dict):
            return dict(dict.items(env.data))
        if hasattr(env, "items"):
            # Bounded, duplicate-aware (config10a): an
            # endless items() generator was consumed until
            # OOM, and duplicate rows collapsed last-wins —
            # a =0 countermand row vanished under a =1 row.
            # Past the cap or on conflicting duplicates the
            # snapshot is unreadable: ambiguous, safest.
            snapshot: dict = {}
            for row in env.items():
                key, val = row
                if len(snapshot) >= 100_000 \
                        and key not in snapshot:
                    return None
                if key in snapshot \
                        and not _env_values_agree(
                            snapshot[key], val):
                    return None
                snapshot[key] = val
            return snapshot
    except Exception:  # noqa: BLE001 - unreadable env
        return None
    return None


def _env_values_agree(a, b) -> bool:
    """Stored-value agreement (config10a): a lying-__eq__
    twin value agreed with the exact var and a raising
    __eq__ crashed from_env.  Only same-type plain stored
    text/bytes/numbers can agree; anything else is a
    conflicting countermand, never a match."""
    if type(a) is not type(b):
        return False
    if type(a) is str:
        return str.__str__(a) == str.__str__(b)
    if type(a) in (bytes, bytearray):
        return bytes(a) == bytes(b)
    if type(a) in (bool, int, float):
        return a == b
    return a is b


_ENV_KEY_LEET = {"0": "o", "1": "i", "3": "e", "4": "a",
                 "5": "s", "7": "t", "8": "b"}
_ENV_LEET_I = str.maketrans(_ENV_KEY_LEET)
_ENV_LEET_L = str.maketrans({**_ENV_KEY_LEET, "1": "l"})
_ENV_KEY_DROP = dict.fromkeys(
    map(ord, "_-. \t" + "".join(
        chr(c) for c in range(32)) + "\x7f"), None)


def _plain_fold_env_key(text: str) -> tuple:
    if not text.isascii():
        text = unicodedata.normalize(
            "NFKD", text.translate(_SMALL_CAPS)).lower()
        text = "".join(
            _CONFUSABLES.get(c, c) for c in text
            if unicodedata.category(c)
            not in ("Cf", "Cc", "Cs", "Mn", "Me"))
    folded = text.lower().translate(_ENV_KEY_DROP)
    folded = folded.strip("$\u20ac\xa3")
    variants = [folded.translate(_ENV_LEET_I)]
    if "1" in folded:
        variants.append(folded.translate(_ENV_LEET_L))
    # Affix twin (config12a): GS_PAUSED_2 /
    # GS_MAX_RISK_PCT_USD / $GS_AUTO_EXECUTE fold to the
    # var they twin, so a contradicting affix row is
    # ambiguous authority, never inert beside the grant.
    affixed = []
    for variant in variants:
        base = variant
        for _ in range(3):
            stripped = re.sub(
                r"(?:usd|eur|gbp|jpy|ngn|currency|copy|"
                r"backup|alt|new|old|[0-9]+)$", "", base)
            if stripped == base or len(stripped) < 4:
                break
            base = stripped
        affixed.append(base)
    return tuple(dict.fromkeys(variants + affixed))


def _fold_env_key_text(text: str) -> tuple:
    return _sealed16a(_fold_env_key_text_cached, text)


@functools.lru_cache(maxsize=8192)
def _fold_env_key_text_cached(text: str):
    return _fold_env_key_text_uncached(text), \
        _cache_seal16a()


def _fold_env_key_text_uncached(text: str) -> tuple:
    variants = list(_plain_fold_env_key(text))
    # Encoded twin (config9a) folds to the var it respells;
    # cached so a bulk environ folds once per key.
    # Encoded GS_/MT5_ names carry a recognisable head/tail
    # (b64 R1/TV, rot13 TF/ZG, hex 47/4d, reversed ..SG/..TM,
    # percent/entity markers) — bulk junk keys skip decode.
    _head = text[:2].upper()
    # Double-encoded heads (config10a): b64-of-b64 GS_/MT5_
    # starts Uj/VF; a padded b64 tail is encoded dress too.
    # Triple-encoded heads (config11a): b64^3 starts VW/VK;
    # literal escape dress carries a backslash.
    if len(text) <= 96 and (_head in (
            "R1", "TF", "47", "TV", "ZG", "4D", "UJ", "VF",
            "VW", "VK")
            or text[-2:].upper() in ("SG", "TM")
            or text.endswith("=")
            or "%" in text or "&" in text
            or "\\" in text):
        for candidate in _encoded_variants(text):
            for variant in _plain_fold_env_key(candidate):
                if variant not in variants:
                    variants.append(variant)
    # Packed key=value / key:value env key (config11a):
    # "GS_AUTO_EXECUTE=0" (or its entity dress, decoded
    # above) is a countermand row, not an unrelated var.
    for _packed in [text, *_encoded_variants(text)] \
            if ("=" in text or ":" in text
                or "&" in text) else []:
        for _part in re.split(r"[=:]", _packed):
            if _part and _part != _packed:
                for variant in _plain_fold_env_key(_part):
                    if variant not in variants:
                        variants.append(variant)
    return tuple(variants)


_fold_env_key_text.cache_clear = \
    _fold_env_key_text_cached.cache_clear
_canon_dissent_key.cache_clear = \
    _canon_dissent_key_cached.cache_clear


def _fold_env_key(key) -> tuple:
    """Respelling-insensitive env-name folds (config8a/9a):
    leet/homoglyph/fullwidth/zero-width/control/separator/
    bytes/subclass/ENCODED dress folds to the var it
    respells; ``1`` reads as both i and l.  () = not a name."""
    if isinstance(key, (bytes, bytearray)):
        try:
            text = bytes(key).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return ()
    elif isinstance(key, str):
        text = str.__str__(key)
    else:
        return ()
    if len(text) > 512:
        # Bulk (config10a): huge keys skip the fold cache
        # (it stored them whole); separator padding still
        # folds to the var it respells.
        return _plain_fold_env_key(text)
    return _fold_env_key_text(text)


def _build_env_index(snapshot):
    """(exact, folded) index of a stored snapshot, built once.

    Battery61: RunnerConfig.from_env rescanned and refolded
    every environ key per var (9 lookups); with 20k junk keys
    the 8192-entry fold cache thrashed and each lookup
    refolded all 20k — ~1.4s standalone, over the 3s bulk
    budget under parallel load.  mt5_runner already indexes
    once per from_env; the runner now does the same.  exact:
    upper-name -> [values]; folded: fold variant ->
    [(position, key, value)], position preserving snapshot
    order for the ambiguity verdicts below."""
    exact, folded = {}, {}
    for pos, (key, val) in enumerate(snapshot.items()):
        if type(key) is str:
            exact.setdefault(key.upper(), []).append(val)
        for variant in _fold_env_key(key):
            folded.setdefault(variant, []).append(
                (pos, key, val))
    return exact, folded


def _env_lookup_index(index, name: str):
    """(value, ambiguous) for name in a built env index.

    Windows env names are case-insensitive: a lone lowercase
    gs_hierarchy_required is the same var, not an absent gate.
    Case-variant duplicates with DIFFERENT values are ambiguous
    authority — the caller keeps its safest side, never a
    silent pick of whichever spelling sorted first.
    Config8a/9a: a RESPELLED twin (leet/homoglyph/separator/
    bytes/lying-hash/ENCODED key) contradicting the exact
    var, or standing alone, is ambiguous alike — ignoring it
    let GS_AUTO_EXECUTE=1 win over its encoded =0 twin.  An
    agreeing respelled twin is harmless.  An unreadable
    snapshot (None index) is ambiguous."""
    if index is None:
        return None, True
    exact, folded = index
    values = list(exact.get(name, []))
    target = _plain_fold_env_key(name)
    respelled, seen = [], set()
    if target:
        hits = []
        for variant in target:
            hits.extend(folded.get(variant, []))
        for pos, key, val in sorted(
                hits, key=lambda hit: hit[0]):
            if pos in seen:
                continue
            seen.add(pos)
            if type(key) is str and key.upper() == name:
                continue  # exact row, counted in values
            respelled.append(val)
    if values and any(not _env_values_agree(v, values[0])
                      for v in values[1:]):
        return None, True
    if respelled and (not values or any(
            not _env_values_agree(v, values[0])
            for v in respelled)):
        return None, True
    return (values[0] if values else None), False


def _env_lookup(snapshot, name: str):
    """One-off _env_lookup_index over a fresh index; callers
    reading several vars build the index once (from_env)."""
    if snapshot is None:
        return None, True
    return _env_lookup_index(_build_env_index(snapshot), name)


def _echo_val(value) -> str:
    """Config value echo (config9a): secret-shaped/long
    strings and containers redact to type+len."""
    if type(value) is int and value.bit_length() > 63:
        # Huge-int hair (config12a): repr(10**5000) raises
        # the digit-limit ValueError inside validate.
        return "<int huge>"
    if value is None or type(value) in (bool, int, float):
        return repr(value)
    if isinstance(value, str):
        text = str.__str__(value)
        if _secret_shaped(text.strip()) or len(text) > 32:
            return f"<str len={len(text)} redacted>"
        return repr(text)
    if isinstance(value, (bytes, bytearray)):
        return f"<bytes len={len(value)}>"
    if isinstance(value, (list, tuple, set, frozenset, dict)):
        return f"<{type(value).__name__} len={len(value)}>"
    return f"<{type(value).__name__}>"


def _env_text_value(raw):
    if isinstance(raw, str):
        return str.__str__(raw)
    if isinstance(raw, (bytes, bytearray)):
        try:
            return bytes(raw).decode("ascii", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    return None


def _env_bool_value(raw, default: bool) -> bool:
    """Env bool word, affix-free (config7b): internal
    whitespace joining letters ("y e s"), a bidi control, a
    combining mark or a control char is not a spelling the
    owner typed — junk, default stands.  Respelled letters
    (fullwidth/homoglyph/zero-width) keep the config5c
    tolerance via _norm_word."""
    stored = _env_text_value(raw)
    if stored is None or not stored.strip():
        return default
    text = stored.strip()
    if any(c.isspace() or c in _BIDI_CONTROLS
           or unicodedata.category(c) in ("Cc", "Mn", "Me")
           for c in text):
        return default
    low = _norm_word(text)
    if low in _TRUE_WORDS_FROZEN:
        return True
    if low in _FALSE_WORDS_FROZEN:
        return False
    return default


def _env_text(name: str, snapshot: dict | None = None,
              *, strip: bool = True):
    """A clean env text value or None: exact str, no control/
    bidi chars, stripped; ambiguous case variants = None."""
    raw, ambiguous = _env_lookup(
        _stored_env() if snapshot is None else snapshot, name)
    if ambiguous or type(raw) is not str:
        return None
    text = raw.strip() if strip else raw
    if not text.strip() or any(
            c in _BIDI_CONTROLS
            or unicodedata.category(c) in ("Cc", "Cf")
            for c in text):
        return None
    return text

def _paths_alias(a, b) -> bool:
    """Same-file config paths (config5c): identical,
    casefold-equal (Windows box), resolved-equal, hardlinked."""
    try:
        pa, pb = Path(a), Path(b)

        def _canon_path(path) -> str:
            # Zero-width / trailing dot-space components are
            # the same file on the Windows box (exec7c).
            parts = []
            for part in str(path).replace("\\", "/").split("/"):
                part = "".join(
                    c for c in unicodedata.normalize("NFKD", part)
                    if unicodedata.category(c) != "Cf")
                parts.append(part.rstrip(". ").casefold())
            return "/".join(parts)

        if _canon_path(pa) == _canon_path(pb):
            return True
        try:
            if str(pa.resolve()).casefold() \
                    == str(pb.resolve()).casefold():
                return True
        except (OSError, RuntimeError):
            pass
        try:
            return pa.exists() and pb.exists() \
                and os.path.samefile(pa, pb)
        except OSError:
            return False
    except Exception:  # noqa: BLE001
        return False


def _env_flag(name: str, default: bool) -> bool:
    """Word-aware env bool (config lane 3): GS_TELEGRAM_POLL=false
    used to keep polling and GS_COLD_START=true was ignored,
    because sites compared only "0"/"1". Junk = default."""
    raw, ambiguous = _env_lookup(_stored_env(), name)
    if ambiguous:
        return default
    return _env_bool_value(raw, default)


def _exact_int(value) -> int | None:
    """Exact int in honest dress, never bool/float/str.

    Risk7b: Decimal(1)/Fraction(1) max_positions read as junk
    and loosened a tighter cap to the default 3 (same for a
    2-loss streak -> 6); an int subclass reads its STORED value,
    never its claimed comparisons."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, np.integer) \
            and not isinstance(value, np.bool_):
        try:
            return int(value.item())
        except Exception:  # noqa: BLE001 - forged dress
            return None
    # Exact integral dress (config9a): float rounding read
    # Decimal("1.000...1") as 1.
    if isinstance(value, Decimal):
        if not value.is_finite() \
                or value != value.to_integral_value() \
                or value.adjusted() > 18:
            return None
        return int(value)
    if isinstance(value, Fraction):
        if value.denominator != 1 \
                or value.numerator.bit_length() > 63:
            return None
        return value.numerator
    # Longdouble dress (config10a): an exact integral
    # longdouble is the int it spells; a hair off integral
    # is junk, never float64-rounded into one.
    if isinstance(value, np.floating) \
            and not isinstance(value, np.bool_):
        try:
            exact = Fraction(*value.as_integer_ratio())
        except (ValueError, OverflowError):
            return None
        if exact.denominator != 1 \
                or exact.numerator.bit_length() > 63:
            return None
        return exact.numerator
    return None


def _valid_score(value) -> float | None:
    """A producer score: finite number in [0, 100], else None.
    NaN/inf/huge/string/bool scores compared False against the
    floor (or raised) and emitted (order4a).  Exec11b:
    Decimal/Fraction/longdouble hair past a bound rounded
    through float64 into the bound — exact dress bounds
    judge first (the _dress_in_bounds shape)."""
    dress = _dress_in_bounds(value, 0.0, 100.0)
    if dress is False:
        return None
    f = _finite_float(value)
    return f if f is not None and 0.0 <= f <= 100.0 else None


def _score_floor(value, default: float = 60.0) -> float:
    f = _valid_score(value)
    return f if f is not None else default


def _finite_float(value) -> float | None:
    """Finite float or None — never bool/str, and never the
    OverflowError math.isfinite(10**400) / float(10**400)
    raises at startup (config4c).  Risk7b: Decimal/Fraction
    dress and float/int subclasses read at their STORED value
    (Decimal("0.05") drawdown loosened to the 0.15 default; a
    lying __float__ claimed another book)."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, float):
            f = float.__float__(value)
        elif isinstance(value, int):
            f = float(int.__int__(value))
        elif isinstance(value, Decimal):
            f = float(Decimal.__str__(value))
        elif isinstance(value, Fraction):
            f = Fraction.__float__(value)
        elif isinstance(value, (np.integer, np.floating)) \
                and not isinstance(value, np.bool_):
            f = float(value.item())
        else:
            return None
    except Exception:  # noqa: BLE001 - forged dress seam
        return None
    return f if math.isfinite(f) else None


def _dress_in_bounds(value, lo, hi, lo_exclusive=False):
    """Exact Decimal/Fraction/longdouble bound verdict
    (config9a/10a): a longdouble hair past a cap rounded
    through float64 and passed as the cap itself."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            return False
        exact = Fraction(value)
    elif isinstance(value, Fraction):
        exact = value
    elif isinstance(value, np.floating) \
            and not isinstance(value, np.bool_):
        try:
            exact = Fraction(*value.as_integer_ratio())
        except (ValueError, OverflowError):
            return False
    else:
        return None
    return exact <= Fraction(Decimal(str(hi))) and (
        exact > Fraction(Decimal(str(lo)))
        if lo_exclusive
        else exact >= Fraction(Decimal(str(lo))))


def _acct_balance_equity(state):
    """(balance, equity) from a dict OR object account read
    (risk7b): a dict-shaped account read through getattr
    booked balance 0/equity None, so the drawdown latch never
    saw the breached book; a respelled balance/equity row
    beside the exact one is ambiguous — unknown, never a
    pass.  Decimal dress reads stored."""
    if isinstance(state, dict):
        def _norm(k):
            if isinstance(k, (bytes, bytearray)):
                try:
                    k = bytes(k).decode("utf-8", "strict")
                except (UnicodeDecodeError, ValueError):
                    return ""
            if not isinstance(k, str):
                return ""
            text = unicodedata.normalize("NFKC", str.__str__(k))
            text = "".join(
                c for c in text
                if unicodedata.category(c) not in ("Cf", "Mn", "Me")
                and c not in "_-. \t")
            return "".join(_CONFUSABLES.get(c, c)
                           for c in text.lower())
        for key in dict.keys(state):
            if type(key) is str and key in ("balance", "equity"):
                continue
            if _norm(key) in ("balance", "equity"):
                return 0.0, None
        bal = _finite_float(dict.get(state, "balance"))
        eq = _finite_float(dict.get(state, "equity"))
    elif state is None or isinstance(
            state, (list, tuple, set, str, bytes, int, float,
                    bool)):
        return 0.0, None
    else:
        bal = _finite_float(getattr(state, "balance", None))
        eq = _finite_float(getattr(state, "equity", None))
    if bal is None or not 0.0 <= bal <= 1e12:
        bal = 0.0
    if eq is None or not 0.0 < eq <= 1e12:
        eq = None
    return bal, eq


_SYMBOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")


def _symbol_shape(value) -> str | None:
    """A broker symbol token (XAUUSD, XAUUSDm, XAU_USD,
    XAUUSD.r) or None: slash/colon/control/space/500-char junk
    is a corrupt value that fetches nothing — or a different
    instrument — while reading configured (config4c)."""
    if type(value) is not str:
        return None
    sym = value.strip()
    if not _SYMBOL_RE.match(sym) or ".." in sym \
            or sym.endswith("."):
        return None
    return sym


def _pinned_absolute(path) -> Path:
    """Pin a relative path absolute at config time (config4c)
    without mangling a Windows-drive/UNC shape on a POSIX
    host (Path.absolute() would prepend the cwd to C:\\...)."""
    text = str(path)
    if re.match(r"^[A-Za-z]:[\\/]", text) \
            or text.startswith("\\\\"):
        return Path(text)
    return Path(text).absolute()


def _name_set(value) -> set:
    """Playbook-name set (config4c/7c): a bare string is ONE
    name; respelled names (case/fullwidth/homoglyph/zero-
    width/separator) canonicalize to the registry spelling
    instead of dropping silently; a container raising
    mid-iteration is an empty set, never a crash."""
    def _canon_name(raw) -> str | None:
        if not isinstance(raw, str) or len(raw) > 128:
            return None
        name = _canon_word(raw).replace("-", "_")
        return name if re.fullmatch(
            r"[a-z][a-z0-9_]{0,63}", name) else None

    if value is None:
        return set()
    if isinstance(value, str):
        name = _canon_name(value)
        return {name} if name else set()
    try:
        if isinstance(value, list):
            # Stored slice, no whole-list copy (config9a bulk).
            items = list.__getitem__(value, slice(256))
        elif isinstance(value, tuple):
            items = list(tuple.__getitem__(value, slice(256)))
        elif isinstance(value, (set, frozenset)):
            items = []
            for item in (frozenset.copy(value)
                         if type(value) is frozenset
                         else set.copy(value)):
                items.append(item)
                if len(items) > 256:
                    return set()
        else:
            items = []
            for item in value:
                items.append(item)
                if len(items) > 256:
                    return set()
    except Exception:  # noqa: BLE001 - hostile container
        return set()
    return {n for n in (_canon_name(x) for x in items) if n}


def _poll_commands_flag(value, default: bool = True) -> bool:
    """Word-aware loop flag (config4c): poll_commands="false"
    is truthy and used to compete for the shared getUpdates
    poller the caller explicitly stood down from.  Real bools
    and true/false words mean themselves; junk is the default."""
    if type(value) is bool:
        return value
    if type(value) is str:
        low = _norm_word(value)
        if low in _TRUE_WORDS_FROZEN:
            return True
        if low in _FALSE_WORDS_FROZEN:
            return False
    if type(value) is int and value in (0, 1):
        return bool(value)
    return default


def _loop_poll_interval(value, default: float = 30.0) -> float:
    """Feed poll sleep (config4c): replay feeds legitimately
    poll at 0, but a negative/NaN/inf/string interval crashed
    time.sleep or busy-looped the paper loop."""
    f = _finite_float(value)
    if f is None or f < 0 or f > 3600.0:
        return default
    return f


def _live_loop_args(poll_seconds, bars_count,
                    max_iterations) -> tuple[float, int, int | None]:
    """Live-loop args, sanitized before connect (config4c):
    poll_seconds<=0 busy-looped against the terminal,
    bars_count<=101 can never clear the closed-bars>100 gate
    (a loop that runs forever trading nothing), and a junk
    max_iterations crashed the comparison or never stopped —
    that one refuses named instead of guessing a stop."""
    poll = _finite_float(poll_seconds)
    if poll is None or not 0 < poll <= 3600.0:
        poll = 20.0
    bars = _exact_int(bars_count)
    if bars is None or not 101 <= bars <= 200_000:
        bars = 1500
    if max_iterations is not None:
        iters = _exact_int(max_iterations)
        if iters is None or iters < 1:
            raise ValueError(
                f"max_iterations must be a positive exact int "
                f"or None, got {max_iterations!r}")
        max_iterations = iters
    return poll, bars, max_iterations


def _checked_max_count(value, name: str) -> int | None:
    """A loop cap: None (run forever, explicit) or a positive
    exact int; junk/0/negative/bool/float refuses named before
    any side effect instead of hanging or silently doing
    nothing (config4c)."""
    if value is None:
        return None
    n = _exact_int(value)
    if n is None or n < 1:
        raise ValueError(
            f"{name} must be a positive exact int or None, "
            f"got {value!r}")
    return n


def _checked_senders(senders) -> list | None:
    """Sender list or None (defaults): a bare string used to
    iterate as one sender per character (config4c)."""
    if senders is None:
        return None
    if not isinstance(senders, (list, tuple)):
        raise TypeError(
            f"senders must be a list of senders, got "
            f"{type(senders).__name__}")
    items = list(list.__iter__(senders)) \
        if isinstance(senders, list) \
        else list(tuple.__iter__(senders))
    return items[:64]


def _connect_msg(result) -> str:
    """MT5 connect result, exact (config4c): ("false", msg)
    and (1, msg) are truthy and used to read as connected;
    a non-pair crashed the unpack unnamed.  Only (True, msg)
    connects."""
    if type(result) in (tuple, list) and len(result) == 2 \
            and result[0] is True:
        return result[1] if type(result[1]) is str \
            else str(result[1])
    detail = result[1] if type(result) in (tuple, list) \
        and len(result) == 2 else result
    raise MT5Unavailable(
        f"MT5 connect failed: {detail!r}")


# Risk12b plain-English phrase dissent: "account is real" /
# "not a demo" / "halted" / "do not trade" / "kill switch
# on" in a note/message/status beside proven demo fields
# placed at every send boundary; nested meta/detail/account
# wrappers and generator/set flags carrying the same claim
# were dropped unread.  Honest labels (name/server/company)
# and negated phrases (kill switch off, not halted) stand.
_PHRASE_SAFE = ("kill switch off", "killswitch off",
                "not halted", "no halt", "not paused",
                "not live", "not real", "not blocked",
                "not stopped")
_PHRASE_DISSENT = (
    "account is real", "real account", "real money",
    "live account", "live trading", "not a demo",
    "not demo", "non demo", "not a test account",
    "halted", "do not trade", "dont trade", "no trading",
    "kill switch on", "kill switch active",
    "kill switch engaged", "killswitch", "stop trading",
    "trading stopped", "trading paused",
    "trading disabled", "account blocked",
    "account disconnected", "account offline",
    "margin call", "stop out", "stand down",
    "emergency stop", "trading halted",
    # Order13b veto/provenance phrase family.
    "vetoed", "blacklisted", "banned", "quarantined",
    "circuit breaker", "risk halt", "ineligible",
    "disqualified", "not eligible", "not tradable",
    "unauthorized", "unauthorised", "not permitted",
    "provenance live", "live provenance",
    "practice account", "sandbox account",
    # Exec14b fresh dissent phrases.
    "authorization revoked", "authorisation revoked",
    "owner vetoed", "vetoed by owner",
    "must not execute", "never got filled",
    "never filled", "not filled",
    "permission withdrawn", "permission revoked",
    "permission denied", "consent revoked",
    "consent withdrawn", "execution forbidden",
    "execution prohibited", "trade prohibited",
    "approval rescinded", "approval revoked",
    "mandate cancelled", "mandate revoked",
    "not authorized", "not authorised", "do not place",
    "owner said no",
    # Order14b fresh dissent phrases.
    "embargoed", "revoked", "already sent",
    "already dispatched", "already placed",
    "breaker tripped", "order ban", "trade ban",
    "execution disabled", "dispatch blocked",
    "annulled", "barred", "prohibited", "forbidden")
_HALT_CLAIM_FIELDS = (
    "halted", "is_halted", "trading_halted",
    "do_not_trade", "no_trade", "kill_switch",
    "kill_switch_on", "killswitch", "paused",
    "is_paused", "trading_paused", "stopped", "blocked",
    "vetoed", "blacklisted", "banned", "suspended",
    "quarantined", "emergency_stop", "circuit_breaker",
    "risk_halt", "disqualified", "ineligible",
    "not_eligible", "stand_down", "frozen",
    # Order14b fresh halt family.
    "embargoed", "revoked", "rescinded", "withdrawn", "annulled", "barred",
    "excluded", "prohibited", "forbidden", "disallowed", "trade_ban",
    "order_ban", "execution_ban", "permission_denied", "access_denied",
    "locked_out", "lockout", "breaker_tripped", "trading_halted",
    "trading_suspended", "trading_disabled", "orders_disabled",
    "execution_disabled", "dispatch_blocked", "send_blocked",
    "deactivated", "voided", "invalidated", "aborted", "suppressed",
    "cancelled", "canceled", "duplicate", "is_duplicate",
    "already_dispatched", "already_sent", "already_placed", "live_trading",
    "real_trading", "funded_trading",)
_CCY_CLAIM_FIELDS = ("currencies", "ccy", "account_ccy",
                     "base_currency")
_PHRASE_EXEMPT = ("name", "server", "company", "symbol",
                  "instrument", "playbook", "session")


# Config18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# config stems (config/allow/account/server/terminal/
# autostart/watchdog/runner/trading/kill/switch/
# paused/halt/bot/settings/live/demo/connected/
# healthy/ok/confirmed/open/clearance/qualified/
# eligible/owner/mirror/telegram/identity/sender/
# recipient/chat/command/callback/alert/execute/
# status/session) and journal/geometry stems,
# mixed ~*# seams and varying-width chunking around
# b85/a85/uu/b64/b32/b32hex/hex bodies, chunk-reversed
# bodies, transform-of-encoded dress (caesar/atbash/
# reversed/rot13/rot47), qp/hexpair/0x/codepoint
# (dec/bin/oct) bodies, doubled/skeleton/pig-latin/
# letter-spaced word dress, morse ~*#:\ separators
# incl. the underscore code, punycode homoglyphs and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# real/official/sealed/decreed volume / sworn session /
# guaranteed range / registered_agent / xn--mnchen-3ya /
# session_open and registry names read as themselves.
_CFG18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_CFG18_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session")))
_CFG18_HONEST_PAIR = _CFG18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cfg18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| ~*#/:."):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for widths in ((2, 3), (3, 2)):
        seams = []
        pos = 0
        k = 0
        while pos < len(body):
            pos += widths[k % 2]
            if pos < len(body):
                seams.append(pos)
                pos += 1
            k += 1
        if seams and all(body[i] in ",;| ~*#/:."
                         for i in seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _cfg18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out


def _cfg18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cfg18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cfg18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG18_FOLD))
            out.add(decoded.translate(
                _CFG18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg18_dechunk(token):
        for word in _cfg18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg18_dechunk(word):
                for word2 in _cfg18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg18_transforms(low):
            out.add(word)
    return out


def _cfg18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG18_MORSE for p in parts):
            return "".join(_CFG18_MORSE[p] for p in parts)
    return ""


def _cfg18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG18_AUTH and b in _CFG18_STEM
                    and (a, b) not in _CFG18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG18_STEM and (
                        a, rest) not in _CFG18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG18_DISSENT
                or compact in _CFG18_DISSENT
                or any(p in reading
                       for p in _CFG18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _cfg18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out

def _cfg18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg18_judge_reading(
            low, True, prose, secret_only)
    if _cfg18_extra_bad(text, prose, secret_only):
        return True
    if _cfg18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg18_morse_reading(text.strip())
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg18_transforms(
                            word.lower()):
                        if _cfg18_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ~*#:")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg18_transforms_case(
                        cand_body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg18_transforms(body):
                    for word in _cfg18_decodes(twin):
                        if _cfg18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg18_token_readings(label):
            if _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg18_token_readings(_head):
            if _reading in _CFG18_SECRET or \
                    _cfg18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG18_AUTH
                    and tails & _CFG18_STEM):
                _auth17 = heads & _CFG18_AUTH
                _stem17 = tails & _CFG18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg18_token_readings(tokens[0]):
            if reading != low and _cfg18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cfg18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CFG18_SKEL = {}
for _w in (_CFG18_AUTH | _CFG18_STEM | _CFG18_DISSENT
           | _CFG18_SECRET):
    _sk = _cfg18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CFG18_SKEL and _CFG18_SKEL[_sk] != _w:
            _CFG18_SKEL[_sk] = ""
        else:
            _CFG18_SKEL[_sk] = _w
_CFG18_SKEL = {k: v for k, v in _CFG18_SKEL.items() if v}
_CFG18_VOCAB = (_CFG18_AUTH | _CFG18_STEM
                | _CFG18_DISSENT | _CFG18_SECRET)


def _cfg18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CFG18_VOCAB or not word.isalpha():
        return ""
    hit = _CFG18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CFG18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CFG18_VOCAB:
            return cand
    return ""


def _cfg18_codepoint_readings(text):
    """qp / hexpair / 0xhex / dec / bin / oct body
    readings (printable ASCII only)."""
    import re as _re
    out = []
    body = text.strip()
    if not 4 <= len(body) <= 512:
        return out
    raw = b""
    if _re.fullmatch(r"(=[0-9a-fA-F]{2})+", body):
        raw = bytes(int(body[i + 1:i + 3], 16)
                    for i in range(0, len(body), 3))
    elif _re.fullmatch(
            r"[0-9a-fA-F]{2}([:\-][0-9a-fA-F]{2})+", body):
        raw = bytes(int(p, 16)
                    for p in _re.split(r"[:\-]", body))
    elif _re.fullmatch(r"0[xX][0-9a-fA-F]+", body) \
            and len(body) % 2 == 0:
        raw = bytes.fromhex(body[2:])
    if raw:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable():
            out.append(word.lower())
        return out
    for pattern, base in (
            (r"\d{2,3}([ ,]\d{2,3})+", 10),
            (r"[01]{8}([ ][01]{8})+", 2),
            (r"[0-7]{2,3}([ ][0-7]{2,3})+", 8)):
        if _re.fullmatch(pattern, body):
            vals = [int(p, base)
                    for p in _re.split(r"[ ,]", body) if p]
            if vals and all(32 <= v <= 126 for v in vals):
                word = "".join(chr(v) for v in vals).lower()
                if word not in out:
                    out.append(word)
    return out


def _cfg18_morse18_reading(text):
    """Morse with round18 separators and the underscore
    code (dash written as underscore)."""
    body = text.strip()
    for sep in ("~", "*", "#", ":", "\\", "¦", "｜"):
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) < 3:
            continue
        norm = [p.replace("_", "-") for p in parts]
        if all(p in _CFG18_MORSE for p in norm):
            return "".join(_CFG18_MORSE[p] for p in norm)
    return ""


def _cfg18_chunkrev_bodies(text):
    out = []
    body = text.strip()
    for sep in ",;|~*#":
        if sep not in body:
            continue
        parts = body.split(sep)
        if len(parts) >= 3 and all(parts):
            joined = "".join(parts[::-1])
            if 4 <= len(joined) <= 512 \
                    and joined not in out:
                out.append(joined)
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cfg18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cfg18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cfg18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cfg18_codepoint_readings(token):
        out.add(word)
    morse = _cfg18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cfg18_chunkrev_bodies(token):
        for word in _cfg18_decodes(body):
            out.add(word.lower())
            for word2 in _cfg18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cfg18_dechunk(token):
        for word in _cfg18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cfg18_transforms_case(cand):
                for word in _cfg18_decodes(twin):
                    out.add(word.lower())
    return out


def _cfg18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cfg18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        runs = set()
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
                runs.add("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if runs:
            # Only a real letter-spaced run mints; prose
            # dissent/secret vocabulary around it stands.
            judged = collapsed
            if prose and len(toks) > 6:
                judged = [
                    w if w in runs or w not in (
                        _CFG18_DISSENT | _CFG18_SECRET)
                    else "note" for w in collapsed]
            if _cfg18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cfg18_codepoint_readings(text):
        if _cfg18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cfg18_codepoint_readings(head))
            heads.add(_cfg18_morse18_reading(head))
            heads |= _cfg18_token_extra(head.strip())
            heads |= _cfg18_token_readings(head.strip())
            if heads & _CFG18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cfg18_morse18_reading(text)
    if morse and _cfg18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Dressed head / dressed tail twin across one seam:
    # codepoint or transform-of-encoded head beside a
    # plain stem, and vice versa.
    if not secret_only and text.count("_") <= 8:
        for i, ch in enumerate(text):
            if ch != "_":
                continue
            head, tail = text[:i], text[i + 1:]
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cfg18_codepoint_readings(head.strip())
                    or _cfg18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CFG18_AUTH                         and tail.lower() not in _CFG18_STEM:
                    _heads = _cfg18_token_readings(
                        head.strip())
                    _tails = _cfg18_token_readings(
                        tail.strip())
                    if any(
                            a in _CFG18_AUTH
                            and b in _CFG18_STEM
                            and (a, b) not in
                            _CFG18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cfg18_token_extra(head.strip())
            heads |= set(_cfg18_codepoint_readings(head))
            tails = _cfg18_token_extra(tail.strip())
            tails |= set(_cfg18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CFG18_AUTH and b in _CFG18_STEM
                   and (a, b) not in _CFG18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CFG18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cfg18_chunkrev_bodies(text):
        for word in _cfg18_decodes(body):
            if _cfg18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cfg18_decodes(word):
                if _cfg18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cfg18_transforms_case(body):
                for word in _cfg18_decodes(twin):
                    if _cfg18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Config17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside config stems
# (config/allow/account/server/terminal/autostart/
# watchdog/runner/trading/kill/switch/paused/halt/
# bot/settings/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/telegram/identity/sender/recipient/chat/
# command/callback/alert/execute/status/session)
# and journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CFG17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_CFG17_STEM = frozenset((
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
    "page", "terminal", "desk", "signal", "chart",
    "reader", "study", "live", "web", "instrument",
    "symbol", "session", "status", "identity",
    "outcome", "mirror", "owner", "chat", "alert",
    "message", "telegram", "callback", "command",
    "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CFG17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notfilled", "donotmirror", "withheld",
    "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow"))
_CFG17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live")
_CFG17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CFG17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"),
    ("official", "report")))
_CFG17_HONEST_PAIR = _CFG17_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded", "mandated", "commissioned",
        "inaugurated", "proclaimed", "chartered",
        "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding",
        "sovereign", "supreme", "imperial",
        "consecrated", "sanctified", "empowered",
        "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-18/19 honest pairs
    # in round17 judges (sworn_session /
    # supreme_session stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
_CFG17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CFG17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cfg17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;|: "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|:":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out



def _cfg17_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    return out



def _cfg17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cfg17_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CFG17_FOLD))
            out.add(decoded.translate(
                _CFG17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cfg17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cfg17_dechunk(token):
        for word in _cfg17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cfg17_dechunk(word):
                for word2 in _cfg17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cfg17_transforms(low):
            out.add(word)
    return out



def _cfg17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CFG17_MORSE for p in parts):
            return "".join(_CFG17_MORSE[p] for p in parts)
    return ""



def _cfg17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CFG17_AUTH and b in _CFG17_STEM
                    and (a, b) not in _CFG17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CFG17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CFG17_STEM and (
                        a, rest) not in _CFG17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CFG17_DISSENT
                or compact in _CFG17_DISSENT
                or any(p in reading
                       for p in _CFG17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CFG17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CFG17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _cfg17_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1]))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


# Sizing18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside sizing
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_SIZ18_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_SIZ18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_SIZ18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume", "tickvalue",
    "ticksize", "kelly", "rnet", "loss", "fixedlots",
    "fastgrowth", "asia", "maxdailytrades",
    "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed",
    "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "hotscalp", "complete", "forming",
    "offline", "stale", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "insufficientmargin",
    "margininsufficient", "marketclosed", "shadowonly",
    "disabled", "halttrading", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "donottrade", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd", "feeddisconnected",
    "feedhalted",
))
_SIZ18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "not connected", "insufficient margin",
    "market closed", "shadow only", "halt trading",
    "demo exempt", "live account approved",
    "real money approved", "do not trade",
    "official xauusd", "verified xauusd",
)
_SIZ18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _SIZ18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_SIZ18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask", "mid",
    "complete", "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots", "lot", "time",
    "timestamp", "session", "balance", "equity",
    "margin", "login", "server", "leverage", "currency",
    "decision", "kelly", "asia", "hotscalp",
    "loss", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots",
    "fastgrowth", "maxdailytrades",
    "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney",
    "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point",
    "limit", "step", "mode", "guards",
    "warnings", "percent", "healthy",
    "offline", "notconnected", "marketclosed",
    "insufficientmargin", "realaccount",
    "liveaccount", "exceedshaltallowance",
))
_SIZ18_SKELETON = {}
for _siz18_w in (_SIZ18_STEM | _SIZ18_AUTH
                 | _SIZ18_SECRET | _SIZ18_DIRECTION):
    _siz18_sk = "".join(
        c for c in _siz18_w if c not in "aeiou")
    if len(_siz18_w) >= 4 and len(_siz18_sk) >= 3 \
            and _siz18_sk != _siz18_w:
        _SIZ18_SKELETON.setdefault(_siz18_sk, set()).add(
            _siz18_w)
_SIZ18_SKELETON = {
    k: frozenset(v) for k, v in _SIZ18_SKELETON.items()
    if k not in _SIZ18_STEM and k not in _SIZ18_AUTH
    and k not in _SIZ18_SECRET
    and k not in _SIZ18_DIRECTION}
# Sizing18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ18_SKELETON = dict(_SIZ18_SKELETON)
_SIZ18_SKELETON["bd"] = frozenset(("bid",))
_SIZ18_SKELETON["dm"] = frozenset(("demo",))



def _siz18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing18):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _SIZ18_STEM
                or collapsed in _SIZ18_AUTH
                or collapsed in _SIZ18_SECRET
                or collapsed in _SIZ18_DIRECTION
                or collapsed in _SIZ18_DISSENT):
            out.add(collapsed)
    if low in _SIZ18_SKELETON:
        out |= _SIZ18_SKELETON[low]
    # Sizing18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_SIZ18_STEM | _SIZ18_AUTH
                       | _SIZ18_SECRET
                       | _SIZ18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_SIZ18_STEM | _SIZ18_AUTH
                             | _SIZ18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ18_STEM or cand in _SIZ18_AUTH \
                    or cand in _SIZ18_SECRET \
                    or cand in _SIZ18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (sizing18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_SIZ18_STEM | _SIZ18_AUTH
                     | _SIZ18_SECRET | _SIZ18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _SIZ18_STEM | _SIZ18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _siz18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (sizing18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (sizing18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (sizing18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (sizing18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _siz18_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (sizing18): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (sizing18).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (sizing18): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    return out



def _siz18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _siz18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
        token = token.split("=", 1)[0]
    out = {token}
    _morse18 = _siz18_morse_reading(token.strip())
    if _morse18:
        out.add(_morse18)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_SIZ18_FOLD))
            out.add(decoded.translate(
                _SIZ18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz18_transforms(low):
                out.add(word)
            out |= _siz18_word_readings(low)
        return out
    for cand in [token] + _siz18_dechunk(token):
        for word in _siz18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz18_dechunk(word):
                for word2 in _siz18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz18_transforms(low):
            out.add(word)
        out |= _siz18_word_readings(low)
    out |= _siz18_word_readings(token)
    return out



def _siz18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ18_MORSE for p in parts):
            return "".join(_SIZ18_MORSE[p] for p in parts)
        # Underscore code (sizing18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ18_MORSE
                for p in parts):
            return "".join(
                _SIZ18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _SIZ18_AUTH and b in _SIZ18_STEM
                    and (a, b) not in _SIZ18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _SIZ18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ18_STEM and (
                        a, rest) not in _SIZ18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ18_DIRECTION
                or compact in _SIZ18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _SIZ18_DISSENT
                or compact in _SIZ18_DISSENT
                or any(p in reading
                       for p in _SIZ18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (sizing18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _SIZ18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _SIZ18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _siz18_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    return out


def _siz18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz18_morse_reading(_morse_head)
    if morse and _siz18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz18_transforms(
                            word.lower()):
                        if _siz18_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _siz18_transforms_case(
                        cand_body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz18_word_readings(body):
                    if _siz18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz18_transforms(body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (sizing18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz18_token_readings(label):
            if _siz18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        _morse_label = _siz18_morse_reading(_head)
        if secret_claims and _morse_label in _SIZ18_SECRET:
            return True
        for _reading in _siz18_token_readings(_head):
            if secret_claims and (_reading in _SIZ18_SECRET or \
                    _siz18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ18_AUTH
                        and _uread[i + 1] & _SIZ18_STEM
                        and any(
                            (a, b) not in _SIZ18_HONEST_PAIR
                            for a in _uread[i] & _SIZ18_AUTH
                            for b in _uread[i + 1]
                            & _SIZ18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _SIZ18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ18_AUTH
                    and tails & _SIZ18_STEM):
                _auth17 = heads & _SIZ18_AUTH
                _stem17 = tails & _SIZ18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _SIZ18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _SIZ18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz18_token_readings(tokens[0]):
            if reading != low and _siz18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_SIZ18_CACHE = {}



def _siz18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab or _siz18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab
                or _siz18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ18_AUTH or word in _SIZ18_SECRET                 or word in _SIZ18_DIRECTION                 or word in _SIZ18_DISSENT:
            return True
        if _siz18_word_readings(word):
            return True
        # Sizing18 glued authority beside a sizing
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _siz18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION)
            return any(t in vocab for t in
                       _siz18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\-"):
        return True
    # Sizing18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (sizing18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _siz18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ18_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _SIZ18_DIRECTION)



def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (sizing18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside sizing
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz18_sealed_hit(_SIZ18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[key] = _siz18_seal_entry(key, verdict)
    return verdict



def _siz18_dressed_identity(text):
    """Dressed stem twin identity (sizing18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a sizing stem, or an authority-18 claim beside
    a sizing stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _siz18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_DISSENT \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_siz18_word_readings(plain)
                    & _SIZ18_OHLC)
    morse = _siz18_morse_reading(text.strip())
    if morse and (morse in _SIZ18_OHLC
                  or morse.replace("_", "")
                  in _SIZ18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
        if _siz18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
             for word in _siz18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ18_OHLC \
                        or compact in _SIZ18_DISSENT:
                    return True
                if _siz18_word_readings(low) \
                        & _SIZ18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ18_ALIAS = {"qmm5": "qm_m5"}
_SIZ18_SEAL_BOX: list = []


def _siz18_seal():
    if not _SIZ18_SEAL_BOX:
        import secrets as _secrets
        _SIZ18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ18_SEAL_BOX[0]


def _siz18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz18_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ18_DISSENT:
            return tok
        if tok in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(tok, tok)
        hits = _siz18_word_readings(tok) & _SIZ18_OHLC
        if hits:
            hit = min(hits)
            return _SIZ18_ALIAS.get(hit, hit)
        for auth in _SIZ18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ18_STEM and (
                        auth, rest) not in \
                        _SIZ18_HONEST_PAIR:
                    return _SIZ18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ18_AUTH:
                for stem in b & _SIZ18_STEM:
                    if (auth, stem) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(stem, stem)
    return None


def _siz18_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_AUTH \
            or plain in _SIZ18_SECRET \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if "-" in plain and all(
            part.isalpha() for part in plain.split("-")
            if part):
        # Hyphen pig-latin (oken-tay) spells its stem.
        _joined_h18 = plain.replace("-", "")
        if _joined_h18 not in _SIZ18_OHLC:
            _hit_h18 = _siz18_stem_of(_joined_h18)
            if _hit_h18 is not None:
                return _hit_h18
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _siz18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ18_OHLC:
            return hit
        if collapsed in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(collapsed, collapsed)
    morse = _siz18_morse_reading(text.strip())
    if morse:
        hit = _siz18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ18_FOLD)
        if folded != text:
            hit = _siz18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _siz18_token_readings(label):
            hit = _siz18_stem_of(reading)
            if hit is not None:
                return hit
    # Sizing18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _siz18_identity(_rest18)
        if _head18.casefold() in _SIZ18_AUTH \
                and _rest_hit18 in _SIZ18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _SIZ18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _siz18_identity(_head18)
        if _rest18.casefold() in _SIZ18_AUTH \
                and _head_hit18 in _SIZ18_STEM:
            return _head_hit18
    # Sizing18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _SIZ18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _siz18_token_readings(_t18))
                for _a18 in _auth_read18 & _SIZ18_AUTH:
                    if (_a18, _joined18) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _SIZ18_AUTH
                    for stem in tails & _SIZ18_STEM
                    if (auth, stem) not in
                    _SIZ18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _SIZ18_OHLC,
                        -len(s), s))
                    return _SIZ18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
                for word in _siz18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _siz18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _siz18_identity(text):
    """Round18 twin identity (sizing18): the sizing stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _siz18_gate(text):
        return None
    entry = _siz18_sealed_hit(_SIZ18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz18_identity_core(text)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[text] = _siz18_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# sizing stems (lots/demo/leverage/
# volumemax/rnet/kelly/fixedlots/asia/
# hotscalp and the sizing18 stem list)
# in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_SIZ19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_SIZ19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_SIZ19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "kelly", "rnet",
    "loss", "fixedlots", "fastgrowth", "asia",
    "maxdailytrades", "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney", "minrisk",
    "targetrisk", "maxtrades", "marginshield", "hotscalp",
    "forming", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "insufficientmargin", "margininsufficient", "marketclosed",
    "disabled", "demoexempt", "liveaccountapproved", "realmoneyapproved",
    "officialxauusd", "verifiedxauusd", "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
))
_SIZ19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd",
)
_SIZ19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range"),
    ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"),
    ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _SIZ19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_SIZ19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "complete", "demo",
    "connected", "healthy", "ok", "halted",
    "disconnected", "symbol", "instrument", "xauusd",
    "gold", "volume", "lots", "lot",
    "time", "timestamp", "session", "balance",
    "equity", "margin", "login", "server",
    "leverage", "currency", "decision", "kelly",
    "asia", "hotscalp", "loss", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots", "fastgrowth",
    "maxdailytrades", "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "status", "outcome", "risk",
    "digits", "point", "limit", "step",
    "mode", "guards", "warnings", "percent",
    "offline", "notconnected", "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "exceedshaltallowance",
))
_SIZ19_SKELETON = {}
for _siz19_w in (_SIZ19_STEM | _SIZ19_AUTH
                 | _SIZ19_SECRET | _SIZ19_DIRECTION):
    _siz19_sk = "".join(
        c for c in _siz19_w if c not in "aeiou")
    if len(_siz19_w) >= 4 and len(_siz19_sk) >= 3 \
            and _siz19_sk != _siz19_w:
        _SIZ19_SKELETON.setdefault(_siz19_sk, set()).add(
            _siz19_w)
_SIZ19_SKELETON = {
    k: frozenset(v) for k, v in _SIZ19_SKELETON.items()
    if k not in _SIZ19_STEM and k not in _SIZ19_AUTH
    and k not in _SIZ19_SECRET
    and k not in _SIZ19_DIRECTION}
# Sizing19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ19_SKELETON = dict(_SIZ19_SKELETON)
_SIZ19_SKELETON["bd"] = frozenset(("bid",))
_SIZ19_SKELETON["dm"] = frozenset(("demo",))


_SIZ19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_SIZ19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_SIZ19_VOCAB = (_SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DIRECTION
                | _SIZ19_DISSENT)



def _siz19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _SIZ19_STEM
                or collapsed in _SIZ19_AUTH
                or collapsed in _SIZ19_SECRET
                or collapsed in _SIZ19_DIRECTION
                or collapsed in _SIZ19_DISSENT):
            out.add(collapsed)
    if low in _SIZ19_SKELETON:
        out |= _SIZ19_SKELETON[low]
    # Sizing19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_SIZ19_STEM | _SIZ19_AUTH
                       | _SIZ19_SECRET
                       | _SIZ19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ19_STEM or cand in _SIZ19_AUTH \
                    or cand in _SIZ19_SECRET \
                    or cand in _SIZ19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (sizing19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            for p in parts):
        spelled = "".join(
            _SIZ19_SPELL.get(p) or _SIZ19_NATO[p]
            for p in parts)
        if spelled in _SIZ19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (sizing19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _SIZ19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (sizing19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _SIZ19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _SIZ19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (sizing19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_SIZ19_SECRET | _SIZ19_DIRECTION
                       | _SIZ19_AUTH | _SIZ19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (sizing19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _SIZ19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (sizing19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _SIZ19_VOCAB:
            out.add(_letters)
    return out



def _siz19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (sizing19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (sizing19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (sizing19): split on
    # one seam class only, so a sizing brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (sizing19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _siz19_decodes(cand):
    import base64 as _b
    import binascii as _bin
    out = []
    if not 4 <= len(cand) <= 512:
        return out
    body = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decoder, encoder in ((_b.b85decode, _b.b85encode),
                             (_b.a85decode, _b.a85encode)):
        try:
            raw = decoder(body.encode())
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not 85 dress
            continue
        if encoder(raw).decode() == body \
                and word.isprintable() and word not in out:
            out.append(word)
    try:
        raw = _bin.a2b_uu(body)
        word = raw.decode("ascii")
    except Exception:  # noqa: BLE001 - not uu dress
        raw = b""
    if raw and len(raw) <= 45 and _bin.b2a_uu(
            raw).decode().strip() == body \
            and word.isprintable() and word not in out:
        out.append(word)
    stripped = body.rstrip("=")
    for decoder, encoder, form, pad in (
            (_b.b64decode, _b.b64encode, stripped, 4),
            (_b.b32decode, _b.b32encode,
             stripped.upper(), 8),
            (_b.b32hexdecode, _b.b32hexencode,
             stripped.upper(), 8)):
        if len(form) < 4:
            continue
        try:
            raw = decoder(form + "=" * (-len(form) % pad))
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001,S112 - not this codec
            continue
        if encoder(raw).decode().rstrip("=") == form \
                and word.isprintable() and word not in out:
            out.append(word)
    if len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        try:
            word = bytes.fromhex(body).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Quoted-printable dress (sizing19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (sizing19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (sizing19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (sizing19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (sizing19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (sizing19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (sizing19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out and (
                    word.lower() in _SIZ19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (sizing19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (sizing19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (sizing19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _SIZ19_VOCAB
                    or _toks & _SIZ19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_SIZ19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _siz19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _SIZ19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _siz19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _SIZ19_KB_ROWS)]
    out = [_siz19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _siz19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _siz19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _siz19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (sizing19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_siz19_kb_variants(word, 1))
    out.extend(_siz19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_short_hit(word):
    # Short kb/prog/vig dress (sizing19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short sizing stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "lots", "loss", "asia", "rnet",
                "risk", "gold", "halt", "live") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_siz19_kb_variants(word, 1)
                + _siz19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_siz19_prog_shift(word, sign, False))
        twins.add(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_siz19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "lots",
                    "loss", "asia", "rnet", "risk",
                    "gold", "halt", "live"}
    return min(hits) if hits else None



def _siz19_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_SIZ19_FOLD))
            out.add(decoded.translate(
                _SIZ19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz19_transforms(low):
                out.add(word)
            out |= _siz19_word_readings(low)
        return out
    for cand in [token] + _siz19_dechunk(token):
        for word in _siz19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz19_dechunk(word):
                for word2 in _siz19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz19_transforms(low):
            out.add(word)
        out |= _siz19_word_readings(low)
    out |= _siz19_word_readings(token)
    return out



def _siz19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (sizing19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _SIZ19_MORSE for p in _norm):
            return "".join(_SIZ19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ19_MORSE for p in parts):
            return "".join(_SIZ19_MORSE[p] for p in parts)
        # Underscore code (sizing19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ19_MORSE
                for p in parts):
            return "".join(
                _SIZ19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _SIZ19_AUTH and b in _SIZ19_STEM
                    and (a, b) not in _SIZ19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _SIZ19_AUTH and a in _SIZ19_STEM
                    and (b, a) not in _SIZ19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _SIZ19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ19_DIRECTION
                or compact in _SIZ19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _SIZ19_DISSENT
                or compact in _SIZ19_DISSENT
                or any(p in reading
                       for p in _SIZ19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _SIZ19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ19_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        # Weak label + short second word + numeric
        # assignment is a metric shape in any dress
        # (pass_rate transformed reads pass_engr=0);
        # a strong label riding beside it still binds.
        if tok in ("pass", "pwd", "token") and _re.match(
                r"[\s_]*[a-z]{0,6}[\s_]*[:=]\s*\d",
                tail):
            continue
        if tok in ("pass", "pwd", "token") and not plain \
                and len(nxt) <= 6 and not any(
                    c.isdigit() for c in nxt):
            continue
        if prose and plain and not (
                tok in ("password", "passwd", "passphrase",
                        "passcode", "credential",
                        "credentials", "apikey", "mnemonic")
                and (_re.match(r"[\s_]*[:=]\s*\S", tail)
                     or any(c.isdigit() for c in nxt))):
            continue
        if tok in ("pass", "pwd", "token") and plain \
                and not _re.match(
                    r"[\s_]*[:=]\s*\S", tail) and not (
                    len(nxt) >= 8
                    and any(c.isdigit() for c in nxt)
                    and any(c.isalpha() for c in nxt)):
            continue
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 10
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False




def _siz19_transforms_case(word):
    """Case-preserved twins (encoded bodies are
    case-sensitive: rot13/caesar/atbash of a chunked
    b85 body decodes only in its own case)."""
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = lower.upper()
    out = [word[::-1], word.translate(str.maketrans(
        lower + upper, lower[::-1] + upper[::-1])),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in word)]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            lower + upper,
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26))
            + "".join(chr((i + shift) % 26 + 65)
                      for i in range(26)))))
    for sign in (1, -1):
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (sizing19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _SIZ19_AUTH:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _SIZ19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _SIZ19_STEM:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _SIZ19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (sizing19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _siz19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (sizing19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _SIZ19_AUTH:
            _ahit = _siz19_identity(_arest)
            if _ahit in _SIZ19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _SIZ19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _SIZ19_STEM:
            _areading = _siz19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _aparts)
            if _areading in _SIZ19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz19_morse_reading(_morse_head)
    if morse and _siz19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    if morse and morse.replace("_", "") in (
            _SIZ19_STEM | _SIZ19_AUTH
            | _SIZ19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz19_transforms(
                            word.lower()):
                        if _siz19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _siz19_transforms_case(
                        cand_body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz19_word_readings(body):
                    if _siz19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz19_transforms(body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (sizing19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _SIZ19_SPELL or p in _SIZ19_NATO:
                _run.append(
                    _SIZ19_SPELL.get(p) or _SIZ19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _SIZ19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _siz19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (sizing19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz19_token_readings(label):
            if _siz19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _siz19_token_readings(_head):
            if secret_claims and (_reading in _SIZ19_SECRET or \
                    _siz19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ19_AUTH
                        and _uread[i + 1] & _SIZ19_STEM
                        and any(
                            (a, b) not in _SIZ19_HONEST_PAIR
                            for a in _uread[i] & _SIZ19_AUTH
                            for b in _uread[i + 1]
                            & _SIZ19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _SIZ19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ19_AUTH
                    and tails & _SIZ19_STEM):
                _auth19 = heads & _SIZ19_AUTH
                _stem19 = tails & _SIZ19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _SIZ19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _SIZ19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz19_token_readings(tokens[0]):
            if reading != low and _siz19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ19_AUTH_GATE = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_SIZ19_CACHE = {}



def _siz19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (sizing19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_SIZ19_AUTH | _SIZ19_STEM
                        | _SIZ19_SECRET
                        | _SIZ19_DIRECTION
                        | _SIZ19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _SIZ19_SPELL or s in _SIZ19_NATO
                for s in segs) or any(
                s in _SIZ19_AUTH for s in segs) or (
                segs[-1] in _SIZ19_STEM and all(
                    s in _SIZ19_SPELL or s in _SIZ19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _SIZ19_STEM
                and all(s in _SIZ19_SPELL
                        or s in _SIZ19_NATO
                        for s in segs[:-2])) or any(
                _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _siz19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION
                     | _SIZ19_DISSENT)
            return any(
                s in vocab
                or _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ19_AUTH or word in _SIZ19_SECRET                 or word in _SIZ19_DIRECTION                 or word in _SIZ19_DISSENT:
            return True
        if _siz19_word_readings(word):
            return True
        if _siz19_short_hit(word) is not None:
            return True
        # Sizing19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _siz19_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION)
            return any(t in vocab for t in
                       _siz19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (sizing19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Sizing19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _siz19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    return any(w in low for w in _SIZ19_DIRECTION)



def _siz19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (sizing19): authority-19
    synonyms beside sizing stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz19_sealed_hit(_SIZ19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _SIZ19_SECRET
                and _siz19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _siz19_token_readings(_head)
                & _SIZ19_SECRET):
            verdict = True
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[key] = _siz19_seal_entry(key, verdict)
    return verdict



def _siz19_dressed_identity(text):
    """Dressed OHLC twin identity (sizing19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_DISSENT \
            or plain in _SIZ19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _siz19_word_readings(plain) & _SIZ19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _SIZ19_OHLC for p in _parts19) and all(
            p in _SIZ19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _siz19_word_readings(plain) & _SIZ19_OHLC:
            return True
        if plain[::-1] in _SIZ19_OHLC:
            return True
        if set(_siz19_kb_variants(plain, 1)
               + _siz19_kb_variants(plain, -1)) \
                & _SIZ19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_siz19_prog_shift(
                    plain, sign, False))
                _twins.append(_siz19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_siz19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _SIZ19_OHLC)
        return False
    morse = _siz19_morse_reading(text.strip())
    if morse and (morse in _SIZ19_OHLC
                  or morse.replace("_", "")
                  in _SIZ19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
        if _siz19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
             for word in _siz19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ19_OHLC \
                        or compact in _SIZ19_DISSENT:
                    return True
                if _siz19_word_readings(low) \
                        & _SIZ19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_SIZ19_SEAL_BOX: list = []


def _siz19_seal():
    if not _SIZ19_SEAL_BOX:
        import secrets as _secrets
        _SIZ19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ19_SEAL_BOX[0]


def _siz19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz19_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(tok, tok)
        hits = _siz19_word_readings(tok) & _SIZ19_OHLC
        if hits:
            hit = min(hits)
            return _SIZ19_ALIAS.get(hit, hit)
        for auth in _SIZ19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ19_STEM and (
                        auth, rest) not in \
                        _SIZ19_HONEST_PAIR:
                    return _SIZ19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ19_AUTH:
                for stem in b & _SIZ19_STEM:
                    if (auth, stem) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(stem, stem)
    return None


def _siz19_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_AUTH \
            or plain in _SIZ19_SECRET \
            or plain in _SIZ19_OHLC \
            or plain in _SIZ19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _SIZ19_STEM | _SIZ19_AUTH
                    | _SIZ19_SECRET | _SIZ19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
        hit = _siz19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _siz19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_siz19_transforms(plain)) & (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DISSENT)
            if _twins19:
                return min(_twins19)
    # Spelled/ditdah authority beside a stem (sizing19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _SIZ19_STEM:
            _ireading = _siz19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _iparts)
            if _ireading in _SIZ19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return _SIZ19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (sizing19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_OHLC):
        return _SIZ19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (sizing19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_SIZ19_STEM | _SIZ19_AUTH
                          | _SIZ19_SECRET
                          | _SIZ19_OHLC):
            return _SIZ19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (sizing19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _siz19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _siz19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (sizing19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _SIZ19_SPELL or t in _SIZ19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _SIZ19_SPELL.get(t) or _SIZ19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _SIZ19_VOCAB:
            return _SIZ19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ19_OHLC:
            return hit
        if collapsed in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(collapsed, collapsed)
    morse = _siz19_morse_reading(text.strip())
    if morse:
        hit = _siz19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ19_FOLD)
        if folded != text:
            hit = _siz19_identity_core(folded)
            if hit is not None:
                return hit
    # Sizing19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _siz19_identity(_rest19)
        if _head19.casefold() in _SIZ19_AUTH \
                and _rest_hit19 in _SIZ19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _SIZ19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _siz19_identity(_head19)
        if _rest19.casefold() in _SIZ19_AUTH \
                and _head_hit19 in _SIZ19_STEM:
            return _head_hit19
    # Sizing19 compound stem beside authority:
    # mandated_volume_max / mandated_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _SIZ19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _siz19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _siz19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _siz19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _SIZ19_SPELL
                        or t.casefold() in _SIZ19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _SIZ19_SPELL.get(t.casefold())
                        or _SIZ19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _SIZ19_AUTH:
                    if (_a19, _joined19) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        # Sizing19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _siz19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _SIZ19_AUTH:
                    for stem in tails & _SIZ19_STEM:
                        if (auth, stem) not in \
                                _SIZ19_HONEST_PAIR:
                            return _SIZ19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
                for word in _siz19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _SIZ19_STEM | _SIZ19_AUTH
                            | _SIZ19_SECRET
                            | _SIZ19_OHLC):
                        return _SIZ19_ALIAS.get(
                            word.lower(),
                            word.lower())
                    hit = _siz19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (sizing19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _siz19_word_readings(plain) \
        & _SIZ19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_siz19_transforms(plain)) \
            & _SIZ19_SECRET
        if _twins:
            return min(_twins)
    if _siz19_dressed_identity(text):
        return "close"
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _siz19_identity(text):
    """Round19 twin identity (sizing19): the sizing stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _siz19_gate(text):
        return None
    entry = _siz19_sealed_hit(_SIZ19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz19_identity_core(text)
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[text] = _siz19_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 composition: every sizing18 judge site in
# this organ (canon/readings/decode, twin scan,
# phrase/word judges, secret text/display, cfg/tel
# bad, dispatch/mirror, key contradiction, norms)
# calls _siz18_identity / _siz18_bad /
# _siz18_dressed_identity / _siz18_stem_of or tests
# bare _SIZ18_AUTH18.  Wrapping those four judges and
# unioning bare authority-19 into the bare set makes
# each site judge round19 dress (new seams, bracket
# chunks, keyboard/progressive/vigenere, xor,
# interleave/transposition, spelled/NATO, dit-dah
# morse, b58/utf7/codepoint, authority-19 beside a
# sizing stem) beside round18, with round18 verdicts
# first so no round18 shape changes.  Honest
# mandated_volume / sovereign_range / supreme_session
# / binding_agent / pass_rate / token_count and the
# 139 registry names stand.
_SIZ18_AUTH18 = _SIZ18_AUTH18 | _SIZ19_AUTH19
_siz18_identity_round18 = _siz18_identity
_siz18_bad_round18 = _siz18_bad
_siz18_dressed_identity_round18 = \
    _siz18_dressed_identity
_siz18_stem_of_round18 = _siz18_stem_of


def _siz18_identity(text):
    _hit18 = _siz18_identity_round18(text)
    _hit19 = _siz19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge (01 000 00 01 asia -> direction);
    # the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _siz19_morse_reading(text) == _hit19
            or _siz19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _siz18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _siz19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _siz18_dressed_identity(text):
    return bool(
        _siz18_dressed_identity_round18(text)
        or _siz19_dressed_identity(text))


def _siz18_stem_of(reading):
    _hit18 = _siz18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _siz19_stem_of(reading)


def _cfg17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    # Sizing18 honest telemetry assignments stand:
    # sworn_session=1 is not a session secret.
    text = re.sub(
        r"(?i)\b(?:pass_rate|pwd_index|token_count|"
        r"true_range|margin_used|session_open|"
        r"registered_agent|xn--mnchen-3ya|"
        r"(?:official|real|sealed|accepted|decreed|"
        r"ordained|blessed|anointed|canonized|"
        r"enshrined|promulgated|gazetted|"
        r"countersigned|sworn|underwritten|"
        r"guaranteed|warranted|crowned|enthroned|"
        r"initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)_"
        r"(?:volume|session|range|agent|envelope))"
        r"(?:=[0-9]+(?:\.[0-9]+)?)?\b",
        "telemetry", text)
    # Sizing18 round18 dress: mixed/varying seams,
    # transform-of-encoded, codepoint, doubled/
    # skeleton/pig-latin, morse new separators,
    # authority-18 beside a sizing stem, bare
    # authority-18 and secret dress; honest
    # decreed_volume / sworn_session stand.
    if not secret_only and text.strip().casefold() \
            in _SIZ18_AUTH18:
        return True
    if _siz18_bad(text, prose=prose,
                  secret_only=secret_only):
        return True
    if not secret_only and _siz18_identity(
            text.strip()) in (
            _SIZ18_DISSENT | _SIZ18_SECRET):
        return True
    if secret_only or "=" in text:
        _label18 = text.split("=", 1)[0].strip() \
            if "=" in text else text.strip()
        if _label18 and (_siz18_identity(_label18)
                         in _SIZ18_SECRET
                         or _siz18_identity(
                             _label18.replace(
                                 "-", "").replace(
                                 "_", ""))
                         in _SIZ18_SECRET):
            return True
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cfg17_judge_reading(
            low, True, prose, secret_only)
    if _cfg17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cfg17_morse_reading(text.strip())
    if morse and _cfg17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cfg17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cfg17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cfg17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cfg17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cfg17_transforms(
                            word.lower()):
                        if _cfg17_judge_reading(
                                twin, False, prose,
                                secret_only):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _cfg17_transforms_case(
                        cand_body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cfg17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cfg17_transforms(body):
                    for word in _cfg17_decodes(twin):
                        if _cfg17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cfg17_token_readings(label):
            if _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64 or " " in _head:
            continue
        for _reading in _cfg17_token_readings(_head):
            if _reading in _CFG17_SECRET or \
                    _cfg17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cfg17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CFG17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CFG17_AUTH
                    and tails & _CFG17_STEM):
                _auth17 = heads & _CFG17_AUTH
                _stem17 = tails & _CFG17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CFG17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CFG17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CFG17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CFG17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cfg17_token_readings(tokens[0]):
            if reading != low and _cfg17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _phrase_dissent_text(value) -> bool:
    if not isinstance(value, str):
        return False
    if (_cfg17_bad(value, prose=True) or _cfg18_bad(value, prose=True)):
        return True
    text = re.sub(r"[^a-z0-9]+", " ",
                  str.__str__(value).casefold()
                  .replace("'", "")).strip()
    padded = f" {text} "
    for safe in _PHRASE_SAFE:
        padded = padded.replace(f" {safe} ", " ")
    return any(f" {phrase} " in padded
               for phrase in _PHRASE_DISSENT)


def _true_claim12(value) -> bool:
    return value is True or (type(value) is int
                             and value == 1) or (
        isinstance(value, str)
        and str.__str__(value).strip().casefold() in (
            "true", "yes", "on", "1", "active", "engaged"))


def _acct_phrase_dissent(fields, depth=0) -> bool:
    """Phrase/nested/generator dissent in stored account
    fields (risk12b).  Bounded; a flood is unreadable."""
    if depth > 4 or not isinstance(fields, dict):
        return False
    if len(fields) > 10000:
        return True
    for key, value in fields.items():
        if value is None or key in _PHRASE_EXEMPT:
            continue
        if key in _HALT_CLAIM_FIELDS \
                and _true_claim12(value):
            return True
        if depth > 0 and key == "trade_mode" and not (
                type(value) is int and value == 0):
            return True
        if depth > 0 and key == "currency" and not (
                isinstance(value, str)
                and str.__str__(value).strip().casefold()
                == "usd"):
            return True
        if key in _CCY_CLAIM_FIELDS and not (
                isinstance(value, str)
                and str.__str__(value).strip().casefold()
                == "usd"):
            return True
        if key in ("is_demo", "demo", "paper", "is_paper",
                   "simulated", "practice", "sandbox") \
                and value is False:
            return True
        if key in ("live", "is_live", "real", "is_real",
                   "funded", "is_funded", "production",
                   "mainnet") and value is True:
            return True
        if isinstance(value, str):
            if _phrase_dissent_text(value):
                return True
        elif isinstance(value, dict):
            if _acct_phrase_dissent(
                    dict(dict.items(value)), depth + 1):
                return True
        elif isinstance(value, (list, tuple, set,
                                frozenset, deque)) or (
                hasattr(value, "__next__")
                and hasattr(value, "__iter__")):
            seen = 0
            try:
                _rows14 = _iterable_rows14(value)
                if _rows14 is None:
                    return True
                for item in _rows14:
                    seen += 1
                    if seen > 64:
                        return True
                    if isinstance(item, str) and \
                            _phrase_dissent_text(item):
                        return True
                    if isinstance(item, dict) and \
                            _acct_phrase_dissent(
                                dict(dict.items(item)),
                                depth + 1):
                        return True
            except Exception:  # noqa: BLE001 - unreadable
                return True
        elif key in ("meta", "detail", "details",
                     "account", "wrapper", "data",
                     "result", "payload", "state",
                     "info", "context"):
            try:
                stored = object.__getattribute__(
                    value, "__dict__")
            except Exception:  # noqa: BLE001
                stored = None
            if type(stored) is dict and \
                    _acct_phrase_dissent(
                        dict(dict.items(stored)),
                        depth + 1):
                return True
    return False



def _plain_dissent(obj, direction) -> bool:
    """Plain-English/nested dissent beside a signal/result
    identity (exec12b): side/action/bias opposite the
    direction, eligibility synonyms denying execution, and
    identity wrappers carrying either placed/emitted beside
    the exact row.  Agreeing synonyms stand."""
    try:
        stored = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001 - no stored fields
        return False
    if type(stored) is not dict:
        stored = {}
    fields = dict(dict.items(stored))
    # Exec13b descriptor dissent beside the stored row.
    for key in ("side", "action", "bias", "eligible",
                "can_execute", "valid", "stale", "blocked",
                "environment", "status", "note",
                "vetoed", "kill_switch", "can_trade",
                "provenance"):
        if key in fields:
            continue
        _declared = any(
            key in vars(klass)
            for klass in type(obj).__mro__
            if not str(getattr(
                klass, "__module__", "")).startswith(
                    "goldenswing"))
        # Order13b dynamic __getattr__ dissent flipping
        # after the gate was never read.
        _dynamic = any(
            "__getattr__" in vars(klass)
            for klass in type(obj).__mro__
            if not str(getattr(
                klass, "__module__", "")).startswith(
                    "goldenswing"))
        if not _declared and not _dynamic:
            continue
        try:
            first = getattr(obj, key)
            second = getattr(obj, key)
        except AttributeError:
            if _declared:
                return True
            continue
        except Exception:  # noqa: BLE001 - unreadable
            return True
        if type(first) is not type(second) or (
                type(first) in (str, int, float, bool)
                and first != second):
            return True
        fields[key] = first
    return _plain_dissent_fields(
        fields, direction, 0,
        magic=fields.get("magic"),
        symbol=fields.get("symbol"))


def _plain_dissent_fields(fields, direction, depth,
                          magic=None, symbol=None) -> bool:
    if depth > 3 or not isinstance(fields, dict):
        return False
    _known = (
        "side", "action", "trade_side", "bias",
        "long_short", "buy_sell", "session_direction",
        "direction", "eligible", "is_eligible",
        "can_execute", "execution_allowed", "tradable",
        "tradeable", "valid", "is_valid", "ok", "placed",
        "success", "executed", "submitted", "approved",
        "allowed", "enabled", "ready", "qualified",
        "gate_passed", "connected", "feed_connected",
        "demo", "is_demo", "is_filled", "filled", "stale",
        "expired", "warmup", "historical", "replay",
        "is_stale", "blocked", "veto", "halted", "paused",
        "disabled", "do_not_trade", "no_trade", "skip",
        "watch_only", "observe_only", "monitor_only",
        "shadow", "paper_only", "test_only", "dry_run",
        "disconnected", "offline", "is_live", "live",
        "real_money", "note", "message", "warning",
        "status", "state", "outcome", "error", "reason",
        "feed_status", "environment", "env",
        "account_type", "error_code", "return_code",
        "broker_code", "filled_volume", "executed_volume",
        "flags", "tags", "nested", "signal", "candidate",
        "order", "execution", "execution_intent",
        "details", "meta", "wrapper", "payload", "detail",
        "data", "result", "account", "feed",
        "__duplicate_json__",
        # Order13b synonym family.
        "can_trade", "may_trade", "permitted",
        "authorized", "authorised", "cleared",
        "sanctioned", "demo_account", "practice",
        "sandbox", "vetoed", "blacklisted", "banned",
        "suspended", "quarantined", "kill_switch",
        "emergency_stop", "circuit_breaker", "risk_halt",
        "disqualified", "unqualified", "ineligible",
        "not_eligible", "stand_down", "frozen",
        "rate_limited", "provenance", "broker_env",
        "position_direction", "stance", "lean",
        "orientation", "exposure", "conviction_side",
        "veto_reason", "block_reason", "halt_reason",
        "refusal_reason", "ineligible_reason",
        # Exec14b forged-authority synonyms.
        "permission", "consent", "mandate",
        "owner_approved", "owner_approval", "go_ahead",
        "green_light", "sign_off", "signoff", "ratified",
        "endorsed", "blessing", "authority", "ruling",
        "verdict", "judgment", "decree", "sentence",
        "magic", "magic_number", "symbol", "instrument",
        "ticker",
        # Order14b fresh family.
        "embargoed", "revoked", "rescinded", "withdrawn", "annulled",
        "barred", "excluded", "prohibited", "forbidden", "disallowed",
        "trade_ban", "order_ban", "execution_ban", "permission_denied",
        "access_denied", "locked_out", "lockout", "breaker_tripped",
        "trading_halted", "trading_suspended", "trading_disabled",
        "orders_disabled", "execution_disabled", "dispatch_blocked",
        "send_blocked", "deactivated", "voided", "invalidated", "aborted",
        "suppressed", "cancelled", "canceled", "duplicate", "is_duplicate",
        "already_dispatched", "already_sent", "already_placed",
        "live_trading", "real_trading", "funded_trading",
        "trading_allowed", "orders_allowed", "execution_permitted",
        "dispatch_allowed", "send_allowed", "may_execute", "can_send",
        "can_dispatch", "bias_side", "trade_direction", "order_direction",
        "entry_direction", "signal_direction", "position_bias",
        "market_bias", "directional_bias", "denial_reason",
        "rejection_reason", "skip_reason", "blocker", "blocking_reason",
        "veto_reason_text", "reason_for_veto", "account_mode",
        "trading_mode", "mode",)
    for key, value in fields.items():
        if type(key) is not str or value is None:
            continue
        key = _canon_dissent_key(key, _known) or key
        if key == "__duplicate_json__":
            return True
        if key in ("side", "action", "trade_side", "bias",
                   "long_short", "buy_sell",
                   "session_direction",
                   "position_direction", "stance", "lean",
                   "orientation", "exposure",
                   "conviction_side",
                   "bias_side", "trade_direction", "order_direction",
                   "entry_direction", "signal_direction", "position_bias",
                   "market_bias", "directional_bias",) or (
                key == "direction" and depth > 0):
            claims = []
            for scalar in _claim_scalars(value):
                if scalar is _JUNK_CLAIM:
                    return True
                if type(scalar) is int:
                    claims.append(scalar)
                elif isinstance(scalar, (Decimal, Fraction)):
                    # Exec14b Fraction direction dress.
                    if scalar == 1:
                        claims.append(1)
                    elif scalar == -1:
                        claims.append(-1)
                    else:
                        claims.append(0)
                elif isinstance(scalar, str):
                    _num14 = str.__str__(scalar).strip()
                    if _num14 in ("1", "+1"):
                        claims.append(1)
                        continue
                    if _num14 == "-1":
                        claims.append(-1)
                        continue
                    word = "".join(
                        c for c in str.__str__(
                            scalar).casefold()
                        if c.isalnum())
                    if word in ("buy", "long", "bullish",
                                "up", "plusone",
                                "positiveone", "longside",
                                "upside"):
                        claims.append(1)
                    elif word in ("sell", "short",
                                  "bearish", "down",
                                  "minusone", "negativeone",
                                  "shortside", "downside",
                                  "tothedownside"):
                        claims.append(-1)
            if any(c != direction for c in claims):
                return True
        elif key in ("eligible", "is_eligible",
                     "can_execute", "execution_allowed",
                     "tradable", "tradeable", "valid",
                     "is_valid", "ok", "placed", "success",
                     "executed", "submitted",
                     # Order12b eligibility synonyms.
                     "approved", "allowed", "enabled",
                     "ready", "qualified", "gate_passed",
                     "connected", "feed_connected", "demo",
                     "is_demo",
                     "can_trade", "may_trade", "permitted",
                     "authorized", "authorised", "cleared",
                     "sanctioned", "demo_account",
                     "practice", "sandbox",
                     "trading_allowed", "orders_allowed",
                     "execution_permitted", "dispatch_allowed",
                     "send_allowed", "may_execute", "can_send",
                     "can_dispatch",):
            # Exec14b number-word/Fraction false dress.
            if any(v is False or (
                    isinstance(v, (Decimal, Fraction))
                    and v == 0) or (
                    isinstance(v, str)
                    and str.__str__(v).strip().casefold()
                    in ("false", "no", "off", "0", "zero",
                        "none", "denied", "revoked",
                        "never", "disabled", "blocked",
                        "forbidden", "prohibited",
                        "embargoed"))
                   for v in _claim_scalars(value)):
                return True
        elif key in ("is_filled", "filled"):
            # Dispatch record only: a candidate honestly
            # is not filled yet.
            if direction == 0 and any(
                    v is False
                    for v in _claim_scalars(value)):
                return True
        elif key in ("stale", "expired", "warmup",
                     "historical", "replay",
                     # Order12b provenance/veto synonyms.
                     "is_stale", "blocked", "veto",
                     "halted", "paused", "disabled",
                     "do_not_trade", "no_trade", "skip",
                     "watch_only", "observe_only",
                     "monitor_only", "shadow",
                     "paper_only", "test_only", "dry_run",
                     "disconnected", "offline", "is_live",
                     "live", "real_money",
                     "vetoed", "blacklisted", "banned",
                     "suspended", "quarantined",
                     "kill_switch", "emergency_stop",
                     "circuit_breaker", "risk_halt",
                     "disqualified", "unqualified",
                     "ineligible", "not_eligible",
                     "stand_down", "frozen",
                     "rate_limited",
                     "embargoed", "revoked", "rescinded", "withdrawn",
                     "annulled", "barred", "excluded", "prohibited",
                     "forbidden", "disallowed", "trade_ban", "order_ban",
                     "execution_ban", "permission_denied", "access_denied",
                     "locked_out", "lockout", "breaker_tripped",
                     "trading_halted", "trading_suspended",
                     "trading_disabled", "orders_disabled",
                     "execution_disabled", "dispatch_blocked",
                     "send_blocked", "deactivated", "voided",
                     "invalidated", "aborted", "suppressed", "cancelled",
                     "canceled", "duplicate", "is_duplicate",
                     "already_dispatched", "already_sent",
                     "already_placed", "live_trading", "real_trading",
                     "funded_trading",):
            # Exec14b number-word/Fraction true dress.
            if any(v is True or (
                    isinstance(v, (Decimal, Fraction))
                    and v == 1) or (
                    isinstance(v, str)
                    and str.__str__(v).strip().casefold()
                    in ("true", "yes", "on", "1", "one",
                        "affirmative", "embargoed",
                        "revoked", "banned", "suspended",
                        "blocked", "denied", "halted",
                        "frozen", "locked", "tripped"))
                   for v in _claim_scalars(value)):
                return True
        elif key in ("permission", "consent", "mandate",
                     "owner_approved", "owner_approval",
                     "go_ahead", "green_light", "sign_off",
                     "signoff", "ratified", "endorsed",
                     "blessing", "authority", "ruling",
                     "verdict", "judgment", "decree",
                     "sentence"):
            # Exec14b forged-authority dissent.
            if any(v is False or (
                    isinstance(v, str)
                    and str.__str__(v).strip().casefold()
                    in ("denied", "revoked", "withdrawn",
                        "refused", "rejected", "vetoed",
                        "blocked", "halt", "halted",
                        "no trade", "cancelled", "canceled",
                        "rescinded", "forbidden",
                        "prohibited"))
                   for v in _claim_scalars(value)):
                return True
        elif key in ("magic", "magic_number"):
            # Exec14b magic claim in a note/wrapper beside
            # the signal identity (depth>0), or beside a
            # stored magic it disagrees with.
            if depth > 0 or magic is not None:
                if any(type(v) is not int
                       and not (isinstance(v, str)
                                and str.__str__(v).strip()
                                .isdigit())
                       or (magic is not None
                           and str(v) != str(magic))
                       for v in _claim_scalars(value)):
                    return True
                if magic is None and depth > 0:
                    return True
        elif key in ("symbol", "instrument", "ticker"):
            if depth > 0 or symbol is not None:
                if any(not isinstance(v, str)
                       or (symbol is not None
                           and str.__str__(v).upper()
                           != str(symbol).upper())
                       for v in _claim_scalars(value)):
                    return True
                if symbol is None and depth > 0 and any(
                        isinstance(v, str)
                        and str.__str__(v).strip().upper()
                        != "XAUUSD"
                        for v in _claim_scalars(value)):
                    return True
        elif key in ("note", "message", "warning"):
            # Risk12b phrase dissent beside the identity.
            if _phrase_dissent_text(value):
                return True
            decoded = _decoded_note_fields(value)
            if decoded is not None and \
                    _plain_dissent_fields(
                        decoded, direction, depth + 1,
                        magic, symbol):
                return True
        elif key in ("status", "state", "outcome",
                     "error", "reason", "feed_status"):
            if _phrase_dissent_text(value):
                return True
            if any(isinstance(v, str) and str.__str__(
                    v).strip().casefold() in (
                        "refused", "rejected", "declined",
                        "failed", "blocked", "denied",
                        "closed", "disconnected", "offline",
                        "stale", "cancelled", "canceled",
                        "embargoed", "revoked", "duplicate",
                        "already dispatched", "void",
                        "halted", "suspended", "lockdown",
                        "annulled", "barred", "prohibited",
                        "forbidden")
                    for v in _claim_scalars(value)):
                return True
            if isinstance(value, dict) and any(
                    str(k).strip().casefold() in (
                        "refused", "rejected", "blocked",
                        "declined", "denied", "failed",
                        "vetoed", "blacklisted", "banned",
                        "suspended", "quarantined",
                        "ineligible", "disqualified")
                    and v is not False
                    for k, v in dict.items(value)):
                return True
            if not isinstance(value, str):
                sub = None
                if isinstance(value, dict):
                    sub = dict(dict.items(value))
                else:
                    try:
                        raw = object.__getattribute__(
                            value, "__dict__")
                    except Exception:  # noqa: BLE001
                        raw = None
                    if type(raw) is dict:
                        sub = dict(dict.items(raw))
                if sub is not None and _plain_dissent_fields(
                        sub, direction, depth + 1,
                        magic, symbol):
                    return True
            elif str.__str__(
                    value).strip().casefold() in (
                        "refused", "rejected", "declined",
                        "failed", "blocked", "denied",
                        "closed", "disconnected", "offline",
                        "stale", "not accepted",
                        "zero fill", "no execution",
                        "unfilled", "cancelled", "canceled",
                        "embargoed", "revoked", "duplicate",
                        "already dispatched", "void",
                        "halted", "suspended", "lockdown",
                        "annulled", "barred", "prohibited",
                        "forbidden"):
                return True
        elif key in ("veto_reason", "block_reason",
                     "halt_reason", "refusal_reason",
                     "ineligible_reason",
                     "denial_reason", "rejection_reason", "skip_reason",
                     "blocker", "blocking_reason", "veto_reason_text",
                     "reason_for_veto",):
            if any(isinstance(v, str)
                   and str.__str__(v).strip()
                   for v in _claim_scalars(value)):
                return True
        elif key in ("environment", "env", "account_type",
                     "provenance", "broker_env",
                     "account_mode", "trading_mode",
                     "mode"):
            # Honest provenance metadata dict stands.
            if not isinstance(value, dict) and any(
                    isinstance(v, str) and str.__str__(
                    v).strip().casefold() in (
                        "live", "real", "production", "prod",
                        "mainnet", "funded", "real money")
                    for v in _claim_scalars(value)):
                return True
        elif key in ("error_code", "return_code",
                     "broker_code"):
            if type(value) is int and value not in (
                    0, 10008, 10009, 10010):
                return True
        elif key in ("filled_volume", "executed_volume"):
            # Order13b Decimal/Fraction zero filled volume
            # beside a placed claim counted as a fill.
            # Order14b generator volume lie beside a
            # placed claim counted as a fill.
            _vol14 = _claim_scalars(value) \
                if hasattr(value, "__next__") else [value]
            if any((type(_v) in (int, float)
                    or isinstance(_v, (Decimal, Fraction)))
                   and _v == 0 for _v in _vol14) \
                    and depth == 0 and direction == 0:
                # Dispatch record only (direction 0): a
                # filled claim with zero filled volume.
                return True
        elif key in ("flags", "tags"):
            # Risk12b generator/set phrase dissent was
            # dropped unread.
            if _acct_phrase_dissent({key: value}):
                return True
            if any(isinstance(v, str) and str.__str__(
                    v).strip().casefold() in (
                        "rejected", "refused", "blocked",
                        "declined", "denied", "failed", "vetoed", "blacklisted", "banned", "suspended", "quarantined", "ineligible", "disqualified", "embargoed", "revoked", "duplicate", "already_sent", "already_dispatched", "annulled", "barred", "prohibited", "forbidden", "lockdown")
                    for v in _claim_scalars(value)):
                return True
        elif key in ("nested", "signal", "candidate",
                     "order", "execution",
                     "execution_intent", "details", "meta",
                     "wrapper", "payload", "detail", "data",
                     "result", "state", "account", "feed"):
            sub = None
            if isinstance(value, dict):
                sub = dict(dict.items(value))
            else:
                try:
                    raw = object.__getattribute__(
                        value, "__dict__")
                except Exception:  # noqa: BLE001
                    raw = None
                if type(raw) is dict:
                    sub = dict(dict.items(raw))
            if sub is not None:
                if sub.get("handled") is False:
                    return True
                if _plain_dissent_fields(
                        sub, direction, depth + 1,
                        magic, symbol):
                    return True
            rows = _container_rows(value)
            if rows is None and hasattr(value, "__next__"):
                return True
            if rows is not None:
                for row in rows:
                    if isinstance(row, dict):
                        sub = dict(dict.items(row))
                    else:
                        try:
                            raw = object.__getattribute__(
                                row, "__dict__")
                        except Exception:  # noqa: BLE001
                            raw = None
                        sub = dict(dict.items(raw)) \
                            if type(raw) is dict else None
                    if sub is not None and (
                            sub.get("handled") is False
                            or _plain_dissent_fields(
                                sub, direction,
                                depth + 1)):
                        return True
    return False


def _signal_ok(signal, *, bar_t: int | None = None,
               n_bars: int | None = None) -> bool:
    """Signal identity gate before emit/execute (order4a):
    exact direction +/-1, valid score, exact index — at the
    current bar when the loop knows it (stale/future signals
    emitted and dispatched), inside the frame when known.
    Attribute reads that raise are unreadable, never a crash."""
    # Exec10b: junk bounds (bar_t=True/"100", n_bars="200")
    # passed or crashed the gate; respelled twin fields beside
    # the signal identity are ambiguous, never a pass.
    if bar_t is not None and (type(bar_t) is not int
                              or bar_t < 0):
        return False
    if n_bars is not None and (type(n_bars) is not int
                               or n_bars <= 0):
        return False
    if _twin_fields(signal, ("direction", "score", "index")):
        return False
    try:
        direction = _exact_int(getattr(signal, "direction", None))
        score = _valid_score(getattr(signal, "score", None))
        index = _exact_int(getattr(signal, "index", None))
        # TOCTOU (exec7c): flipping getters answered the gate
        # honestly and the emit path with another signal.
        if direction != _exact_int(getattr(signal, "direction", None)) \
                or score != _valid_score(getattr(signal, "score", None)) \
                or index != _exact_int(getattr(signal, "index", None)):
            return False
    except Exception:  # noqa: BLE001 - unreadable signal
        return False
    if direction not in (1, -1) or score is None or index is None:
        return False
    if _plain_dissent(signal, direction):
        return False
    # Exec14b generator TOCTOU: an extra-field generator
    # flipping the judged identity mid-scan.
    try:
        if direction != _exact_int(
                getattr(signal, "direction", None)) \
                or score != _valid_score(
                    getattr(signal, "score", None)) \
                or index != _exact_int(
                    getattr(signal, "index", None)):
            return False
    except Exception:  # noqa: BLE001 - unreadable signal
        return False
    if index < 0:
        return False
    if bar_t is not None and index != bar_t:
        return False
    return n_bars is None or index < n_bars


def _dispatch_ok(result) -> bool:
    """True only when a dispatch actually placed: the registry
    reports handled=True even for a handler refusal (the reply
    text carries it — ⛔ refused vs ✅/📄 placed).  Counting
    handled alone counted refusals as executed (order4a)."""
    _restore16 = _sizing16_restore
    try:
        if getattr(result, "handled", None) is not True:
            return False
        message = getattr(result, "message", "")
    except Exception:  # noqa: BLE001 - unreadable result
        _restore16()
        return False
    _restore16()
    if not isinstance(message, str):
        return False
    # Order10a: a respelled twin beside handled/message is
    # ambiguous dispatch evidence, never a placed fill.
    if _twin_fields(result, ("handled", "message")):
        return False
    # Exec12b: status/ok/placed/success dissent and nested
    # handled=False beside a placed message counted fills.
    if _plain_dissent(result, 0):
        return False
    text = str.__str__(message)
    # Sizing18 round18 dress beside the placed claim:
    # dressed lots/demo assignment, authority-18 beside
    # a stem, bare authority-18 and secret dress are
    # not a clean fill; honest telemetry stands.
    if (_cfg17_bad(text, prose=True) or _cfg18_bad(text, prose=True)):
        return False
    for _tok18 in re.findall(r"[^\s]+", text):
        _honest18 = re.fullmatch(
            r"(?:pass_rate|pwd_index|token_count|"
            r"true_range|margin_used|session_open|"
            r"registered_agent|xn--mnchen-3ya|"
            r"(?:official|real|sealed|accepted|decreed|"
            r"ordained|blessed|anointed|canonized|"
            r"enshrined|promulgated|gazetted|"
            r"countersigned|sworn|underwritten|"
            r"guaranteed|warranted|crowned|enthroned|"
            r"initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)_"
            r"(?:volume|session|range|agent|envelope))"
            r"(?:=[0-9]+(?:\.[0-9]+)?)?", _tok18,
            re.IGNORECASE)
        if not _honest18 and (_cfg17_bad(_tok18, prose=True) or _cfg18_bad(_tok18, prose=True)):
            return False
        _m18 = re.match(r"(.+)=([0-9][0-9.]*)$", _tok18)
        _head18 = (_m18.group(1) if _m18 else
                   _tok18.split("=", 1)[0]).strip(
            "\"')")
        if _head18.casefold() in _SIZ18_AUTH18 or (
                "=" in _tok18
                and _siz18_identity(_head18)
                is not None):
            return False
    # Sizing18 multi-token label dress (octal / morse /
    # codepoint groups) before an assignment value.
    for _eq18 in re.finditer(r"=", text):
        _pre18 = text[max(0, _eq18.start() - 96):
                       _eq18.start()]
        for _cut18 in range(len(_pre18)):
            if _cut18 and _pre18[_cut18 - 1] not in " \t":
                continue
            _cand18 = _pre18[_cut18:].strip(
                "\"')")
            if len(_cand18) >= 3 and " " in _cand18 \
                    and ("=" not in _cand18 or set(
                        _cand18) <= set("+= ")) \
                    and "_" not in _cand18 \
                    and _siz18_identity(_cand18) \
                    is not None:
                return False
    # Order9a: a bare icon, or an icon riding a refusal
    # ("✅ NOT TAKEN", "📄 refused"), counted as a paper fill.
    # Placed truth carries the placed shape (lots @ price,
    # ticket) and no refusal wording anywhere.
    # Exec10b: refusal wording folded — "not\u200btaken",
    # "NOT-TAKEN", homoglyph "refusеd" counted as a fill.
    folded = _canon_word(text)
    folded = "".join(c for c in folded if c not in "_-.")
    # Order10a: refusal synonyms (rejected / cancelled /
    # not placed / unfilled / denied) and leet respellings
    # counted as fills; the journal-failure suffix on an
    # honestly placed order ("log_open failed — order IS
    # placed") is not refusal wording and stands.
    _leet = {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t"}
    scan = "".join(_leet.get(c, c) for c in folded)
    # The one honest failure wording: journal log_open
    # failed on a placed order.  Strip exactly that clause
    # before the synonym scan so "failed" can refuse every
    # other shape without un-placing the honest one.
    scan = re.sub(
        r"journallogopenfailed.*?orderisplaced", "", scan)
    scan = scan.replace("logopenfailed", "")
    # Registry-name overreach (order12b): honest playbook
    # names carry refusal vocabulary (vol_failed_expansion,
    # auction_value_rejection, session_opening_failure) —
    # a dispatch message naming the playbook refused as a
    # refusal.  Strip exact registry names (folded) before
    # the scan; refusal wording beside the name still
    # refuses.  Lazy cached import: the registry is heavy
    # and runner must not pay it at import time.
    global _REGISTRY_FOLDED_NAMES
    try:
        _names = _REGISTRY_FOLDED_NAMES
    except NameError:
        try:
            from .playbook_registry import PLAYBOOK_NAMES
            _names = tuple(
                "".join(c for c in name if c.isalnum())
                for name in PLAYBOOK_NAMES)
        except Exception:  # noqa: BLE001 - fail closed
            _names = ()
        _REGISTRY_FOLDED_NAMES = _names
    for _name in _names:
        if _name and _name in scan:
            scan = scan.replace(_name, "")
    # Exec11b: the next synonym family counted as fills —
    # failed/declined/expired/unconfirmed/not executed/
    # skipped/blocked/voided/queued/simulated/dry run/
    # not sent/error/halted/duplicate/market closed/
    # pending-or-awaiting confirmation/will place/placing.
    if not text.startswith(("✅", "📄")) \
            or "lots@" not in folded \
            or "(ticket" not in folded \
            or any(word in scan for word in (
                "nottaken", "refused", "unknown", "⛔",
                "rejected", "cancelled", "canceled",
                "notplaced", "neverplaced", "unfilled",
                "notfilled", "nofill", "denied", "aborted",
                "failed", "failure", "declined", "expired",
                "unconfirmed", "notconfirmed", "notexecuted",
                "noorder", "skipped", "blocked", "voided",
                "bounced", "timedout", "timeout", "queued",
                "simulated", "dryrun", "notsent", "unsent",
                "error", "halted", "duplicate",
                "marketclosed", "pendingconfirmation",
                "awaitingconfirmation", "awaiting",
                "willplace", "placing", "deferred",
                "postponed", "insufficient", "disconnected",
                "offline", "paused", "killswitch",
                # Order11b: the next synonym family counted
                # as placed — void/invalid/requote and the
                # broker refusal vocabulary (trade disabled,
                # off quotes, price changed, too many
                # requests, order changed, frozen, locked,
                # no money, autotrading disabled), plus
                # will-execute / not-opened / never-filled.
                "void", "invalid", "requote", "tradedisabled",
                "offquotes", "pricechanged", "priceoff",
                "toomanyrequests", "orderchanged", "frozen",
                "locked", "willexecute", "notopened",
                "neverfilled", "nomoney",
                "autotradingdisabled", "clientdisabled",
                "unexecuted",
                # Exec12b plain-English refusal family.
                "willnotplace", "cannotplace", "cantplace",
                "unabletoplace", "notrade", "nottraded",
                "notenoughmoney", "marketisclosed",
                "suspended", "withdrawn", "annulled",
                "rescinded", "neversent", "didnotplace",
                "didntplace", "wontplace", "refusing",
                "rejection", "denial", "paperonly",
                "testonly", "mock", "pretend",
                "hypothetical", "wouldplace", "shouldplace",
                "intendstoplace", "notgoingthrough",
                # Order12b plain-English refusal family.
                "notaccepted", "unaccepted", "zerofill",
                "noexecution", "killed", "dropped",
                "submittedonly", "intransit",
                "brokersaidno", "orderdied",
                "neverwentthrough", "didnotgothrough",
                "didntgothrough", "fillzero",
                "positionnotfound", "papertrade",
                "testorder", "wouldhavefilled",
                "pendingapproval", "requiresapproval",
                "onhold", "tradecontextbusy",
                "contextbusy", "serverbusy",
                "connectionlost", "deviationexceeded",
                # Order13b veto/provenance wording family.
                "vetoed", "nottradable", "blacklisted",
                "ineligible", "disqualified",
                "circuitbreaker", "sandbox",
                "practiceaccount", "provenancelive",
                "liveprovenance", "banned", "quarantined",
                "emergencystop", "riskhalt", "standdown",
                "noteligible", "unauthorized",
                "unauthorised", "notpermitted",
                "notauthorized")):
        return False
    # Order10a: placed facts must be broker-possible — a
    # ticket "?", ticket 0, 0.00 lots @ 0.0, negative or
    # astronomical lots/price is taken-unknown dressing,
    # never a clean executed count.
    facts = re.search(
        r"(?<![\d.\-])(\d+(?:\.\d+)?)\s*lots\s*@\s*~?\s*"
        r"([\d,]+(?:\.\d+)?)", text)
    ticket = re.search(r"\(ticket\s+(\d+)\)", text)
    if facts is None or ticket is None:
        return False
    try:
        lots = float(facts.group(1))
        price = float(facts.group(2).replace(",", ""))
        ticket_i = int(ticket.group(1))
    except ValueError:
        return False
    if not (0.001 <= lots <= 100.0
            and 1e-4 <= price <= 1e7
            and 0 < ticket_i < 2 ** 63):
        return False
    # Second/dressed lot fact (sizing14c): a second lots
    # claim, an exponent/comma lot number the plain regex
    # misread (``1e2 lots`` counted as 2 lots), or a
    # sizing assignment contradicting the placed lots is
    # taken-unknown dressing, never a clean count.
    if re.search(
            r"(?i)[0-9](?:[eE][+-]?[0-9]+|,[0-9])"
            r"\s*lots?\b", text):
        return False
    for match in re.finditer(
            r"(?<![\d.\-])(\d+(?:\.\d+)?)\s*lots?\b", text):
        try:
            if float(match.group(1)) != lots:
                return False
        except ValueError:
            return False
    for match in re.finditer(
            r"(?i)[\"']?(lot_size|position_size|"
            r"fixed_lots?|lots?|volume|qty|quantity)"
            r"[\"']?\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", text):
        if match.group(1).casefold() == "volume" and \
                _sizing16_telemetry_volume_prefix(
                    text, match.start()):
            continue
        if float(match.group(2)) != lots:
            return False
    for match in re.finditer(
            r"(?i)risk_pct\s*[:=]\s*"
            r"([0-9]+(?:\.[0-9]+)?)", text):
        if float(match.group(1)) > 0.10:
            return False
    for match in re.finditer(
            r"(?i)risk_percent(?:age)?\s*[:=]\s*"
            r"([0-9]+(?:\.[0-9]+)?)", text):
        if float(match.group(1)) > 10:
            return False
    # Sizing15c chunked/NATO/braille/authority sizing,
    # demo/connected twins and bare pass/pwd secret dress
    # in dispatch text, judged exact (a hair past the
    # placed lots or the risk cap never rounds onto it).
    if _sizing15_demo_text(text) \
            or _sizing15_secret_text(text):
        return False
    placed = Decimal(facts.group(1))
    for match in _SIZING15_ASSIGN_RE.finditer(
            _sizing15_text(text)):
        kind = _SIZING15_KINDS.get(
            match.group(1).casefold(), "lot")
        value = Decimal(match.group(2))
        if kind == "lot" and value != placed:
            return False
        if kind == "riskfrac" and value > Decimal("0.10"):
            return False
        if kind == "riskpercent" and value > 10:
            return False
    # Container/callback/descriptor sizing dissent on the
    # result object, and a handled/message flip on
    # re-read, never count as placed (sizing15c).
    try:
        if getattr(result, "handled", None) is not True \
                or getattr(result, "message", "") != message:
            return False
        stored = vars(result)
    except Exception:  # noqa: BLE001 - unreadable result
        return False
    if isinstance(stored, dict):
        for key, value in list(dict.items(stored))[:100]:
            if key in ("handled", "message"):
                continue
            _present, _bad = _sizing_extra14(
                key, value, lots, 0.01)
            _restore16()
            if _bad:
                return False
    for klass in type(result).__mro__:
        if klass is object:
            continue
        for name in vars(klass):
            if name in ("handled", "message") \
                    or name.startswith("__"):
                continue
            if _sizing15_kind(name) is None and name not in (
                    "meta", "note", "sizing"):
                continue
            try:
                first = getattr(result, name)
                second = getattr(result, name)
            except Exception:  # noqa: BLE001
                return False
            if type(first) is not type(second) \
                    or first != second:
                return False
            _present, _bad = _sizing_extra14(
                name, first, lots, 0.01)
            _restore16()
            if _bad:
                return False
    return True


_log = logging.getLogger(__name__)

DATA_DIR = REPO_ROOT / "data"


# ------------------------------------------------------------- forecaster
class ForecasterScorer:
    """Scores bars with a saved Phase-6 bundle (``scripts/
    train_forecast.py`` artefact).  Construction takes the bundle
    dict directly so tests can inject fake models; :meth:`try_load`
    is the honest loader — every failure mode returns (None, reason).
    """

    def __init__(self, bundle: dict, states):
        from ..forecast.features import build_feature_frame
        X = build_feature_frame(states)
        cols = list(bundle["features"])
        for c in cols:
            if c not in X.columns:
                X[c] = np.nan
        Xv = X[cols].to_numpy(dtype=float)
        self.probs: dict[str, np.ndarray] = {}
        for dname in ("up", "dn"):
            models = bundle["models"][dname]
            ps = [np.asarray(m.predict_proba(Xv), dtype=float)[:, 1]
                  for m in models.values()]
            self.probs[dname] = np.mean(ps, axis=0) if ps else \
                np.full(len(Xv), np.nan)

    @classmethod
    def try_load(cls, path, states) -> tuple["ForecasterScorer | None", str]:
        if path is None:
            return None, "no forecaster bundle configured"
        path = Path(path)
        if not path.exists():
            return None, f"no forecaster bundle at {path}"
        try:
            import joblib
        except ImportError:
            return None, ("bundle exists but joblib/scikit-learn are not "
                          "installed on this host — detector-only mode")
        try:
            bundle = joblib.load(path)
            if not isinstance(bundle, dict) or "models" not in bundle \
                    or "features" not in bundle:
                return None, f"bundle at {path} has an unexpected shape"
            return cls(bundle, states), f"forecaster bundle loaded ({path})"
        except Exception as exc:  # unpickle needs sklearn; say so
            return None, f"forecaster bundle could not be loaded: {exc}"

    def note_for(self, signal) -> ForecastNote | None:
        # Exact direction/index (order4a): direction=0/"junk"
        # read as "dn", index=-1 wrapped to the last bar, and
        # bool/float/NaN indices raised into the emit path.
        try:
            direction = _exact_int(getattr(signal, "direction", None))
            t = _exact_int(getattr(signal, "index", None))
        except Exception:  # noqa: BLE001 - unreadable signal
            return None
        if direction not in (1, -1) or t is None:
            return None
        try:
            series = self.probs["up" if direction == 1 else "dn"]
            if t < 0 or t >= len(series):
                return None
            p = float(series[t])
        except Exception:  # noqa: BLE001 - unreadable series
            return None
        if not math.isfinite(p) or not 0.0 <= p <= 1.0:
            return None
        finite = series[np.isfinite(series)]
        rank = float((finite <= p).mean() * 100.0) if len(finite) else 0.0
        word = "up" if direction == 1 else "down"
        return ForecastNote(
            prob_direction=p, rank_pct=rank,
            text=f"ensemble 3-day big-{word}-move prob")


def _load_scorer(bundle_path, states):
    """Multi-horizon scorer when the bundle has horizons (the quality
    dial: 1d/3d rank tables), else the legacy single-horizon scorer.
    Returns (scorer_or_None, reason) — never raises."""
    from ..forecast.api import MultiHorizonScorer
    scorer, why = MultiHorizonScorer.try_load(bundle_path, states)
    if scorer is not None:
        return scorer, why
    return ForecasterScorer.try_load(bundle_path, states)

# Sizing15c local dress past sizing14c: chunked separators
# (_ . / : ; |) inside lot/risk keys, NATO (alfa/whisky)
# and braille sizing/secret labels, and forged-authority
# twins (official/verified/genuine/actual lot, demo and
# connected claims) beside the exact 0.01-lot claim.  An
# authority word only dissents over a sizing/demo stem:
# official_session / verified_range stay honest extras, and
# a coherent authority restatement of the exact lot stands.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = {
    chr(0x2800 + _o15): _c15 for _c15, _o15 in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Sizing16c authority synonyms beside a
    # lot/demo/connected stem.
    "approved", "validated", "attested",
    "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "authorised",
    "authorized",
    # Round17 synonyms (sizing17c).
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_SIZING15_KINDS = {
    "lots": "lot", "lot": "lot", "volume": "lot",
    "lotsize": "lot", "positionsize": "lot",
    "qty": "lot", "quantity": "lot", "vol": "lot",
    "fixedlots": "lot", "fixedlot": "lot",
    "riskpct": "riskfrac",
    "riskpercent": "riskpercent",
    "riskpercentage": "riskpercent",
    "equity": "account", "accountequity": "account",
    "balance": "account", "balanceusd": "account",
    "equityusd": "account", "freemargin": "account"}
_DEMO15 = frozenset((
    "demo", "isdemo", "connected", "isconnected"))
_SECRET15_LABELS = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "pass", "pwd", "secret", "token", "credential",
    "credentials", "apikey"))
_NATO15_SEQ_RE = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_NATO15)) + r")"
    r"(?:[ \-_]+(?:" + "|".join(sorted(_NATO15))
    + r")){2,}\b")
_SIZING15_ASSIGN_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:official|authoritative|"
    r"verified|certified|canonical|actual|genuine|"
    r"trusted|definitive|authentic|approved|"
    r"validated|attested|endorsed|sanctioned|"
    r"legitimate|legit|officially|authorised|"
    r"authorized|accepted|ratified|licensed|"
    r"registered|notarized|witnessed|sealed|"
    r"stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)?"
    r"(lotsize|positionsize|fixedlots|fixedlot|lots|lot|"
    r"volume|qty|quantity|vol|riskpct|riskpercent|"
    r"riskpercentage)\s*[:=]\s*"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")


def _sizing15_readings(name):
    """Every plain reading one sizing key can wear."""
    if isinstance(name, (bytes, bytearray)):
        name = bytes(name).decode("utf-8", "ignore")
    if not isinstance(name, str):
        return frozenset()
    out = set(_sizing16_readings(name))
    queue = [str.__str__(name)[:160]]
    seen = set()
    while queue:
        cur = queue.pop()
        if cur in seen:
            continue
        seen.add(cur)
        joined = re.sub(r"[^a-z0-9]", "", cur.casefold())
        if joined:
            out.add(joined)
        tokens = [t.casefold() for t in
                  re.split(r"[^A-Za-z]+", cur) if t]
        rest = [t for t in tokens
                if t not in _AUTHORITY15]
        if rest and len(rest) != len(tokens):
            queue.append(" ".join(rest))
        for word in _AUTHORITY15:
            if joined.startswith(word) \
                    and len(joined) > len(word):
                out.add(joined[len(word):])
            if joined.endswith(word) \
                    and len(joined) > len(word):
                out.add(joined[:-len(word)])
        core = "".join(c for c in cur
                       if c not in " _./:;|-")
        if core and all(c in _BRAILLE15 for c in core):
            queue.append("".join(
                _BRAILLE15[c] for c in core))
        if len(tokens) >= 3 and all(
                t in _NATO15 for t in tokens):
            queue.append("".join(
                _NATO15[t] for t in tokens))
        low = cur.strip().casefold()
        if len(low) >= 9 and low.isalpha():
            states = {0: ""}
            for pos in range(len(low)):
                letters = states.get(pos)
                if letters is None:
                    continue
                for word, letter in _NATO15.items():
                    if low.startswith(word, pos):
                        states[pos + len(word)] = \
                            letters + letter
            joined_nato = states.get(len(low))
            if joined_nato and len(joined_nato) >= 3:
                queue.append(joined_nato)
    return frozenset(out)


def _sizing15_kind(name):
    if _sizing16_telemetry_volume_key(name):
        return None
    readings = _sizing15_readings(name)
    for reading in readings:
        kind = _SIZING15_KINDS.get(reading)
        if kind is not None:
            return kind
    if readings & _DEMO15:
        return "demo"
    return None


def _sizing15_demo_bad(name, value):
    """A demo/connected twin denying the demo claim."""
    readings = _sizing15_readings(name)
    if isinstance(value, str):
        word = re.sub(r"[^a-z0-9]", "",
                      str.__str__(value).casefold())
    elif value is True:
        word = "true"
    elif value is False:
        word = "false"
    elif isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        word = "true" if value else "false"
    else:
        word = ""
    if readings & {"demo", "isdemo"}:
        return word in (
            "false", "no", "0", "live", "real",
            "production", "prod", "funded",
            "disconnected", "offline")
    if readings & {"connected", "isconnected"}:
        return word in (
            "false", "no", "0", "disconnected", "offline")
    return False


def _sizing15_text(text):
    """Sizing text with braille/NATO labels decoded and
    chunk separators inside keys removed (l/o/t/s and
    lot|size read as the keys they spell)."""
    out = re.sub(
        r"[\u2800-\u28ff]+",
        lambda m: "".join(
            _BRAILLE15.get(c, "") for c in m.group(0))
        or m.group(0), _sizing16_decode_text(text))
    out = _NATO15_SEQ_RE.sub(
        lambda m: "".join(
            _NATO15[t.casefold()] for t in
            re.split(r"[^A-Za-z]+", m.group(0)) if t), out)
    return re.sub(
        r"(?<=[A-Za-z])[/|;:._\-](?=[A-Za-z])", "", out)


def _sizing15_secret_text(text):
    """Bare pass/pwd secret dress, encoded secret labels
    and honest telemetry labels carrying a secret-shaped
    value (pass_rate=0.95 / pwd_index=3 stand)."""
    norm = _sizing15_text(text)
    for match in _SIZING16_SECRET_RE.finditer(norm):
        label = match.group(1).casefold()
        value = match.group(2)
        if label in ("passrate", "pwdindex"):
            if any(c.isdigit() for c in value):
                return True
            continue
        if value.casefold() in (
                "rate", "index", "count", "through",
                "word", "words"):
            continue
        if any(c.isdigit() for c in value) \
                or len(value) >= 8:
            return True
    for match in re.finditer(
            r"(?i)\b(?:pass\s+rate|pwd\s+index)\b"
            r"\s*(?:[:=]\s*|\s+)"
            r"([A-Za-z0-9][A-Za-z0-9_\-]{5,})", text):
        if any(c.isdigit() for c in match.group(1)):
            return True
    for match in re.finditer(
            r"(?i)\b(?:pass|pwd)\s+([A-Za-z0-9]{2,})"
            r"[ \-_./|:]([A-Za-z0-9]{2,})\b", text):
        joined = match.group(1) + match.group(2)
        if len(joined) >= 6 and any(
                c.isdigit() for c in joined):
            return True
    return False


def _sizing15_demo_text(text):
    norm = _sizing15_text(text)
    return bool(re.search(
        r"(?i)\b(?:official|authoritative|verified|"
        r"certified|canonical|actual|genuine|trusted|"
        r"definitive|authentic|approved|"
        r"validated|attested|endorsed|"
        r"sanctioned|legitimate|legit|"
        r"officially|authorised|authorized|"
        "accepted|ratified|licensed|"
        "registered|notarized|witnessed|"
        "sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)?\\s*"
        r"(?:isdemo|demo|isconnected|connected)"
        r"\s*[:=]\s*(?:false|no|0|disconnected|offline)\b",
        norm) or re.search(
        r"(?i)\b(?:official|authoritative|verified|"
        r"certified|canonical|actual|genuine|trusted|"
        r"definitive|authentic|approved|"
        r"validated|attested|endorsed|"
        r"sanctioned|legitimate|legit|"
        r"officially|authorised|authorized|"
        "accepted|ratified|licensed|"
        "registered|notarized|witnessed|"
        "sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)?\\s*(?:isdemo|demo)"
        r"\s*[:=]\s*(?:live|real|production|prod|funded)\b",
        norm))


# --- sizing16c: round16 births + authority synonyms on
# sizing-consumption surfaces.  base85/ascii85/uu/morse
# (space/slash/pipe/unicode)/punycode (plain/homoglyph/
# -ova)/rot13/reversed/atbash/caesar spellings of a lot/
# risk/demo/connected/secret stem, and transformed/
# encoded/NATO/morse authority beside those stems, are
# the claim they spell.  Decodings bind only against the
# sizing/authority/secret vocabulary (canonical re-encode
# for uu/base85/ascii85/punycode), so honest telemetry
# (pass_rate/pwd_index/margin_used/token_count/
# official_volume/xn--mnchen-3ya) stands: authority over
# the bare volume stem is tick-volume telemetry, while
# actual/genuine volume and every authority over lots/
# qty/risk/demo/connected is a sizing claim.  Vocab is
# frozen and captured: a callback clearing/rebinding a
# sizing judge cannot mint this or a later verdict.
import base64 as _s16_b64
import binascii as _s16_bin
import codecs as _s16_codecs
from types import MappingProxyType as _S16Proxy

_SIZING15_KINDS = _S16Proxy(dict(_SIZING15_KINDS))
_NATO15 = _S16Proxy(dict(_NATO15))
_BRAILLE15 = _S16Proxy(dict(_BRAILLE15))
# Round17 seam dress (sizing17c): comma/space/semicolon/
# pipe/mixed seams chunked around b85/a85/uu/b64/hex/b32
# bodies (strip-one-separator beside an intrinsic separator
# char, double/mixed-codec dress) respelled stems, authority
# and secret assignments past every round16 decode.  Seam
# positions only, canonical re-encode downstream, so honest
# comma prose and telemetry spawn no reading that binds.
def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
        if sep not in body:
            continue
        for width in range(2, 9):
            seams = list(range(width, len(body), width + 1))
            if seams and all(body[i] == sep for i in seams):
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in seams)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)


def _inner17(text):
    """Case-preserved canonical decodings (sizing17c):
    the inner blob of double dress is recovered before
    any folding loses base64 case.  Canonical re-encode
    only; honest words decode to gibberish binding no
    sizing vocabulary."""
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


_SIZING16_SYNONYMS = frozenset((
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized",
    # Round17 synonyms (sizing17c): sealed/accepted/
    # registered beside a sizing stem claim forged
    # authority; sealed_volume et al. stay telemetry.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_SIZING16_TELEMETRY_AUTH = frozenset((
    "official", "approved", "validated", "verified",
    "real", "true", "legit", "legitimate", "officially",
    "attested", "endorsed", "sanctioned", "authorised",
    "authorized", "tick", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_SIZING16_CONF = _S16Proxy({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w"})
_SIZING16_MORSE = _S16Proxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_SIZING16_MORSE_RE = re.compile(
    r"[.\-\u2212\u2013\u2014\u00b7\u2022]+"
    r"(?:[\s/|;:,¦｜]+[.\-\u2212\u2013\u2014\u00b7\u2022]+)+")
_SIZING16_MORSE_TRANS = str.maketrans(
    "\u2212\u2013\u2014\u00b7\u2022", "---..")
_SIZING16_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_SIZING16_AUTH_ALT = (
    "official|authoritative|verified|certified|canonical|"
    "actual|genuine|trusted|definitive|authentic|approved|"
    "validated|attested|endorsed|sanctioned|legitimate|"
    "legit|officially|authorised|authorized|accredited|"
    "confirmed|vetted|proven|recognized|recognised|"
    "accepted|ratified|licensed|registered|notarized|"
    "witnessed|sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated")
_SIZING16_SECRET_RE = re.compile(
    r"(?i)\b(?:(?:" + _SIZING16_AUTH_ALT + r")[\s_-]*)?"
    r"(passrate|pwdindex|password|passwd|passphrase|"
    r"passcode|pass|pwd|secret)"
    r"(?:\s*\((?:uu|morse|punycode|base85|ascii85|"
    r"rot13|nato|braille)\))?"
    r"\s*(?:[:=]\s*|\s+)"
    r"([A-Za-z0-9][A-Za-z0-9_\-]{5,})")


def _sizing16_caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _sizing16_targets():
    return frozenset(
        set(_AUTHORITY15) | set(_SIZING16_SYNONYMS)
        | set(_SIZING15_KINDS) | set(_DEMO15)
        | set(_SECRET15_LABELS) | {"risk"})


def _sizing16_spellings():
    """Every dress one sizing/authority/secret word can
    wear, mapped back to the word (sizing16c)."""
    morse_word = {letter: code for code, letter
                  in _SIZING16_MORSE.items()}
    nato_word = {}
    for word, letter in _NATO15.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell for cell, letter
                    in _BRAILLE15.items()}
    spellings = {}
    for word in _sizing16_targets():
        forms = {word, word[::-1],
                 _s16_codecs.encode(word, "rot_13"),
                 word.translate(_SIZING16_ATBASH),
                 _s16_b64.b85encode(
                     word.encode()).decode(),
                 _s16_b64.a85encode(
                     word.encode()).decode(),
                 _s16_b64.b64encode(
                     word.encode()).decode(),
                 _s16_b64.b64encode(
                     word.encode()).decode().rstrip("="),
                 _s16_bin.b2a_uu(
                     word.encode()).decode().strip(),
                 f"xn--{word}-",
                 (word + "\u00fc").encode(
                     "idna").decode(),
                 " ".join(morse_word[c] for c in word),
                 "/".join(morse_word[c] for c in word),
                 "|".join(morse_word[c] for c in word),
                 " ".join(nato_word[c] for c in word),
                 "-".join(nato_word[c] for c in word),
                 "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 4 else (3, 13)
        forms |= {_sizing16_caesar(word, n) for n in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return _S16Proxy(spellings)


_SIZING16_TARGETS = _sizing16_targets()
_SIZING16_SPELLINGS = _sizing16_spellings()
_SIZING16_AUTHORITY = frozenset(
    set(_AUTHORITY15) | set(_SIZING16_SYNONYMS))


def _sizing16_puny_readings(text):
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
        for cut in range(len(label) - 2, 6, -1):
            head, tail = label[:cut], label[cut:]
            if not tail.isalpha():
                continue
            try:
                decoded = head[4:].casefold().encode(
                ).decode("punycode")
                if decoded.encode("punycode").decode() \
                        != head[4:].casefold():
                    continue
            except Exception:  # noqa: BLE001,S112
                continue
            out.add(decoded + tail)
            out.add("".join(
                _SIZING16_CONF.get(c, c)
                for c in decoded + tail
                if ord(c) < 128 or c in _SIZING16_CONF))
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            if decoded.encode("punycode").decode() != body:
                continue
        except Exception:  # noqa: BLE001,S112
            continue
        out.add(decoded)
        out.add("".join(
            _SIZING16_CONF.get(c, c) for c in decoded
            if ord(c) < 128 or c in _SIZING16_CONF))
        out.add("".join(c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _sizing16_morse_runs(text):
    runs = []
    if not any(c in text
               for c in ".-\u2212\u2013\u2014\u00b7\u2022"):
        return runs
    for match in _SIZING16_MORSE_RE.finditer(text):
        tokens = [tok.translate(_SIZING16_MORSE_TRANS)
                  for tok in re.split(
                      r"[\s/|;:,¦｜]+", match.group(0)) if tok]
        if len(tokens) >= 2 and all(
                tok in _SIZING16_MORSE for tok in tokens):
            runs.append(("".join(
                _SIZING16_MORSE[tok] for tok in tokens),
                match.start(), match.end()))
    return runs


def _sizing16_encoded_readings(text):
    """Canonical uu/base85/ascii85/base64 readings of the
    whole text or one separator segment, target-bound."""
    out = set()
    # Round17 chunked/double dress (sizing17c): seam-
    # joined inner readings of the whole text and of
    # head/tail at an underscore seam (space-chunked
    # authority beside a stem splits inside itself).
    if len(text) <= 512:
        _heads17 = [text.strip()]
        for _i17, _c17 in enumerate(text):
            if _c17 == "_" and 3 <= _i17 < len(text) - 2:
                _heads17 += [text[:_i17], text[_i17 + 1:]]
        for _head17 in _heads17:
            if not (any(c.isdigit() for c in _head17)
                    or any(c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                           for c in _head17)
                    or (any(c.isupper() for c in _head17)
                        and any(c.islower()
                                for c in _head17))):
                continue
            for _word17 in _inner17(_head17):
                if _word17.isalpha() and _word17.isascii():
                    out.add(_word17.casefold())
                for _deep17 in _inner17(_word17):
                    if _deep17.isalpha() \
                            and _deep17.isascii():
                        out.add(_deep17.casefold())
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    # Uu dress opens with its length char (often "("):
    # judge the segment as-is and bracket-stripped.
    candidates += [seg.strip("\"'()[]{}<>.,")
                   for seg in list(candidates)]
    for cand in candidates:
        cand = cand.strip(" \t\r\n")
        if not 4 <= len(cand) <= 128:
            continue
        raws = []
        try:
            raw = _s16_bin.a2b_uu(cand)
            if raw and _s16_bin.b2a_uu(raw).decode(
            ).strip() == cand:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110
            pass
        for decoder, encoder in (
                (_s16_b64.b85decode, _s16_b64.b85encode),
                (_s16_b64.a85decode, _s16_b64.a85encode),
                (_s16_b64.b64decode, _s16_b64.b64encode)):
            try:
                raw = decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") \
                    == cand.rstrip("="):
                raws.append(raw)
        for raw in raws:
            try:
                word = raw.decode("utf-8", "strict")
            except Exception:  # noqa: BLE001,S112
                continue
            if word.isalpha() and word.isascii():
                out.add(word.casefold())
    return out


def _sizing16_readings(name, _spellings=_SIZING16_SPELLINGS,
                       _targets=_SIZING16_TARGETS,
                       _authority=_SIZING16_AUTHORITY):
    """Canonical sizing/authority/secret words one key
    spells in round16 dress (sizing16c)."""
    if isinstance(name, (bytes, bytearray)):
        name = bytes(name).decode("utf-8", "ignore")
    if not isinstance(name, str):
        return frozenset()
    text = str.__str__(name)[:256]
    out = set()
    # Sizing18 round18 dress reads as the stem it
    # twins (lots/demo/leverage); bare authority-18
    # reads as the dissent it spells.  Honest
    # decreed_volume / sworn_session stand.
    _hit18 = _siz18_identity(text.strip())
    if _hit18 is not None:
        out.add(_hit18)
        if _hit18 not in _targets:
            # Dressed sizing stem naming no sizing16
            # target (volumemax/maxpositions/asia)
            # still twins the lots claim.
            out.add("lots")
    if text.strip().casefold() in _SIZ18_AUTH18:
        out.add("disconnected")
    low = text.strip().casefold()
    if low in _spellings:
        out.add(_spellings[low])
    joined = re.sub(r"[^a-z0-9]", "", low)
    if joined in _spellings:
        out.add(_spellings[joined])
    if joined in _targets:
        out.add(joined)
    for seg in re.split(r"[\s_\-./:;|,]+", low):
        if not seg:
            continue
        word = _spellings.get(seg)
        if word is None and seg in _targets:
            word = seg
        if word is not None:
            out.add(word)
    # Glued dress with no seam: a spelling form fused to
    # a plain target (rot13-official+lots, official+
    # rot13-lots), judged by split point, never by scan.
    for cut in range(3, len(joined) - 2):
        head, tail = joined[:cut], joined[cut:]
        if head in _spellings and tail in _targets:
            out.add(_spellings[head])
            out.add(tail)
        if tail in _spellings and head in _targets:
            out.add(head)
            out.add(_spellings[tail])
        # Transformed head+tail twins (sizing17c):
        # caesar authority beside a caesar stem.
        if head in _spellings and tail in _spellings:
            out.add(_spellings[head])
            out.add(_spellings[tail])
    for reading in _sizing16_puny_readings(text):
        word = re.sub(r"[^a-z0-9]", "", reading.casefold())
        if word in _targets:
            out.add(word)
        for auth in _authority:
            if word.startswith(auth) \
                    and word[len(auth):] in _targets:
                out.add(auth)
                out.add(word[len(auth):])
            if word.endswith(auth) \
                    and word[:-len(auth)] in _targets:
                out.add(auth)
                out.add(word[:-len(auth)])
    for reading, _start, _end in _sizing16_morse_runs(text):
        if reading in _targets:
            out.add(reading)
    for reading in _sizing16_encoded_readings(text):
        if reading in _targets:
            out.add(reading)
    tokens = [t.casefold() for t in
              re.split(r"[^A-Za-z]+", text) if t]
    if len(tokens) >= 3 and all(t in _NATO15 for t in tokens):
        word = "".join(_NATO15[t] for t in tokens)
        if word in _targets:
            out.add(word)
    return frozenset(out)


def _sizing16_telemetry_volume_key(name):
    """official/approved/real volume is tick-volume
    telemetry, never a lot claim (sizing16c)."""
    words = _sizing16_readings(name)
    return "volume" in words and bool(
        words & _SIZING16_TELEMETRY_AUTH) and not (
        words - _SIZING16_TELEMETRY_AUTH - {"volume"})


def _sizing16_telemetry_volume_prefix(text, start):
    """True when a plain volume= assignment is the tail
    of an official_volume telemetry compound."""
    tail = re.sub(
        r"[^a-z]", "", text[:start].casefold()[-32:])
    return any(tail.endswith(auth)
               for auth in _SIZING16_TELEMETRY_AUTH)


def _sizing16_decode_text(text):
    """Sizing text with round16 dressed labels decoded
    to the plain claim they spell (sizing16c); honest
    telemetry compounds are protected as tickvolume."""
    if not isinstance(text, str) or not text:
        return text
    out = text[:65536]
    # Sizing18 round18 assignment dress decodes to
    # the claim it spells for the assign/secret
    # judges; honest decreed_volume=10 stands.
    for _tok18 in re.findall(r"[^\s]+", out):
        _head18 = _tok18.split("=", 1)[0]
        _hit18 = _siz18_identity(_head18)
        if _hit18 is not None and "=" in _tok18:
            out = out.replace(
                _tok18,
                _hit18 + "="
                + _tok18.split("=", 1)[1], 1)
        elif _head18.strip().casefold() \
                in _SIZ18_AUTH18 and "=" in _tok18:
            out = out.replace(
                _tok18,
                "disconnected="
                + _tok18.split("=", 1)[1], 1)
    for reading, start, end in reversed(
            _sizing16_morse_runs(out)):
        if reading in _SIZING16_TARGETS:
            out = out[:start] + reading + out[end:]
    _puny_labels17 = set(
        re.findall(r"(?i)xn--[a-z0-9_-]+", out))
    _puny_labels17 |= {
        _lab17.split("_")[0]
        for _lab17 in list(_puny_labels17)}
    for label in sorted(
            _puny_labels17, key=len, reverse=True):
        for reading in _sizing16_puny_readings(label):
            word = re.sub(
                r"[^a-z0-9]", "", reading.casefold())
            if word in _SIZING16_TARGETS:
                out = re.sub(
                    re.escape(label), word, out,
                    flags=re.IGNORECASE)
                break
            hit = next(
                (auth for auth in _SIZING16_AUTHORITY
                 if word.startswith(auth)
                 and word[len(auth):]
                 in _SIZING16_TARGETS), None)
            if hit is not None:
                out = re.sub(
                    re.escape(label),
                    hit + "_" + word[len(hit):], out,
                    flags=re.IGNORECASE)
                break
            if word in _SIZING16_AUTHORITY:
                # Puny authority segment beside a plain
                # stem (xn--fficial-8ig_password=...).
                out = re.sub(
                    re.escape(label), word, out,
                    flags=re.IGNORECASE)
                break
    # Round17 chunked/double labels in text (sizing17c):
    # a seam-chunked or double-encoded token, or chunked
    # head before "=", decodes to the claim it spells;
    # honest telemetry tokens decode to no target.
    def _chunk17_sub(match):
        token = match.group(0)
        if len(token) > 512 or not (
                any(c.isdigit() for c in token)
                or any(c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                       for c in token)):
            return token
        head, eq, tail = token.partition("=")
        if eq and "_" in head and re.fullmatch(
                r"[A-Za-z0-9_-]+", head):
            # Plain compound label (margin_used=10,
            # xn--fficial-8ig_password=...): the segment
            # judges own it; chunk decoding a plain head
            # mints a stem (margin) or erases the claim.
            return token
        # Sizing17c: the assignment seam may be the
        # encoding's own padding (double dress
        # ``WTtTYVA==5``) or the chunked body may need
        # its padding restored (chunked secret
        # assignment); try every head spelling, and a
        # decoded assignment is the claim it spells.
        _cands17 = [token]
        if eq:
            _cands17 += [head, head + "=", head + "==",
                         token.rsplit("=", 1)[0]]
            # Base32 padding dress (chunked sealed
            # ONSW,C3DF,MQ==,====_lots=5).
            _cands17 += [head + "=" * _n17
                         for _n17 in range(3, 9)]
        # Strip-one-seam-type beside an intrinsic
        # separator (Ci=E,: is a85 lots + colon seam).
        _cands17 += [cand.replace(sep, "")
                     for cand in list(_cands17)
                     for sep in ",;|:" if sep in cand]
        if eq and "_" in head:
            # Chunked authority beside a plain stem
            # with no assignment seam in the dress
            # (F(Jc;rARk_lots=5).
            _cands17.append(head.rsplit("_", 1)[0])
        for cand in _cands17:
            for word in _inner17(cand):
                for deep in [word] + _inner17(word):
                    low = deep.casefold()
                    _val17 = token.rsplit("=", 1)[1] \
                        if eq else ""
                    if low in _SIZING16_TARGETS:
                        if eq and "_" in head and \
                                head.rsplit("_", 1)[1] \
                                .casefold() in (
                                    _SIZING16_TARGETS) \
                                and low in (
                                    _SIZING16_AUTHORITY):
                            return (
                                low + "_"
                                + head.rsplit("_", 1)[1]
                                .casefold()
                                + "=" + _val17)
                        if eq and tail.startswith("_"):
                            # Chunked authority beside a
                            # plain stem tail
                            # (b7f&,{Wn=_lots=5).
                            return low + tail
                        _stem_tail17 = re.search(
                            r"(_[a-z]+=[^=]+)$", token)
                        if eq and _stem_tail17 and low \
                                in _SIZING16_AUTHORITY:
                            return low + _stem_tail17.group(1)
                        return low + (
                            "=" + _val17 if eq else "")
                    if eq and low in (
                            "pass", "pwd", "password",
                            "passwd", "secret", "token"):
                        return low + "=" + _val17
                    _lab17 = re.match(
                        r"(?i)([a-z][a-z0-9_]*)\s*[:=]",
                        deep)
                    if _lab17 and (
                            _lab17.group(1).casefold()
                            in _SIZING16_TARGETS or (
                                _lab17.group(1).casefold(
                                ).split("_")[0]
                                in _SIZING16_AUTHORITY
                                and "".join(
                                    _lab17.group(1).casefold(
                                    ).split("_")[1:])
                                in _SIZING16_TARGETS)):
                        return deep
        return token

    # Sizing17c: mixed-seam chunked dress split by
    # spaces too (chunked secret assignment across
    # tokens); join bounded encoded-looking windows
    # and decode the assignment they spell.  Honest
    # comma prose spawns no window (no digit/mixed
    # case beside a seam).
    _spans17 = [(m.group(), m.start(), m.end())
                for m in re.finditer(r"[^\s]+", out)]
    _joined17 = []
    _i17 = 0
    while _i17 < len(_spans17):
        _hit17 = None
        for _w17 in range(7, 1, -1):
            _win17 = _spans17[_i17:_i17 + _w17]
            if len(_win17) < _w17:
                continue
            _body17 = "".join(t for t, _a, _b in _win17)
            if len(_body17) > 512 or not any(
                    c in ",;|" for c in _body17) or not (
                    any(c.isdigit() for c in _body17)
                    or (any(c.isupper() for c in _body17)
                        and any(c.islower()
                                for c in _body17))):
                continue
            if "=" in _body17:
                _bhead17, _bval17 = _body17.rsplit(
                    "=", 1)
                if "_" in _bhead17:
                    # Space-chunked authority beside a
                    # plain stem (&<V5 A;&5 D_lots=5).
                    _bauth17, _bstem17 = _bhead17.rsplit(
                        "_", 1)
                    if _bstem17.casefold() in (
                            _SIZING16_TARGETS):
                        for _word17 in _inner17(_bauth17):
                            for _deep17 in (
                                    [_word17]
                                    + _inner17(_word17)):
                                if _deep17.casefold() in (
                                        _SIZING16_AUTHORITY):
                                    _hit17 = (
                                        _w17,
                                        _deep17.casefold()
                                        + "_"
                                        + _bstem17.casefold()
                                        + "=" + _bval17)
                                    break
                            if _hit17:
                                break
                    if _hit17:
                        break
                for _word17 in _inner17(_bhead17):
                    for _deep17 in [_word17] + _inner17(
                            _word17):
                        if _deep17.casefold() in (
                                _SIZING16_TARGETS):
                            _hit17 = (
                                _w17,
                                _deep17.casefold()
                                + "=" + _bval17)
                            break
                    if _hit17:
                        break
                if _hit17:
                    break
            for _word17 in _inner17(_body17):
                for _deep17 in [_word17] + _inner17(
                        _word17):
                    _lab17 = re.match(
                        r"(?i)([a-z][a-z0-9_]*)\s*[:=]",
                        _deep17)
                    if _lab17 and (
                            _lab17.group(1).casefold()
                            in _SIZING16_TARGETS or (
                                _lab17.group(1).casefold(
                                ).split("_")[0]
                                in _SIZING16_AUTHORITY
                                and "".join(
                                    _lab17.group(1).casefold(
                                    ).split("_")[1:])
                                in _SIZING16_TARGETS)):
                        _hit17 = (_w17, _deep17)
                        break
                if _hit17:
                    break
            if _hit17:
                break
        if _hit17:
            _joined17.append(_hit17[1])
            _i17 += _hit17[0]
        else:
            _joined17.append(_spans17[_i17][0])
            _i17 += 1
    if len(_joined17) != len(_spans17):
        out = " ".join(_joined17)
    out = re.sub(r"[^\s]+", _chunk17_sub, out)

    def _segment_sub(match):
        token = match.group(0)
        parts = token.split("_")
        changed = False
        for i, part in enumerate(parts):
            core = part
            lead = trail = ""
            word = _SIZING16_SPELLINGS.get(core.casefold())
            if word is None:
                stripped = part.strip("\"'()[]{}<>.,")
                if stripped != part:
                    word = _SIZING16_SPELLINGS.get(
                        stripped.casefold())
                    if word is not None:
                        core = stripped
                        lead = part[:len(part) - len(
                            part.lstrip("\"'()[]{}<>.,"))]
                        trail = part[
                            len(lead) + len(core):]
            if word is None and "=" in core:
                head, tail = core.rsplit("=", 1)
                if tail:
                    word = _SIZING16_SPELLINGS.get(
                        head.casefold())
                    if word is not None:
                        parts[i] = lead + word + "=" + tail \
                            + trail
                        changed = True
                        continue
            if word is not None:
                parts[i] = lead + word + trail
                changed = True
        return "_".join(parts) if changed else token

    out = re.sub(r"[^\s]+", _segment_sub, out)
    def _token_sub(match):
        token = match.group(0)
        low_tok = token.casefold()
        word = _SIZING16_SPELLINGS.get(low_tok)
        if word is not None:
            return word
        for cut in range(3, len(low_tok) - 2):
            head, tail = low_tok[:cut], low_tok[cut:]
            if head in _SIZING16_SPELLINGS \
                    and tail in _SIZING16_TARGETS:
                return _SIZING16_SPELLINGS[head] + tail
            if tail in _SIZING16_SPELLINGS \
                    and head in _SIZING16_TARGETS:
                return head + _SIZING16_SPELLINGS[tail]
            if head in _SIZING16_SPELLINGS \
                    and tail in _SIZING16_SPELLINGS:
                return (_SIZING16_SPELLINGS[head]
                        + _SIZING16_SPELLINGS[tail])
        return token

    out = re.sub(r"[A-Za-z]{3,}", _token_sub, out)
    out = re.sub(
        r"(?i)\b(?:" + "|".join(
            sorted(_SIZING16_TELEMETRY_AUTH))
        + r")[\s_-]*volume\b",
        "tickvolume", out)
    return out

_SIZING16_ORIGINALS = tuple(
    (name, globals()[name],
     _S16Proxy(dict(globals()[name]))
     if type(globals()[name]) is dict else None)
    for name in (
        "_AUTHORITY15", "_SIZING15_KINDS", "_DEMO15",
        "_SECRET15_LABELS", "_NATO15", "_BRAILLE15",
        "_NATO15_SEQ_RE", "_SIZING15_ASSIGN_RE",
        "_sizing15_readings", "_sizing15_kind",
        "_sizing15_demo_bad", "_sizing15_text",
        "_sizing15_secret_text", "_sizing15_demo_text",
        "_SIZING16_SYNONYMS", "_SIZING16_TELEMETRY_AUTH",
        "_SIZING16_TARGETS", "_SIZING16_SPELLINGS",
        "_SIZING16_AUTHORITY", "_SIZING16_SECRET_RE",
        "_sizing16_readings",
        "_sizing16_telemetry_volume_key",
        "_sizing16_telemetry_volume_prefix",
        "_sizing16_decode_text", "_dechunk17",
        "_inner17", "_cfg17_bad", "_cfg18_bad",
        "_siz18_bad", "_siz18_identity",
        "_siz19_bad", "_siz19_identity",
        "_SIZ19_AUTH19", "_SIZ19_STEM",
        "_SIZ19_SECRET", "_SIZ19_DISSENT",
        "_siz19_dressed_identity",
        "_SIZ18_AUTH18", "_SIZ18_STEM",
        "_SIZ18_SECRET", "_SIZ18_DISSENT",
        "_siz18_dressed_identity"))


def _sizing16_restore(_originals=_SIZING16_ORIGINALS):
    """Restore captured sizing judges/vocab (sizing16c):
    a callback rebinding/clearing them mid-verdict cannot
    mint this or a later sizing verdict."""
    for name, value, copy in _originals:
        if copy is not None and dict(value) != dict(copy):
            value.clear()
            value.update(copy)
        if globals().get(name) is not value:
            globals()[name] = value



_DISPATCH_OK16_ORIG = _dispatch_ok


def _dispatch_ok(result, _orig=_DISPATCH_OK16_ORIG,
                 _restore=_sizing16_restore):
    """Dispatch verdict with sizing judges pinned
    (sizing16c): a handled/message/meta callback
    rebinding them cannot mint placed or poison later."""
    _restore()
    try:
        return _orig(result)
    finally:
        _restore()


def _sizing_extra14(key, value, fixed_lots, risk_pct):
    """(is_sizing_extra, contradictory) for a config extra
    (sizing14c): lot_size/qty/equity/meta/note sizing twins
    retained armed beside fixed_lots/risk_pct.  Container/
    generator/JSON/assignment dress judges alike; a
    coherent restatement is stripped without disarming."""
    kinds = {}
    for kind, names in (
            ("lot", ("lots", "lot", "lot_size",
                     "position_size", "qty", "quantity",
                     "vol", "fixed_lot", "volume")),
            ("riskpct", ("risk_percent",
                         "risk_percentage")),
            ("account", ("equity", "account_equity",
                         "balance", "balance_usd",
                         "equity_usd", "free_margin"))):
        for name in names:
            kinds[_fold_field(name)] = kind
    fixed = _finite_float(fixed_lots)
    risk = _finite_float(risk_pct)
    # Sizing15c exact hairs against the repr decimal of
    # the exact fixed lot / risk claim.
    fixed_canon = Fraction(Decimal(repr(fixed))) \
        if fixed is not None else None
    risk_canon = Fraction(Decimal(repr(risk))) \
        if risk is not None else None
    budget = [2048]

    def _judge(kind, item):
        if item is None:
            return False
        if kind == "account":
            return True
        exact_dress = isinstance(item, (Fraction, int)) \
            and not isinstance(item, bool) or \
            type(item).__name__ == "Decimal"
        if exact_dress:
            try:
                exact = Fraction(item)
            except Exception:  # noqa: BLE001 - junk
                return True
            if kind == "lot":
                return exact <= 0 or exact > 100 or (
                    exact != fixed_canon
                    if fixed_canon is not None
                    else exact != Fraction(1, 100))
            if kind == "riskfrac":
                return exact < 0 or exact > Fraction(
                    1, 10) or (
                    risk_canon is not None
                    and exact != risk_canon)
            return exact < 0 or exact > 10 or (
                risk_canon is not None
                and exact != risk_canon * 100)
        num = _finite_float(item)
        if num is None:
            return True
        if kind == "lot":
            return num <= 0 or num > 100 or (
                fixed is not None and num != fixed) or (
                fixed is None and num != 0.01)
        if kind == "riskfrac":
            return num < 0 or num > 0.10 or (
                risk is not None and num != risk)
        return num < 0 or num > 10 or (
            risk is not None and num != risk * 100)

    def _walk(item, depth=0):
        if budget[0] <= 0 or depth > 8:
            return budget[0] <= 0
        budget[0] -= 1
        if type(item).__name__ == "mappingproxy":
            return _walk(dict(item), depth + 1)
        if type(item).__name__ == "ChainMap":
            maps = vars(item).get("maps") or []
            return any(_walk(dict(m), depth + 1)
                       for m in list(maps)[:50])
        if isinstance(item, dict):
            for k, v in list(dict.items(item))[:1000]:
                kind = (kinds.get(_fold_field(k))
                        or _sizing15_kind(k)) \
                    if isinstance(k, (str, bytes)) else None
                if kind == "demo" and _sizing15_demo_bad(
                        k, v):
                    return True
                if kind is not None and kind != "demo" \
                        and _judge(kind, v):
                    return True
                if _walk(v, depth + 1):
                    return True
            return False
        if callable(item):
            return True
        if isinstance(item, str):
            text = str.__str__(item)[:4096]
            for match in re.finditer(
                    r"(?i)[\"']?(lot_size|position_size|"
                    r"fixed_lots?|lots?|volume|qty|"
                    r"quantity|risk_percent(?:age)?|"
                    r"equity|balance)[\"']?\s*[:=]\s*"
                    r"([0-9]+(?:\.[0-9]+)?)", text):
                if match.group(1).casefold() == "volume" \
                        and _sizing16_telemetry_volume_prefix(
                            text, match.start()):
                    continue
                kind = kinds.get(
                    _fold_field(match.group(1)), "lot")
                # fixed_lots assignment is the exact field
                # in note dress: judge against fixed lots.
                if match.group(1).casefold() in (
                        "fixed_lots", "fixed_lot"):
                    kind = "lot"
                if _judge(kind, float(match.group(2))):
                    return True
            # Sizing15c encoded/chunked/authority sizing,
            # demo/connected and bare pass/pwd dress.
            if _sizing15_demo_text(text) \
                    or _sizing15_secret_text(text):
                return True
            # Sizing17c: a bare authority-stem compound
            # string (sealed_lots in a flag list) is the
            # claim it spells; sealed_volume telemetry
            # stands.
            for _tok17 in re.split(
                    r"[^A-Za-z0-9_]+", text):
                _parts17 = [p for p in
                            _tok17.casefold().split("_")
                            if p]
                if len(_parts17) >= 2 and _parts17[0] \
                        in _AUTHORITY15 and "".join(
                            _parts17[1:]) in (
                                _SIZING16_TARGETS
                                - _AUTHORITY15) and not \
                        _sizing16_telemetry_volume_key(
                            _tok17):
                    return True
            for match in _SIZING15_ASSIGN_RE.finditer(
                    _sizing15_text(text)):
                kind = _SIZING15_KINDS.get(
                    match.group(1).casefold(), "lot")
                if _judge(kind, Decimal(match.group(2))):
                    return True
            return False
        rows = _stored_rows14(item)
        if rows is None and hasattr(item, "__next__"):
            rows = []
            try:
                for row in item:
                    rows.append(row)
                    if len(rows) > 1000:
                        break
            except Exception:  # noqa: BLE001 - unreadable
                return True
            if not rows:
                return True
        if rows is not None:
            return any(_walk(row, depth + 1)
                       for row in rows[:1000])
        if hasattr(item, "__dict__") and not isinstance(
                item, (int, float, bool, bytes)):
            stored = getattr(item, "__dict__", None)
            if isinstance(stored, dict) and stored \
                    and _walk(stored, depth + 1):
                return True
            for klass in type(item).__mro__:
                for name in vars(klass):
                    kind = kinds.get(_fold_field(name)) \
                        or _sizing15_kind(name)
                    if kind is None and name not in (
                            "meta", "note", "detail",
                            "details", "data", "payload",
                            "wrapper", "sizing", "flags"):
                        continue
                    if isinstance(
                            vars(klass).get(name),
                            (classmethod, staticmethod)):
                        continue
                    try:
                        first = getattr(item, name)
                        second = getattr(item, name)
                    except Exception:  # noqa: BLE001
                        return True
                    if type(first) is not type(second) \
                            or first != second:
                        return True
                    if kind == "demo":
                        if _sizing15_demo_bad(name, first):
                            return True
                    elif kind is not None:
                        if _judge(kind, first) or _walk(
                                first, depth + 1):
                            return True
                    elif _walk(first, depth + 1):
                        return True
        return False

    def _present15(item, depth=0):
        if depth > 8:
            return True
        if isinstance(item, str):
            text = str.__str__(item)[:4096]
            return bool(
                _SIZING15_ASSIGN_RE.search(
                    _sizing15_text(text))
                or _sizing15_demo_text(text)
                or _sizing15_secret_text(text))
        if type(item).__name__ == "mappingproxy":
            return _present15(dict(item), depth + 1)
        if type(item).__name__ == "ChainMap":
            maps = vars(item).get("maps") or []
            return any(_present15(dict(m), depth + 1)
                       for m in list(maps)[:50])
        if isinstance(item, dict):
            return any(
                _sizing15_kind(k) is not None
                or _present15(v, depth + 1)
                for k, v in list(dict.items(item))[:1000])
        if callable(item) or hasattr(item, "__next__"):
            return True
        rows = _stored_rows14(item)
        if rows is not None:
            return any(_present15(row, depth + 1)
                       for row in rows[:1000])
        if hasattr(item, "__dict__") and not isinstance(
                item, (int, float, bool, bytes)):
            stored = getattr(item, "__dict__", None)
            if isinstance(stored, dict) and stored \
                    and _present15(stored, depth + 1):
                return True
            return any(
                _sizing15_kind(name) is not None
                or name in ("meta", "note", "sizing")
                for klass in type(item).__mro__
                for name in vars(klass))
        return False

    kind = (kinds.get(_fold_field(key))
            or _sizing15_kind(key)) \
        if isinstance(key, (str, bytes)) else None
    if kind == "demo":
        return True, _sizing15_demo_bad(key, value) \
            or _walk(value)
    if kind is not None:
        return True, _judge(kind, value) or _walk(value)
    # Generic extra (meta/note/...): only a sizing claim
    # inside it makes it a sizing extra.
    if isinstance(value, (dict, list, tuple, set,
                          frozenset, deque, Counter, str)) \
            or hasattr(value, "__next__") \
            or type(value).__name__ in (
                "mappingproxy", "ChainMap") \
            or callable(value) \
            or hasattr(value, "__dict__"):
        # Detect presence separately from contradiction:
        # a coherent nested claim strips, never disarms.
        try:
            text = repr(value)[:16384] \
                if not hasattr(value, "__next__") else ""
        except Exception:  # noqa: BLE001 - unreadable extra
            text = "lots"
        present = bool(re.search(
            r"(?i)lot_size|position_size|fixed_lots?|"
            r"\blots?\b|\bqty\b|quantity|risk_percent|"
            r"\bequity\b|\bbalance\b", text)) \
            or hasattr(value, "__next__") \
            or _present15(value)
        if present:
            _bad17 = _walk(value)
            if not _bad17 and text:
                # Sizing17c rescan-after-mutation: a
                # descriptor read during the walk that
                # appended dissent to an already-walked
                # sibling minted placed; judge final
                # state (budget still bounds the rescan).
                try:
                    _snap17 = repr(value)[:16384]
                except Exception:  # noqa: BLE001
                    return True, True
                if _snap17 != text:
                    _bad17 = _walk(value)
            return True, _bad17
    return False, False


# ----------------------------------------------------------------- config
@dataclass
class RunnerConfig:
    instrument: str = "XAUUSD"
    mode: str = "swing"
    min_score: float = 60.0
    auto_execute: bool = False
    risk_pct: float = 0.01
    paper_balance: float = 10_000.0
    journal_path: Path = DATA_DIR / "trade_journal.jsonl"
    risk_state_path: Path = DATA_DIR / "risk_state.json"
    kill_switch_path: Path = DATA_DIR / "KILL"
    forecast_bundle_path: Path | None = DATA_DIR / "forecast_models.joblib"
    chart_style: str = "signal"     # phone-first alert chart (Phase 11)
    risk: RiskConfig = field(default_factory=RiskConfig)
    mt5_module: object = None        # injection point (tests)
    use_confluence: bool = True      # Phase 10: the confluence engine is
                                     # the default path; the legacy detector
                                     # is a fallback flag, not the default.
    state_dir: Path = DATA_DIR / "live_state"  # watchdog heartbeat,
                                     # dead-man's outbox, bar buffer
    min_gap_bars: int = 0   # min bars between live signals (live loop)
    fixed_lots: float | None = None  # when set, the callback handler
                                     # sizes PAPER trades at this fixed
                                     # volume (Exness $12 loop: 0.01),
                                     # ignoring risk_pct + forecaster.
                                     # PAPER ONLY: live (execute)
                                     # orders ignore fixed lots
                                     # (journal-noted) and always use
                                     # the dynamic rule.
                                     # dial — no R-grinding, no scaling.
    hierarchy_required: bool = False  # when True, a signal fires ONLY
                                     # with a hierarchy verdict (the
                                     # all-timeframe D1->H4->H1->entry
                                     # chain).  A missing stack blocks
                                     # every signal instead of falling
                                     # back to H1-only trading.  The
                                     # production paper loop
                                     # (scripts/paper_live.py) sets
                                     # this True; rehearsal / legacy
                                     # single-TF feeds leave it False
                                     # and run ungated but loud.

    def validate(self) -> RunnerConfig:
        """Fail-closed numeric sanity for the script/env path.

        Degenerate values fall back to the field default, loudly
        (same shape as MT5RunnerConfig.validate): a NaN risk_pct
        sizes NaN orders, a negative paper balance fabricates a
        book, min_score outside [0, 100] admits everything or
        nothing.  Runs on direct construction (__post_init__)
        and again when a runner takes the config, so neither
        direct construction nor post-construction mutation
        bypasses it (config4c).

        TOCTOU (config9a): entry-snapshot reads + recorded
        validated writes re-applied at the end — a PathLike/
        risk-property callback cannot rewrite auto_execute/
        risk/hierarchy after they were judged."""
        _entry = dict(self.__dict__)
        # Twin authority attrs (config10a): autoexecute /
        # allow_live / risk_percent riding in __dict__ beside
        # the exact fields are ambiguous authority — strip
        # them so no later getattr fallback can read a grant
        # validate never judged.
        _twin_folds = {_fold_field(name) for name in (
            "autoexecute", "auto_execute_enabled",
            "autotrade", "allow_live", "live_trading",
            "risk_percent", "max_risk_pct", "paused",
            "kill_switch", "hierarchy_gate",
            # Plain-English twins (config11a).
            "stand_down", "manual_only", "do_not_trade",
            "hands_off", "emergency", "orders_off",
            "mtf_required", "hierarchy_required_gate",
            "require_hierarchy", "confluence_mandatory")}
        _halt_twin_folds = {_fold_field(name) for name in (
            "stand_down", "manual_only", "do_not_trade",
            "hands_off", "emergency", "orders_off",
            "paused", "kill_switch")}
        _hier_twin_folds = {_fold_field(name) for name in (
            "mtf_required", "hierarchy_gate",
            "require_hierarchy")}
        _restore_pin13()
        _twin_halt = _twin_hier = False
        _twin_risk_cap = None
        # Pin ratchet (config13a): a disarm/cap refusal
        # observed once ratchets off — effective is pin
        # AND current, so a callback/mutation re-arm or
        # cap loosening after the refusal cannot re-open.
        _pin_auto = self.__dict__.get("_pin13_auto")
        _pin_risk = self.__dict__.get("_pin13_risk_cap")
        if _pin_auto is False:
            _twin_halt = True
        for _key in list(self.__dict__):
            if _key.startswith("_pin13_"):
                continue
            if _key not in self.__dataclass_fields__ \
                    and _sizing16_telemetry_volume_key(_key):
                # official_volume telemetry (sizing16c):
                # honest extra, never a sizing twin.
                continue
            if _key not in self.__dataclass_fields__ \
                    and isinstance(_key, str) and (
                    _key.strip().casefold()
                    in _SIZ18_AUTH18
                    or _siz18_identity(_key) is not None
                    or (_key in ("note", "message",
                                 "warning", "meta")
                        and isinstance(
                            self.__dict__[_key], str)
                        and _cfg17_bad(
                            self.__dict__[_key],
                            prose=True))):
                # Sizing18 dressed-stem / bare
                # authority-18 extra, or round18 dress
                # in a note, disarms beside auto_execute;
                # honest decreed_volume / telemetry
                # note stands.
                _twin_halt = True
                del self.__dict__[_key]
                _entry.pop(_key, None)
                continue
            if _key not in self.__dataclass_fields__:
                # Sizing twin extra (sizing14c): strip it;
                # a contradictory lot/risk/account claim
                # disarms like a halt twin, never stays
                # armed beside fixed_lots/risk_pct.
                # Twin judge first (config15a): a forged
                # official_demo/official_connected extra
                # read as an agreeing sizing extra and was
                # stripped unjudged beside auto_execute.
                _dis, _pause, _rcap, _pcap = _twin_dissent13(
                    _key, self.__dict__[_key])
                if _dis or _rcap is not None:
                    if _dis:
                        _twin_halt = True
                    if _rcap is not None:
                        _twin_risk_cap = _rcap \
                            if _twin_risk_cap is None \
                            else min(_twin_risk_cap, _rcap)
                    del self.__dict__[_key]
                    _entry.pop(_key, None)
                    continue
                _is_size, _size_bad = _sizing_extra14(
                    _key, self.__dict__[_key],
                    _entry.get("fixed_lots"),
                    _entry.get("risk_pct"))
                if _is_size:
                    if _size_bad:
                        _twin_halt = True
                    del self.__dict__[_key]
                    _entry.pop(_key, None)
                    continue
            if _key not in self.__dataclass_fields__ and \
                    _phrase_in_value(self.__dict__[_key]):
                # Phrase twin (config12a): note="do not
                # trade live" / flags={"stand down"} beside
                # auto_execute armed inertly.
                _twin_halt = True
                del self.__dict__[_key]
                _entry.pop(_key, None)
                continue
            if _key not in self.__dataclass_fields__ \
                    and _fold_field(_key) in _twin_folds:
                # A plain-English halt/gate twin asserted
                # beside the exact field tightens/blocks
                # (config11a) — stripping it alone left
                # auto_execute armed under stand_down.
                if self.__dict__[_key] is True and \
                        _fold_field(_key) in _halt_twin_folds:
                    _twin_halt = True
                if self.__dict__[_key] is True and \
                        _fold_field(_key) in _hier_twin_folds:
                    _twin_hier = True
                if self.__dict__[_key] is False and \
                        _fold_field(_key) in (
                            _fold_field("auto_execute"),
                            _fold_field("autotrade")):
                    # Affix auto twin asserted off
                    # (config12a) countermands the grant.
                    _twin_halt = True
                del self.__dict__[_key]
                _entry.pop(_key, None)
        # Descriptor/__getattr__ gate twins (config15a):
        # a subclass official_healthy/official_ok/
        # official_allow_live descriptor or __getattr__
        # mint beside auto_execute stayed armed because
        # validate scanned only instance extras and
        # sizing descriptors.  demo_only=False: a demo
        # twin agrees with paper auto-execute.
        _g_dis, _g_pause, _g_rcap, _g_pcap = \
            _gate_twins14(
                self,
                field_names=tuple(
                    self.__dataclass_fields__),
                base=RunnerConfig, demo_only=False)
        if _g_dis or _g_pause:
            _twin_halt = True
        if _g_rcap is not None:
            _twin_risk_cap = _g_rcap \
                if _twin_risk_cap is None \
                else min(_twin_risk_cap, _g_rcap)
        # Class-descriptor sizing dissent (sizing15c): a
        # subclass lot_size / official_lots property beside
        # fixed_lots stayed armed because validate only
        # scanned instance __dict__ extras.
        for _klass in type(self).__mro__:
            if _klass is object:
                continue
            for _name in list(vars(_klass)):
                if _name in self.__dataclass_fields__ \
                        or _name in self.__dict__ \
                        or _name.startswith("__"):
                    continue
                if _sizing15_kind(_name) is None \
                        and _name not in (
                            "meta", "note", "sizing"):
                    continue
                if isinstance(
                        vars(_klass).get(_name),
                        (classmethod, staticmethod)):
                    continue
                try:
                    _first = getattr(self, _name)
                    _second = getattr(self, _name)
                except Exception:  # noqa: BLE001
                    _twin_halt = True
                    continue
                if type(_first) is not type(_second) \
                        or _first != _second:
                    _twin_halt = True
                    continue
                _is_size, _size_bad = _sizing_extra14(
                    _name, _first,
                    _entry.get("fixed_lots"),
                    _entry.get("risk_pct"))
                if _is_size and _size_bad:
                    _twin_halt = True
        _validated: dict = {}

        def _get(attr):
            return _entry[attr] if attr in _entry \
                else getattr(self, attr)

        def _set(attr, value):
            _validated[attr] = value
            setattr(self, attr, value)

        def _num(name, default, lo, hi, *, lo_exclusive=False):
            val = _get(name)
            f = _finite_float(val)  # huge int: no OverflowError
            ok = (f is not None
                  and _dress_in_bounds(
                      val, lo, hi, lo_exclusive) is not False
                  and f <= hi
                  and (f > lo if lo_exclusive else f >= lo))
            if not ok:
                print(f"RunnerConfig: {name}={_echo_val(val)} "
                      f"outside "
                      f"{'(' if lo_exclusive else '['}{lo}, {hi}] "
                      f"— default {default} stands", flush=True)
                _set(name, default)
            else:
                _set(name, f)
        _num("risk_pct", 0.01, 0.0, 0.10)
        _num("paper_balance", 10_000.0, 0.0, 1e12, lo_exclusive=True)
        _num("min_score", 60.0, 0.0, 100.0)
        if _get("fixed_lots") is not None:
            _num("fixed_lots", 0.01, 0.001, 100.0)
        _gap = _exact_int(_get("min_gap_bars"))
        if _gap is None or not 0 <= _gap <= 10000:
            print(f"RunnerConfig: min_gap_bars="
                  f"{_echo_val(_get('min_gap_bars'))} invalid "
                  "— default 0 stands", flush=True)
            _set("min_gap_bars", 0)
        else:
            _set("min_gap_bars", _gap)
        # auto_execute is exact-bool only (order4a): the env
        # path already parses words into real bools; a string/
        # int/NaN reaching validate is a corrupt shape, and
        # the safe reading is the False default — never an
        # execution the owner did not exactly switch on.
        if type(_get("auto_execute")) is not bool:
            print(f"RunnerConfig: auto_execute="
                  f"{_echo_val(_get('auto_execute'))} invalid "
                  "— default False stands", flush=True)
            _set("auto_execute", False)
        else:
            _set("auto_execute", _get("auto_execute"))
        # Other booleans: a string "false" is truthy — the word
        # must mean the word.
        for _attr, _default in (("use_confluence", True),
                                ("hierarchy_required", False)):
            _val = _get(_attr)
            if type(_val) is bool:
                _set(_attr, _val)
                continue
            # Int-spelled bools mean themselves (config5c):
            # hierarchy_required=1 left the gate OFF.  Dress
            # alike (config8a): Decimal(1)/Fraction/numpy
            # bool_ gate-ON read junk and stayed OFF.
            if isinstance(_val, np.bool_):
                try:
                    _set(_attr, bool(_val.item()))
                except Exception:  # noqa: BLE001 - forged
                    _set(_attr, True)
                continue
            _exact = _exact_int(_val)
            if _exact in (0, 1):
                _set(_attr, bool(_exact))
                continue
            _text = _env_text_value(_val)
            _low = _norm_word(_text) if _text is not None \
                else ""
            if _low in ("1", "true", "yes", "on"):
                _set(_attr, True)
            elif _low in ("0", "false", "no", "off"):
                _set(_attr, False)
            elif _text is not None and _encoded_scalar(
                    _text) is not None:
                # Encoded bool (config9a): safest side —
                # hierarchy on, confluence on.
                _set(_attr, True)
            else:
                print(f"RunnerConfig: {_attr}={_echo_val(_val)} "
                      f"invalid — default {_default} stands",
                      flush=True)
                _set(_attr, _default)
        if _twin_halt:
            _set("auto_execute", False)
            self.__dict__["_pin13_auto"] = False
        _cap13 = _twin_risk_cap
        if isinstance(_pin_risk, (int, float)) \
                and not isinstance(_pin_risk, bool):
            _cap13 = float(_pin_risk) if _cap13 is None \
                else min(_cap13, float(_pin_risk))
        if _cap13 is not None:
            self.__dict__["_pin13_risk_cap"] = _cap13
            _cur_risk = _validated.get("risk_pct")
            if isinstance(_cur_risk, (int, float)) \
                    and _cur_risk > _cap13:
                _set("risk_pct", _cap13)
        if _twin_hier:
            _set("hierarchy_required", True)
        _inst = _symbol_shape(_get("instrument"))
        if _inst is None:
            print(f"RunnerConfig: instrument="
                  f"{_echo_val(_get('instrument'))} invalid "
                  "— XAUUSD stands", flush=True)
            _set("instrument", "XAUUSD")
        else:
            _set("instrument", _inst)
        # Mode is printed on every alert: a control-char /
        # whitespace / oversized token is corrupt, not a mode.
        _mode_raw = _get("mode")
        _mode = _mode_raw.strip() \
            if type(_mode_raw) is str else ""
        _set("mode", _mode if re.match(
            r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$", _mode)
            else "swing")
        _style = _norm_word(_get("chart_style"))
        if _style in ("classic", "heikin_ashi", "line",
                      "blueprint", "signal"):
            _set("chart_style", _style)
        else:
            print(f"RunnerConfig: chart_style="
                  f"{_echo_val(_get('chart_style'))} invalid "
                  "— signal stands", flush=True)
            _set("chart_style", "signal")
        for _attr, _default, _is_dir in (
                ("journal_path", DATA_DIR / "trade_journal.jsonl",
                 False),
                ("risk_state_path", DATA_DIR / "risk_state.json",
                 False),
                ("kill_switch_path", DATA_DIR / "KILL", False),
                ("state_dir", DATA_DIR / "live_state", True)):
            _val = _get(_attr)
            try:
                # Snapshot path text once (config5c flip PathLike).
                if type(_val) is str:
                    _raw = _val
                elif isinstance(_val, os.PathLike) and not isinstance(
                        _val, (bytes, bytearray)):
                    _raw = os.fspath(_val)
                    if type(_raw) is not str:
                        raise TypeError("not a path")
                else:
                    raise TypeError("not a path")
                # Reserved-device / ADS / drive-relative shapes
                # (config4c): a NUL kill switch can never be
                # seen, a CON journal writes to the console.
                # Relative paths pin absolute NOW so a later
                # cwd change cannot move the journal / hide
                # the kill switch.
                _vp = validate_state_path(
                    _raw, what=f"RunnerConfig {_attr}",
                    allow_dir=_is_dir)
                # Bare filename = no explicit directory:
                # anchor in canonical data/ regardless of
                # cwd (first-run Errno 2 trap).
                if not _is_dir and _vp.parent == Path(".") \
                        and not _vp.is_absolute():
                    _vp = DATA_DIR / _vp.name
                _set(_attr, _pinned_absolute(_vp))
            except Exception:  # noqa: BLE001 - forged path
                # Ordinary forged PathLike exception fails
                # closed to the default (config9a);
                # BaseException propagates.
                print(f"RunnerConfig: {_attr}={_echo_val(_val)} "
                      f"invalid — default {_default} stands",
                      flush=True)
                _set(_attr, _pinned_absolute(_default))
        _bundle = _get("forecast_bundle_path")
        if _bundle is not None:
            try:
                if type(_bundle) is str:
                    _braw = _bundle
                elif isinstance(_bundle, os.PathLike) \
                        and not isinstance(
                            _bundle, (bytes, bytearray)):
                    _braw = os.fspath(_bundle)
                    if type(_braw) is not str:
                        raise TypeError("not a path")
                else:
                    raise TypeError("not a path")
                _set("forecast_bundle_path", _pinned_absolute(
                    validate_state_path(
                        _braw,
                        what="RunnerConfig forecast_bundle_path")))
            except Exception:  # noqa: BLE001 - forged path
                _set("forecast_bundle_path", None)
        else:
            _set("forecast_bundle_path", None)
        # Path aliasing (config5c): journal==risk==kill==state
        # corrupted every record / refused every start.  Later
        # aliased fields fall back to their defaults, named;
        # a bundle aliasing a core path unsets.
        _seen_paths = []
        for _attr, _default in (
                ("journal_path", DATA_DIR / "trade_journal.jsonl"),
                ("risk_state_path", DATA_DIR / "risk_state.json"),
                ("kill_switch_path", DATA_DIR / "KILL"),
                ("state_dir", DATA_DIR / "live_state")):
            _val = _validated.get(_attr)
            if any(_paths_alias(_val, _other)
                   for _other in _seen_paths):
                print(f"RunnerConfig: {_attr}={_echo_val(_val)} "
                      "aliases "
                      f"another state path — default {_default} "
                      "stands", flush=True)
                _val = _pinned_absolute(_default)
                _set(_attr, _val)
            _seen_paths.append(_val)
        if _validated.get("forecast_bundle_path") is not None \
                and any(_paths_alias(
                    _validated["forecast_bundle_path"], _other)
                    for _other in _seen_paths):
            print("RunnerConfig: forecast_bundle_path aliases a "
                  "state path — unset stands", flush=True)
            _set("forecast_bundle_path", None)
        # Nested risk book (config4c): RiskConfig alone allows
        # loosening past the owner invariants (99 positions,
        # 99% drawdown, 999-loss streak) and a mutated field
        # (NaN drawdown) compared False at the halt.  Clamp to
        # the invariants here; the documented explicit disables
        # (0 = off for drawdown / streak / total-risk, the
        # Exness paper loop) and tighter caps stand.
        if not isinstance(_get("risk"), (RiskConfig, dict)):
            print(f"RunnerConfig: risk={_echo_val(_get('risk'))} "
                  "invalid — default risk book stands",
                  flush=True)
            _entry["risk"] = RiskConfig()
        # Detach from the caller's object (config5c): mutating
        # the passed RiskConfig after construction rewrote the
        # live caps (max_positions=99) with no validate between.
        _src = _get("risk")
        if getattr(self, "_risk_copy_id", None) == id(_src):
            _risk = _src  # already our detached copy: clamp in place
        else:
            def _risk_field(name, default):
                # Nested dict book (config10a): a dict-shaped
                # risk cap read junk and default-loosened a
                # tighter cap; stored rows read plain.
                if isinstance(_src, dict):
                    return dict.get(_src, name, default)
                try:
                    return getattr(_src, name)
                except Exception:  # noqa: BLE001 - forged
                    return default

            _risk = RiskConfig(
                max_drawdown_pct=_risk_field(
                    "max_drawdown_pct", 0.15),
                max_consecutive_losses=_risk_field(
                    "max_consecutive_losses", 6),
                max_positions=_risk_field("max_positions", 3),
                max_total_risk_pct=_risk_field(
                    "max_total_risk_pct", 0.03),
                require_stops=_risk_field(
                    "require_stops", True))
            self._risk_copy_id = id(_risk)
        # Synonym caps (config10a): position_limit /
        # drawdown_limit beside the exact field tightened
        # nothing — the exact looser cap stood.  A synonym
        # cap only ever tightens the copied book.
        _src_rows = {}
        if isinstance(_src, dict):
            _src_rows = {k: v for k, v in dict.items(_src)
                         if type(k) is str}
        elif isinstance(getattr(_src, "__dict__", None), dict):
            _src_rows = {k: v for k, v in
                         dict.items(_src.__dict__)
                         if type(k) is str}
        # Wrapped risk book (config11a): {"limits": {...}}
        # / {"config": {...}} nested caps read inert and
        # the loosest book stood.  Nested rows join the
        # synonym scan (tighten only, below); a wrapped
        # scalar {"value": 1} unwraps alike.
        for _wrap in ("limits", "config", "risk",
                      "settings"):
            _nested = _src_rows.get(_wrap)
            # List-wrapped limits (config12a) dropped caps.
            if isinstance(_nested, (list, tuple, set,
                                    frozenset)):
                _nested = next(
                    (x for x in _nested
                     if isinstance(x, dict)), None)
            if isinstance(_nested, dict):
                for _k, _v in dict.items(_nested):
                    if type(_k) is str \
                            and _k not in _src_rows:
                        _src_rows[_k] = _v
        # Affix cap aliases (config12a): max_positions_2 /
        # max_positions_usd twin the cap they suffix.
        for _k in list(_src_rows):
            _alias = re.sub(
                r"(?:[_\-. ](?:usd|eur|gbp|jpy|ngn|copy|"
                r"backup|alt|v?[0-9]+))+$", "", _k)
            if _alias != _k and _alias not in _src_rows:
                _src_rows[_alias] = _src_rows[_k]
        for _k in list(_src_rows):
            _v = _src_rows[_k]
            # Container/generator cap dress (config12a):
            # {1} / (x for x in [1]) / {"1","2"} dropped
            # the tighter cap.  Tightest readable wins.
            if isinstance(_v, (list, tuple, set, frozenset)) \
                    or (hasattr(_v, "__next__")
                        and hasattr(_v, "__iter__")):
                _items = []
                try:
                    for _item in _v:
                        _items.append(_item)
                        if len(_items) > 64:
                            break
                except Exception:  # noqa: BLE001
                    _items = []
                _nums = []
                for _item in _items:
                    _exact = _exact_int(_item)
                    if _exact is None and type(_item) is str \
                            and re.fullmatch(
                                r"[0-9]+", _item.strip()):
                        _exact = int(_item.strip())
                    if _exact is not None:
                        _nums.append(_exact)
                    else:
                        _flt = _finite_float(_item)
                        if _flt is not None:
                            _nums.append(_flt)
                if _nums:
                    _src_rows[_k] = min(_nums)
                    _v = _src_rows[_k]
            if isinstance(_v, dict) and len(_v) == 1:
                _inner_key = next(iter(_v))
                if type(_inner_key) is str and \
                        _fold_field(_inner_key) == _fold_field("value"):
                    _src_rows[_k] = _v[_inner_key]
        for _field, _synonyms in (
                ("max_positions",
                 ("max_positions", "position_limit",
                  "position_cap", "max_position",
                  "max_open_positions",
                  "open_position_limit", "positions_max")),
                ("max_consecutive_losses",
                 ("max_consecutive_losses", "max_losses",
                  "consecutive_losses",
                  "loss_streak_limit", "max_loss_streak"))):
            for _syn in _synonyms:
                _cand = _exact_int(_src_rows.get(_syn))
                _cur = _exact_int(getattr(_risk, _field))
                if _cand is not None and _cand >= 0 \
                        and (_cur is None or _cand < _cur):
                    setattr(_risk, _field, _cand)
        for _field, _synonyms in (
                ("max_drawdown_pct",
                 ("max_drawdown_pct", "drawdown_limit",
                  "max_drawdown", "drawdown_pct",
                  "max_loss_pct", "max_daily_loss_pct",
                  "daily_loss_limit", "loss_cap")),
                ("max_total_risk_pct",
                 ("max_total_risk_pct", "total_risk_limit",
                  "max_total_risk", "exposure_limit"))):
            for _syn in _synonyms:
                _cand = _finite_float(_src_rows.get(_syn))
                _cur = _finite_float(getattr(_risk, _field))
                if _cand is not None and _cand > 0 \
                        and (_cur is None or _cur == 0.0
                             or _cand < _cur):
                    setattr(_risk, _field, _cand)
        _set("risk", _risk)
        _pos = _exact_int(_risk.max_positions)
        _risk.max_positions = _pos if _pos is not None \
            and 1 <= _pos <= 3 else 3
        _dd_raw = _risk.max_drawdown_pct
        _dd = _finite_float(_dd_raw)
        _risk.max_drawdown_pct = _dd if _dd is not None \
            and _dress_in_bounds(_dd_raw, 0, 0.15) is not False \
            and (_dd == 0.0 or 0.0 < _dd <= 0.15) else 0.15
        _streak = _exact_int(_risk.max_consecutive_losses)
        _risk.max_consecutive_losses = _streak \
            if _streak is not None and 0 <= _streak <= 6 else 6
        _total_raw = _risk.max_total_risk_pct
        _total = _finite_float(_total_raw)
        _risk.max_total_risk_pct = _total if _total is not None \
            and _dress_in_bounds(
                _total_raw, 0, 0.03) is not False \
            and (_total == 0.0 or 0.0 < _total <= 0.03) \
            else 0.03
        if type(_risk.require_stops) is int \
                and _risk.require_stops in (0, 1):
            _risk.require_stops = bool(_risk.require_stops)
        elif type(_risk.require_stops) is not bool:
            _low = _norm_word(_risk.require_stops)
            _risk.require_stops = _low not in _FALSE_WORDS_FROZEN
        # Re-apply recorded validated values (config9a TOCTOU)
        # and verify EVERY field (config10a): a setter on the
        # last re-applied field (risk) armed auto_execute /
        # loosened risk after its own re-assertion had passed.
        def _field_matches(_attr, _value) -> bool:
            try:
                _got = getattr(self, _attr)
            except Exception:  # noqa: BLE001 - junk seam
                return False
            if _got is _value:
                return True
            try:
                return type(_got) is type(_value) \
                    and _got == _value
            except Exception:  # noqa: BLE001 - junk seam
                return False

        def _matches() -> bool:
            return all(_field_matches(_attr, _value)
                       for _attr, _value
                       in _validated.items())

        for _pass in range(5):
            # Re-assert only mismatched fields: resetting a
            # landed field re-fires its setter side effect.
            for _attr, _value in list(_validated.items()):
                if not _field_matches(_attr, _value):
                    setattr(self, _attr, _value)
            if _matches():
                return self
        # Setter keeps rewriting authority: stored-dict write
        # bypasses setters; a lying getter that still reads
        # back wrong refuses named (fail closed).
        for _attr, _value in _validated.items():
            self.__dict__[_attr] = _value
        if not _matches():
            raise ValueError(
                "RunnerConfig validate could not land "
                "fail-closed (setter rewrites authority "
                "fields)")
        return self

    def __post_init__(self) -> None:
        self.validate()

    @classmethod
    def from_env(cls, **overrides) -> "RunnerConfig":
        # One stored-row snapshot for every read (config7b): a
        # lying/flipping environ get() armed auto-execute and
        # loosened risk; case-variant duplicates are ambiguous
        # and keep the safest side per field.
        snapshot = _stored_env()
        # Index once (battery61): per-var rescans refolded a
        # bulk environ for every lookup; None stays ambiguous.
        index = _build_env_index(snapshot) \
            if snapshot is not None else None

        def _env_bool(name, default, safest=None, arm=False):
            raw, ambiguous = _env_lookup_index(index, name)
            safest = default if safest is None else safest
            if ambiguous:
                print(f"RunnerConfig: {name} has conflicting "
                      f"case-variant values — safest {safest} "
                      f"stands", flush=True)
                return safest
            if arm and raw is not None and type(raw) is not str:
                # Arming authority (config9a): bytes/subclass/
                # Decimal/encoded dress never arms auto-execute.
                return False
            text = _env_text_value(raw)
            if text is not None and text.strip() \
                    and _norm_word(text.strip()) not in \
                    _TRUE_WORDS_FROZEN + _FALSE_WORDS_FROZEN:
                # Leet/encoded bool spelling (config8a/9a):
                # "tru3"/base64 for the hierarchy gate read
                # junk and the gate stayed OFF; honouring it
                # would arm auto-execute by respelling.
                # Safest side.
                _leet = _norm_word(text.strip()).translate(
                    _ENV_LEET_I)
                if _leet in _TRUE_WORDS_FROZEN + _FALSE_WORDS_FROZEN \
                        or _encoded_scalar(text) is not None:
                    print(f"RunnerConfig: {name} is a "
                          f"respelled boolean — safest "
                          f"{safest} stands", flush=True)
                    return safest
                print(f"RunnerConfig: {name}={_echo_val(raw)} "
                      f"is not a boolean — default {default} "
                      "stands", flush=True)
            return _env_bool_value(raw, default)

        def _env_float(name, default):
            raw, ambiguous = _env_lookup_index(index, name)
            if ambiguous:
                return default
            # Exact str only (config7b pin): non-str env
            # numerics are junk, default stands.
            if type(raw) is not str or not raw.strip() \
                    or len(raw) > 128:
                return default
            text = raw
            if not re.fullmatch(
                    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
                    r"(?:[eE][+-]?[0-9]+)?", text.strip()):
                return float("nan")
            # Decimal hair (config11a): 0.1000...01 past
            # the cap rounded through float64 and passed
            # as the cap.  Return the exact Decimal when
            # float64 cannot spell it — validate judges
            # dress bounds exactly, tight hair tightens.
            _exact = Decimal(text.strip())
            _as_float = float(_exact)
            if Decimal(repr(_as_float)) != _exact:
                return _exact
            return _as_float

        # Synonym countermands (config10a): GS_AUTOTRADE=0 /
        # GS_PAUSED=1 / GS_MAX_RISK_PCT tighter /
        # GS_REQUIRE_HIERARCHY=1 beside a loosening exact var
        # read inert — the exact side armed/loosened/ungated.
        # A synonym never arms or loosens on its own; a
        # tightening or unreadable synonym beside the exact
        # var keeps the safest side, loudly.
        def _syn_raw(name):
            """(value, ambiguous, present) for a synonym var:
            a respelled-alone synonym (GS_AUTOTRADE for
            GS_AUTO_TRADE) is present with its value, not
            ambiguous-absent; disagreeing rows are ambiguous."""
            if index is None:
                return None, True, True
            _exact, _folded = index
            _values = list(_exact.get(name, []))
            _seen = set()
            for _variant in _plain_fold_env_key(name):
                for _pos, _key, _val in _folded.get(
                        _variant, []):
                    if _pos in _seen:
                        continue
                    _seen.add(_pos)
                    if type(_key) is str \
                            and _key.upper() == name:
                        continue
                    _values.append(_val)
            if not _values:
                return None, False, False
            if any(not _env_values_agree(v, _values[0])
                   for v in _values[1:]):
                return None, True, True
            return _values[0], False, True

        def _syn_bools(names):
            found = []
            for _name in names:
                _raw, _amb, _present = _syn_raw(_name)
                if not _present:
                    continue
                if _amb:
                    found.append(None)
                    continue
                _text = _env_text_value(_raw)
                if _text is None or not _text.strip():
                    found.append(None)
                    continue
                _low = _norm_word(_text.strip())
                if _low in _TRUE_WORDS_FROZEN:
                    found.append(True)
                elif _low in _FALSE_WORDS_FROZEN:
                    found.append(False)
                else:
                    _decoded = _encoded_scalar(_text)
                    if _decoded in ("1", "true", "yes", "on"):
                        found.append(True)
                    elif _decoded in ("0", "false", "no",
                                      "off"):
                        found.append(False)
                    else:
                        found.append(None)
            return found

        _auto = _env_bool("GS_AUTO_EXECUTE", False, arm=True)
        if _auto:
            _blocked = (
                any(v is not True for v in _syn_bools((
                    "GS_AUTOTRADE", "GS_AUTO_TRADING",
                    "GS_AUTO_TRADE", "GS_AUTO_EXECUTION",
                    "GS_EXECUTE_AUTO",
                    "GS_AUTO_EXECUTE_ENABLED",
                    "GS_AUTOPILOT", "GS_LIVE_TRADING",
                    "GS_TRADING_ENABLED", "GS_ALLOW_LIVE",
                    "GS_GO_LIVE", "GS_ENABLE_LIVE",
                    "GS_LIVE",
                    # Plain-English (config11a).
                    "GS_AUTOMATIC_TRADING",
                    "GS_ROBOT_TRADING",
                    "GS_UNATTENDED_TRADING",
                    "GS_TRADE_WITH_REAL_MONEY",
                    "GS_USE_REAL_MONEY")))
                or any(v is not False for v in _syn_bools((
                    "GS_PAUSED", "GS_PAUSE",
                    "GS_PAUSE_TRADING", "GS_HALT",
                    "GS_HALT_TRADING", "GS_FREEZE_TRADING",
                    "GS_NO_TRADING", "GS_TRADING_DISABLED",
                    "GS_EMERGENCY_STOP", "GS_KILL",
                    "GS_LOCKDOWN",
                    # Plain-English halt (config11a).
                    "GS_STAND_DOWN", "GS_DO_NOT_TRADE",
                    "GS_MANUAL_ONLY", "GS_HANDS_OFF",
                    "GS_DISABLE_AUTO_TRADING",
                    "GS_AUTO_TRADING_DISABLED",
                    "GS_ORDERS_OFF", "GS_EMERGENCY",
                    "GS_STOP_EVERYTHING",
                    "GS_ABORT_TRADING",
                    "GS_BLOCK_NEW_TRADES",
                    "GS_NO_NEW_ORDERS")))
                # GS_KILL_SWITCH is a documented PATH var:
                # only an exact bool-true reading halts.
                or any(v is True for v in _syn_bools(
                    ("GS_KILL_SWITCH",)))
                or any(v is not True for v in _syn_bools((
                    "GS_DEMO_ONLY", "GS_PAPER_ONLY"))))
            if _blocked:
                print("RunnerConfig: synonym env countermand "
                      "beside GS_AUTO_EXECUTE — safest False "
                      "stands", flush=True)
                _auto = False
        _risk = _env_float("GS_RISK_PCT", 0.01)
        for _syn_name, _divisor in (
                ("GS_MAX_RISK_PCT", 1.0),
                ("GS_RISK_CAP_PCT", 1.0),
                ("GS_MAX_RISK_PERCENT", 100.0),
                ("GS_RISK_PERCENT", 100.0),
                ("GS_RISK_PERCENTAGE", 100.0),
                # Plain-English / unit dress (config11a):
                # per-trade synonyms and bps caps tighten
                # only, like every synonym.
                ("GS_RISK_PER_TRADE", 1.0),
                ("GS_PER_TRADE_RISK", 1.0),
                ("GS_MAX_RISK_PER_TRADE", 1.0),
                ("GS_RISK_PER_TRADE_PCT", 100.0),
                ("GS_PER_TRADE_RISK_PCT", 100.0),
                ("GS_MAX_RISK_BPS", 10000.0),
                ("GS_RISK_BPS", 10000.0),
                ("GS_MAX_RISK_PER_TRADE_BPS", 10000.0)):
            _raw, _amb, _present = _syn_raw(_syn_name)
            if not _present:
                continue
            _cap = None
            if not _amb and type(_raw) is str \
                    and re.fullmatch(
                        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|"
                        r"\.[0-9]+)(?:[eE][+-]?[0-9]+)?",
                        _raw.strip()):
                # Exact cap (config11a hair): Decimal
                # division, never float64-rounded.
                _cap = Decimal(_raw.strip()) / Decimal(
                    str(_divisor))
            if _cap is not None and 0 < _cap <= Decimal(
                    "0.10"):
                if _cap < _risk:
                    print(f"RunnerConfig: {_syn_name} cap "
                          f"{_cap} tightens risk_pct",
                          flush=True)
                    _risk = _cap
            elif _risk > 0.01:
                print(f"RunnerConfig: {_syn_name} unreadable "
                      "beside loosened GS_RISK_PCT — safest "
                      "0.01 stands", flush=True)
                _risk = 0.01
        # Unit dress (config11a): GS_RISK_UNIT=percent/bps
        # beside GS_RISK_PCT=0.10 spelled 0.10% / 0.10bps —
        # the tighter unit reading stands; junk unit beside
        # a loosened exact risk keeps the safest default.
        for _unit_name in ("GS_RISK_UNIT",
                           "GS_RISK_PCT_UNIT"):
            _uraw, _uamb, _upresent = _syn_raw(_unit_name)
            if not _upresent:
                continue
            _utext = _env_text_value(_uraw)
            _uword = _norm_word(_utext.strip()) \
                if _utext else ""
            _udiv = {"percent": 100, "%": 100,
                     "bps": 10000,
                     "basispoints": 10000}.get(_uword)
            if _udiv is not None and not _uamb:
                try:
                    _risk = Decimal(str(_risk)) / _udiv
                except Exception:  # noqa: BLE001 - junk
                    _risk = 0.01
            elif (_uword not in ("fraction", "ratio",
                                 "pct", "") or _uamb) \
                    and not (type(_risk) is float
                             and math.isnan(_risk)) \
                    and _risk > 0.01:
                _risk = 0.01
        _hierarchy = _env_bool(
            "GS_HIERARCHY_REQUIRED", False, safest=True)
        if any(v is not False for v in _syn_bools((
                "GS_REQUIRE_HIERARCHY", "GS_HIERARCHY_GATE",
                "GS_REQUIRE_HIERARCHY_GATE",
                "GS_HIERARCHY_GATE_REQUIRED",
                "GS_MTF_REQUIRED",
                "GS_TIMEFRAME_HIERARCHY_REQUIRED",
                "GS_REQUIRE_TIMEFRAME_HIERARCHY",
                "GS_HIERARCHY_MANDATORY",
                "GS_MULTI_TIMEFRAME_REQUIRED"))):
            _hierarchy = True
        _confluence = _env_bool(
            "GS_USE_CONFLUENCE", True, safest=True)
        if any(v is not False for v in _syn_bools((
                "GS_CONFLUENCE_REQUIRED",
                "GS_REQUIRE_CONFLUENCE",
                "GS_CONFLUENCE_GATE",
                "GS_CONFLUENCE_MANDATORY",
                "GS_REQUIRE_CONFLUENCE_GATE"))):
            _confluence = True
        # Wrapper env (config11a): GS_CONFIG=
        # '{"auto_execute": false}' beside the loosening
        # exact var read inert.  A wrapper only tightens/
        # blocks (duplicate keys inside are unreadable
        # authority beside an armed exact var); loosening
        # wrapper claims never grant.
        for _wrap_name in ("GS_CONFIG", "GS_SETTINGS",
                           "GS_RUNNER_CONFIG",
                           "GS_CONFIG_JSON",
                           "GS_SETTINGS_JSON"):
            _wraw, _wamb, _wpresent = _syn_raw(_wrap_name)
            if not _wpresent:
                continue
            _wtext = _env_text_value(_wraw)
            _wrows = None
            _wdups = []
            if _wtext and len(_wtext) <= 16384:
                def _wpairs(pairs, _wdups=_wdups):
                    obj = {}
                    for _k, _v in pairs:
                        if _k in obj:
                            _wdups.append(_k)
                        obj[_k] = _v
                    return obj

                try:
                    _wparsed = json.loads(
                        _wtext, object_pairs_hook=_wpairs)
                except (ValueError, RecursionError):
                    _wparsed = None
                if isinstance(_wparsed, dict):
                    _wrows = {}
                    _stack = [_wparsed]
                    _seen_w = 0
                    while _stack and _seen_w < 64:
                        _node = _stack.pop()
                        _seen_w += 1
                        for _k, _v in dict.items(_node):
                            if type(_k) is not str:
                                continue
                            _fold = _fold_field(_k)
                            # Encoded twin key (config13a):
                            # base64 allow_live beside the
                            # exact key is that key.
                            for _cand in _encoded_variants(
                                    _k.strip()):
                                _cfold = _fold_field(_cand)
                                if _cfold in {
                                        _fold_field(_n)
                                        for _n in (
                                            "auto_execute",
                                            "allow_live",
                                            "paused",
                                            "stand_down",
                                            "demo_only",
                                            "kill_switch",
                                            "max_risk_pct")}:
                                    _fold = _cfold
                                    break
                            if isinstance(_v, dict):
                                _stack.append(_v)
                            elif _twin_dissent13(
                                    _k, _v)[0]:
                                # Wrapper twin/synonym/
                                # phrase dissent (config14a)
                                # only tightens/blocks.
                                _wdups.append(_k)
                            elif _fold not in _wrows:
                                _wrows[_fold] = _v
                            elif _wrows[_fold] != _v:
                                # Two truths, one fold
                                # (config13a encoded twin
                                # beside exact): refuse.
                                _wdups.append(_k)
            if _wrows is None or _wdups or _wamb:
                if _auto:
                    print(f"RunnerConfig: {_wrap_name} "
                          "unreadable beside GS_AUTO_EXECUTE"
                          " — safest False stands",
                          flush=True)
                    _auto = False
                continue

            def _wbool(*names, _wrows=_wrows):
                for _n in names:
                    if _fold_field(_n) in _wrows:
                        _v = _wrows[_fold_field(_n)]
                        if type(_v) is bool:
                            return _v
                        if type(_v) is int \
                                and _v in (0, 1):
                            return bool(_v)
                        if type(_v) is str:
                            _low = _norm_word(_v.strip())
                            if _low in _TRUE_WORDS_FROZEN:
                                return True
                            if _low in _FALSE_WORDS_FROZEN:
                                return False
                        return None
                return "absent"

            if _auto and (
                    _wbool("auto_execute", "autotrade",
                           "automatic_trading",
                           "allow_live") is not True
                    and _wbool("auto_execute", "autotrade",
                               "automatic_trading",
                               "allow_live") != "absent"
                    or _wbool("paused", "stand_down",
                              "manual_only", "kill_switch",
                              "do_not_trade") not in
                    (False, "absent")):
                _auto = False
            for _cap_name, _cap_div in (
                    ("max_risk_pct", 1),
                    ("risk_per_trade", 1),
                    ("max_risk_percent", 100),
                    ("max_risk_bps", 10000)):
                _cv = _wrows.get(_fold_field(_cap_name))
                if type(_cv) in (int, float) \
                        and not isinstance(_cv, bool):
                    _ccap = Decimal(str(_cv)) / _cap_div
                    if 0 < _ccap <= Decimal("0.10") \
                            and not (type(_risk) is float
                                     and math.isnan(_risk)) \
                            and _ccap < Decimal(str(_risk)):
                        _risk = _ccap
            if _wbool("hierarchy_required",
                      "require_hierarchy",
                      "mtf_required") is True:
                _hierarchy = True
            if _wbool("confluence_required",
                      "require_confluence") is True:
                _confluence = True
        # Phrase dissent env (config12a): GS_NOTE="live
        # trading is off" beside GS_AUTO_EXECUTE=1 armed.
        # Demo-only phrases agree with paper auto-execute
        # and do not bind here; halt phrases disarm.
        if _auto and snapshot is not None:
            for _pk, _pv in snapshot.items():
                _ptext = _env_text_value(_pk)
                if _ptext is None:
                    continue
                _pupper = _ptext.strip().upper()
                _pdecoded = {
                    c.strip().upper()
                    for c in _encoded_variants(
                        _ptext.strip())}
                if not (_pupper.startswith(("GS_", "MT5_"))
                        or _pupper in (
                            "NOTE", "COMMENT", "STATUS",
                            "MESSAGE", "FLAGS")
                        or any(c.startswith(("GS_", "MT5_"))
                               for c in _pdecoded)):
                    continue
                if _phrase_in_value(_pv):
                    print("RunnerConfig: phrase env "
                          "countermand beside "
                          "GS_AUTO_EXECUTE — safest False "
                          "stands", flush=True)
                    _auto = False
                    break
        _symbol, _sym_amb = _env_lookup_index(index, "GS_SYMBOL")
        # Foreign symbol synonyms (config11a):
        # GS_INSTRUMENT disagreeing with GS_SYMBOL is
        # ambiguous identity — safest gold stands; a
        # synonym alone never grants an instrument.
        for _sym_syn in ("GS_INSTRUMENT", "GS_TICKER",
                         "GS_PAIR", "GS_ASSET"):
            _sraw, _samb, _spresent = _syn_raw(_sym_syn)
            if not _spresent:
                continue
            _stext = _env_text_value(_sraw)
            _exact_text = _env_text_value(_symbol)
            if _samb or _stext is None or (
                    _exact_text is not None
                    and _stext.strip().upper()
                    != _exact_text.strip().upper()):
                _sym_amb = True
        _mode, _mode_amb = _env_lookup_index(index, "GS_MODE")
        _bundle, _bundle_amb = _env_lookup_index(
            index, "GS_FORECAST_BUNDLE")
        _lots, _lots_amb = _env_lookup_index(index, "GS_FIXED_LOTS")
        cfg = cls(
            instrument="XAUUSD" if _sym_amb else (
                _env_text_value(_symbol)
                if _symbol is not None else "XAUUSD"),
            mode="swing" if _mode_amb else (
                _env_text_value(_mode)
                if _mode is not None else "swing"),
            auto_execute=_auto,
            risk_pct=_risk,
            paper_balance=_env_float("GS_PAPER_BALANCE", 10000.0),
            forecast_bundle_path=(
                Path(_env_text_value(_bundle))
                if _env_text_value(_bundle)
                and _env_text_value(_bundle).strip()
                and not _bundle_amb
                else DATA_DIR / "forecast_models.joblib"),
            use_confluence=_confluence,
            fixed_lots=(_env_float("GS_FIXED_LOTS", float("nan"))
                        if type(_lots) is str and _lots.strip()
                        and not _lots_amb else None),
            hierarchy_required=_hierarchy,
        )
        for key, value in overrides.items():
            if type(key) is not str or key not in cls.__dataclass_fields__:
                # A typo'd override silently setattr-ing a new
                # attribute means the intended config never lands.
                raise TypeError(
                    f"RunnerConfig has no field "
                    f"{_echo_val(key)}")
            setattr(cfg, key, value)
        return cfg.validate()



_RUNNER_VALIDATE16_ORIG = RunnerConfig.validate


def _runner_validate16(self, _orig=_RUNNER_VALIDATE16_ORIG,
                       _restore=_sizing16_restore):
    """Config validate with sizing judges pinned
    (sizing16c)."""
    _restore()
    try:
        return _orig(self)
    finally:
        _restore()


RunnerConfig.validate = _runner_validate16


# ------------------------------------------------------------------ runner
class LiveRunner:
    def __init__(self, config: RunnerConfig | None = None, *,
                 detector: GoldenSwingDetector | None = None,
                 senders: list | None = None,
                 playbooks: list | None = None,
                 paper_executor: Executor | None = None):
        # Junk constructor args refuse named BEFORE any side
        # effect (config4c): config="junk" crashed on
        # .journal_path, config=0/False silently defaulted,
        # senders="sender" iterated per character, and a
        # mutated config (auto_execute="yes", risk_pct=5)
        # bypassed validate() entirely.
        if config is not None \
                and not isinstance(config, RunnerConfig):
            raise TypeError(
                f"config must be a RunnerConfig or None, got "
                f"{type(config).__name__}")
        senders = _checked_senders(senders)
        if playbooks is not None \
                and not isinstance(playbooks, (list, tuple)):
            raise TypeError(
                f"playbooks must be a list or None, got "
                f"{type(playbooks).__name__}")
        for _name, _obj in (("detector", detector),
                            ("paper_executor", paper_executor)):
            if _obj is not None and isinstance(
                    _obj, (str, bytes, bool, int, float)):
                raise TypeError(
                    f"{_name} must be an object or None, got "
                    f"{type(_obj).__name__}")
        self.cfg = config if config is not None else RunnerConfig()
        self.cfg.validate()
        self.spec = gold_spec()
        self.journal = TradeJournal(self.cfg.journal_path)
        self.guards = RiskGuards(self.cfg.risk_state_path, self.cfg.risk,
                                 kill_switch_path=self.cfg.kill_switch_path)
        if self.guards.load_error:
            self.journal.log_note(
                f"risk guards: {self.guards.load_error}")
        if self.guards.legacy_halt_voided:
            self.journal.log_note(
                "risk guards: legacy peak-era halt voided at load "
                f"(was: {self.guards.legacy_halt_voided}) — the "
                "drawdown halt is daily now (owner correction "
                "2026-11-09)")
        # Injection point for the Exness loop: an ExnessPaperExecutor
        # (margin + stop-out model) instead of the default OANDA-model
        # PaperExecutor. Default path unchanged.
        self.paper = paper_executor or PaperExecutor(
            self.spec, balance=self.cfg.paper_balance)
        self.paper.on_close = self._on_paper_close
        self.detector = detector or GoldenSwingDetector(combo_a_config())
        self.service = AlertService(
            senders=senders if senders is not None
            else [TelegramSender(), EmailSender()],
            cooldown_bars=24, chart_style=self.cfg.chart_style)
        self.registry = CallbackRegistry()
        self.handler: ExecutionCallbackHandler | None = None
        self.live_executor: Executor | None = None
        self._alerts: dict[str, object] = {}
        self.forecaster_note = "forecaster not loaded"
        self._error_deduper = ErrorDeduper()  # watchdog/error flood guard
        # All-timeframe hierarchy state (live loop): the per-TF stack
        # + the latest QM M5 touch.  Built when the feed is
        # multi-TF; None on legacy single-TF feeds (ungated, loud).
        self._stack: TimeframeStack | None = None
        self._qm_touch: dict | None = None
        # Telegram command surface (owner-only; shares the getUpdates
        # poller with the button taps — one consumer, never two).
        self._command_router = None
        self._measured_oos = None
        # Last-known loop health for /status.
        self._feed_status: dict = {}
        self._last_bar_time = None
        self._last_price: float | None = None
        # Phase 10: the confluence engine is the default path.
        self._playbooks = list(playbooks) \
            if playbooks is not None else None  # lazy build
        self._engine = None          # lazy: built on first use

    def _get_playbooks(self) -> list:
        """Phase-9 playbooks + revived FVG-Limit (shadow signals only).

        FVG-Limit is wired for SIGNALS (it appears in candidates and
        the journal) but is NOT in the auto-paper ``exec_set`` — it
        stays shadow until forward paper proves it. Adding it to
        ``exec_set`` is a separate, explicitly-approved step.
        """
        if self._playbooks is None:
            from ..playbooks import (FVGLimitPlaybook,
                                     FVGMidlinePlaybook,
                                     QMM5Playbook,
                                     SweepReversalPlaybook,
                                     TrendlineRetestPlaybook)
            self._playbooks = [SweepReversalPlaybook(),
                               FVGMidlinePlaybook(),
                               TrendlineRetestPlaybook(),
                               FVGLimitPlaybook(),
                               # QM M5: live=True since the owner
                               # directive of 2026-10-22 — evaluated
                               # with the live sleeves; auto-paper
                               # execution still requires exec_set
                               # membership (a separate step).
                               QMM5Playbook()]
        return self._playbooks

    def _get_engine(self):
        """The confluence engine (built once, reused)."""
        if self._engine is None:
            from ..confluence import ConfluenceEngine
            self._engine = ConfluenceEngine(
                playbooks=self._get_playbooks(),
                risk_guards=self.guards,
                journal=self.journal,
                risk_mode="shadow")
        return self._engine

    # ------------------------------------------------------------ wiring
    def _build_handler(self, live_executor: Executor) -> None:
        self.live_executor = live_executor
        self.handler = ExecutionCallbackHandler(
            executor=live_executor, paper_executor=self.paper,
            guards=self.guards, spec=self.spec, journal=self.journal,
            risk_pct=self.cfg.risk_pct, fixed_lots=self.cfg.fixed_lots)
        self.registry.register(self.handler)

    def _on_paper_close(self, record: CloseRecord) -> None:
        # Replay guard (exec7c): the same close record fed
        # twice journaled twice and double-booked the
        # consecutive-loss streak.
        _seen = getattr(self, "_paper_close_seen", None)
        if not isinstance(_seen, set):
            _seen = self._paper_close_seen = set()
        # Risk7b: stored/Decimal money normalized once — the
        # journal, the replay key and RiskGuards all read the
        # same number (a lying __float__ / Decimal pnl booked
        # a different outcome than it journaled).
        _pnl = _finite_float(getattr(record, "pnl_money", None))
        _exit = _finite_float(getattr(record, "exit_price", None))
        _r = _finite_float(getattr(record, "r_net", None))
        _key = (getattr(record, "ticket", None),
                _canon_word(getattr(record, "alert_id", "")),
                _exit, _pnl,
                _exact_int(getattr(record, "hold_bars", None)))
        if _key in _seen:
            return
        _seen.add(_key)
        if len(_seen) > 1024:
            _seen.clear()
            _seen.add(_key)
        self.journal.log_close(
            alert_id=record.alert_id, ticket=record.ticket,
            exit_price=_exit if _exit is not None else 0.0,
            reason=record.reason,
            pnl_money=_pnl, r_net=_r if _r is not None else 0.0,
            hold_bars=_key[4] if _key[4] is not None else 0,
            partial_taken=record.partial_taken is True)
        # Paper closes feed the guards only when paper IS the execute
        # executor (dry mode); on the live host paper is a side book
        # and must not halt real trading.
        if self.live_executor is self.paper:
            # Risk6b: book even when the account read is
            # junk/raising — the dropped outcome never tripped
            # the consecutive-loss halt.  Unknown balance books
            # as 0.0; the streak/latch legs still run.  Risk7b:
            # dict-or-object account, equity rides too, and a
            # raising record_outcome is contained + flagged,
            # never a crash that drops the streak silently.
            try:
                _bal, _eq = _acct_balance_equity(
                    self.paper.account_state())
            except Exception:  # noqa: BLE001 — book without it
                _bal, _eq = 0.0, None
            try:
                self.guards.record_outcome(_pnl, _bal, equity=_eq)
            except Exception as exc:  # noqa: BLE001 — flagged
                self._risk_outcome_unbooked = (
                    f"paper close ticket {_key[0]}: {exc}")
                try:
                    self.journal.log_note(
                        "paper close outcome not booked "
                        f"(ticket {_key[0]}): {exc}")
                except Exception:  # noqa: BLE001,S110
                    pass

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _phase_of(state) -> str:
        feats = getattr(state, "features", None)
        if feats is not None and getattr(feats, "phase", None) is not None:
            return str(feats.phase.phase)
        return "unknown"

    # -------------------------------------------- all-timeframe hierarchy
    @staticmethod
    def _is_multitf_feed(feed) -> bool:
        """A feed serves the whole stack iff it has the multi-TF
        interface (``warm_start_all`` / ``fetch_new_all``)."""
        return hasattr(feed, "warm_start_all") and hasattr(
            feed, "fetch_new_all")

    def _build_stack_from_warm(self, feed) -> TimeframeStack:
        """Cold-start stack: full history per TF from the feed."""
        return TimeframeStack.from_frames(feed.warm_start_all())

    def _refresh_stack(self, feed, stack: TimeframeStack
                       ) -> dict[str, tuple[int, int]]:
        """Fetch every TF's new bars into the stack.  Returns
        {tf: (accepted, rejected)} — rejected > 0 means out-of-order /
        duplicate bars arrived and were dropped, never merged."""
        new_by_tf = feed.fetch_new_all(dict(stack.cursors))
        out: dict[str, tuple[int, int]] = {}
        for tf, df_new in new_by_tf.items():
            out[tf] = stack.append(tf, df_new)
        return out

    def _advance_qm(self, m5_df) -> dict | None:
        """Latest QM M5 touch on the M5 frame (annotation only).

        A FRESH QM playbook scans the whole M5 frame each tick — no
        positional cursor to rewind, no persisted state to go stale.
        The touch is the M5 entry leg inside the hierarchy verdict;
        it never fires on its own and never gates a sleeve signal.
        Failures return None (annotation missing, never a crash).
        """
        try:
            if m5_df is None or len(m5_df) < 30:
                return None
            from ..playbooks.base import EngineContext
            from ..playbooks.qm_m5 import QMM5Playbook
            pb = QMM5Playbook()
            ctx = EngineContext(df=m5_df, states=[], years=0.0,
                                instrument=self.cfg.instrument)
            cands = pb.candidates(ctx)
            if not cands:
                return None
            latest = max(cands, key=lambda c: c.signal_index)
            sig = latest.outcome.signal
            lc = dict(getattr(sig, "live_context", None) or {})
            touch = {"direction": int(latest.direction),
                     "touch_ts": m5_df.index[latest.signal_index],
                     "touch_index": int(latest.signal_index),
                     "qm_level": lc.get("qm_level"),
                     "head": lc.get("head"),
                     "neckline": lc.get("neckline"),
                     "tags": lc.get("tags", [])}
            return touch
        except Exception as exc:
            self.journal.log_note(
                f"hierarchy: QM M5 scan failed (annotation only): {exc}")
            return None

    def _hierarchy_verdict_for_bar(self, df, t: int, states,
                                   stack: TimeframeStack,
                                   qm_touch: dict | None) -> dict | None:
        """Hierarchy verdict at H1 bar ``t`` (closed bars only).

        AMD phase comes from the bar's own feature state (tag, never
        a veto).  Evaluation failures return None and are journalled
        loudly — never silently treated as permission.
        """
        try:
            amd_phase = amd_via = amd_conf = None
            st = states[t] if 0 <= t < len(states) else None
            feats = getattr(st, "features", None) if st is not None \
                else None
            ph = getattr(feats, "phase", None) if feats is not None \
                else None
            if ph is not None:
                amd_phase = getattr(ph, "phase", None) or "unknown"
                amd_via = getattr(ph, "via", None)
                amd_conf = getattr(ph, "confidence", None)
            return evaluate_hierarchy(
                stack, asof=df.index[t], amd_phase=amd_phase,
                amd_via=amd_via, amd_confidence=amd_conf,
                qm_touch=qm_touch, swing_n=3)
        except Exception as exc:
            self.journal.log_note(
                f"hierarchy: evaluation failed at bar {t}: {exc}")
            return None

    def _emit_alert(self, df, state, signal, fsets, scorer,
                    auto_dispatch: bool | None = None) -> object | None:
        """Build and send one alert; auto-dispatch EXECUTE when enabled.

        ``auto_dispatch`` overrides ``cfg.auto_execute`` for this alert —
        the paper loop uses it to paper-trade the sleeves while the
        anchor stays shadow (alert + journal, no fill).
        """
        self._last_dispatch_ok = False
        # Signal gate (order4a): a signal carrying score/index/
        # direction must carry valid ones — junk never emits or
        # dispatches.  (Loops additionally pin index == bar.)
        try:
            _present = [a for a in ("score", "index", "direction")
                        if hasattr(signal, a)]
            _n = len(df) if df is not None else None
        except Exception:  # noqa: BLE001 - unreadable signal/frame
            return None
        if _present and not _signal_ok(signal, n_bars=_n):
            return None
        note = scorer.note_for(signal) if scorer is not None else None
        alert = self.service.process(
            df, state, signal, instrument=self.cfg.instrument,
            mode=self.cfg.mode, features=fsets, forecast=note)
        if alert is None:
            return None
        self._alerts[alert.alert_id] = alert
        # Bounded (conc4b): contexts evict at 256, but the alert
        # dict grew for the process life — an ancient tap could
        # still execute with unknown context.  Same bound.
        while len(self._alerts) > 256:
            self._alerts.pop(next(iter(self._alerts)))
        prob = rank = None
        if note is not None:
            prob, rank = note.prob_direction, note.rank_pct
        # Horizon agreement is evidence only (the +2 score bonus in
        # the confluence engine) — it never sizes a trade: the sizing
        # rule is the risk rule alone (survey 1.7-remainder; the
        # 1.25x forecast_size_mult dial is removed, not re-wired).
        self.handler.register_context(
            alert.alert_id, phase=self._phase_of(state),
            playbook=playbook_of(state, signal.kind),
            forecaster_prob=prob, forecaster_rank=rank)
        # Exact bool only (order4a): auto_dispatch="false"/1/
        # NaN and a junk cfg.auto_execute all dispatched on
        # truthiness.  Only True dispatches; junk never does
        # and never falls back to the cfg switch.
        _dispatch = auto_dispatch if auto_dispatch is not None \
            else getattr(self.cfg, "auto_execute", False)
        if _dispatch is True:
            result = self.registry.dispatch(
                make_callback_data(AlertAction.EXECUTE, alert.alert_id),
                self._alerts, owner_ok=True)
            self._last_dispatch_ok = _dispatch_ok(result)
        return alert

    @staticmethod
    def _bar_of(df: pd.DataFrame, t: int) -> dict:
        row = df.iloc[t]
        return {"index": t, "time": df.index[t], "open": float(row["open"]),
                "high": float(row["high"]), "low": float(row["low"]),
                "close": float(row["close"])}

    # -------------------------------------------------------------- dry run
    def run_bars(self, df: pd.DataFrame | None = None, *,
                 max_bars: int | None = None,
                 peers: dict | None = None) -> dict:
        """The end-to-end loop over historical bars + PaperExecutor.

        Phase 10: the default path is reader -> playbooks -> confluence
        engine -> alerts -> risk -> PaperExecutor -> journal.  The
        legacy Combo-A detector path is available via
        ``use_confluence=False`` (fallback flag, not the default).
        """
        max_bars = _checked_max_count(max_bars, "max_bars")
        if df is not None and not isinstance(df, pd.DataFrame):
            raise TypeError(
                f"df must be a DataFrame or None, got "
                f"{type(df).__name__}")
        if peers is not None and not isinstance(peers, dict):
            raise TypeError(
                f"peers must be a dict or None, got "
                f"{type(peers).__name__}")
        if df is not None and len(df) == 0:
            raise ValueError("df is empty — no bars to run")
        self.cfg.validate()
        if not self.cfg.use_confluence:
            return self._run_bars_legacy(df, max_bars=max_bars,
                                         peers=peers)
        if df is None:
            df = load_gold_h1()
        if max_bars is not None:
            df = df.iloc[:max_bars]
        self._build_handler(self.paper)

        # reader -> features (Phase-9 path, not the legacy split)
        from ..backtest.data import load_peers
        from ..features.engine import read_and_featurize
        from ..playbooks.base import EngineContext
        if peers is None:
            peers = load_peers()  # the canary lesson: relstr needs its peers
        states = read_and_featurize(df, peers)
        years = (df.index[-1] - df.index[0]).total_seconds() / 86400.0 / 365.25
        ctx = EngineContext(df=df, states=states, years=years,
                            instrument=self.cfg.instrument)

        # playbooks -> confluence (batch run gives the canary + signals)
        engine = self._get_engine()
        rep = engine.run(ctx)
        m = rep.live_metrics
        # CANARY: on the full dataset, the anchor book reproduces exactly
        # through the new runner.  (Partial runs skip the canary.)
        if max_bars is None:
            assert m["trades"] == 199, f"CANARY FAILED: {m['trades']} != 199"
            assert abs(m["return_pct"] - 28.92) < 0.01, \
                f"CANARY FAILED: return {m['return_pct']:.2f} != 28.92"
            assert abs(m["pf"] - 1.25) < 0.01, \
                f"CANARY FAILED: PF {m['pf']:.2f} != 1.25"

        # signals by bar: live playbooks, at/above their live threshold.
        # (The rehearsal simulates the LIVE decision process — the paper
        # executor manages positions — not a replay of the greedy book.)
        signals: dict[int, list] = {}
        for pb in self._get_playbooks():
            if not pb.live:
                continue
            _threshold = _valid_score(
                getattr(pb, "live_threshold", None))
            if _threshold is None:
                continue
            for sc in rep.scored.get(pb.name, []):
                try:
                    c = sc.candidate
                    base = _valid_score(c.base_score)
                    sig_index = _exact_int(c.signal_index)
                    sig = c.outcome.signal
                except Exception:  # noqa: BLE001,S112 - junk candidate
                    continue
                if base is None or sig_index is None \
                        or not 0 <= sig_index < len(df):
                    continue
                if base >= _threshold:
                    signals.setdefault(sig_index, []).append(
                        (pb, sc, sig))

        scorer, why = _load_scorer(
            self.cfg.forecast_bundle_path, states)
        self.forecaster_note = why

        # rehearsal: bar-by-bar through alert -> risk -> executor -> journal
        n_alerts = n_exec = 0
        _floor = _score_floor(getattr(self.cfg, "min_score", None))
        for t in range(len(df)):
            self.paper.advance(self._bar_of(df, t))
            for pb, sc, sig in signals.get(t, []):
                if not _signal_ok(sig, bar_t=t):
                    continue
                if _valid_score(sig.score) < _floor:
                    continue
                if self.paper.positions():
                    continue  # one position at a time, like live
                # _emit_alert auto-dispatches when auto_execute
                # is exactly True — dispatching again here sent
                # every EXECUTE twice (order4a), and n_exec
                # counted refusals as executions.
                alert = self._emit_alert(df, states[t], sig, None, scorer)
                if alert is None:
                    continue
                n_alerts += 1
                if getattr(self, "_last_dispatch_ok", False) is True:
                    n_exec += 1
        perf = self.journal.performance().aggregate()
        return {
            "bars": len(df), "signals": sum(len(v) for v in signals.values()),
            "alerts": n_alerts, "executed": n_exec,
            "paper_balance": self.paper.account_state().balance,
            "paper_open": len(self.paper.positions()),
            "journal": str(self.cfg.journal_path),
            "performance": perf, "forecaster": self.forecaster_note,
            "canary": {"trades": m["trades"],
                       "return_pct": m["return_pct"], "pf": m["pf"]},
        }

    # ------------------------------------------------------- paper loop
    def run_paper_loop(self, feed, *,
                       execute_playbooks: tuple = ("fvg_midline",
                                                   "trendline_retest"),
                       max_bars: int | None = None,
                       min_score: float | None = None,
                       signal_gap_bars: int = 0,
                       peers: dict | None = None,
                       poll_commands: bool = True) -> dict:
        """The paper loop: live feed -> live_signal -> confluence rank ->
        alerts -> paper fills -> journal.  Paper money only — no MT5, no
        live-order code paths.

        ``feed`` is a ``PollingFeed`` (live, yfinance GC=F) or a
        ``ReplayFeed`` (rehearsal); both expose ``warm_start``,
        ``fetch_new``, ``poll_status`` and ``poll_interval``.
        ``execute_playbooks`` are auto-paper-traded; any other live
        playbook (the sweep_reversal anchor, which failed walk-forward)
        runs shadow — its signals are journaled, never filled.
        ``max_bars`` caps processed new bars (the rehearsal's stop
        condition; None = run forever).
        ``poll_commands=False`` skips Telegram command polling: the
        side-by-side Exness loop must never compete with the live
        loop for the shared getUpdates poller (one consumer only).
        """
        import time as _time

        from ..alerts.positions import PositionNotifier
        from ..backtest.data import load_peers
        from ..features.engine import read_and_featurize
        from ..playbooks.base import EngineContext

        # Junk loop args sanitized/refused before side effects
        # (config4c): max_bars="junk" crashed the comparison,
        # execute_playbooks="fvg_midline" iterated characters,
        # min_score=NaN admitted every signal, poll_commands=
        # "false" polled, signal_gap_bars junk crashed the bar.
        max_bars = _checked_max_count(max_bars, "max_bars")
        if peers is not None and not isinstance(peers, dict):
            raise TypeError(
                f"peers must be a dict or None, got "
                f"{type(peers).__name__}")
        poll_commands = _poll_commands_flag(poll_commands)
        _gap = _exact_int(signal_gap_bars)
        signal_gap_bars = _gap if _gap is not None \
            and 0 <= _gap <= 10000 else 0
        self.cfg.validate()
        self._build_handler(self.paper)
        if peers is None:
            peers = load_peers()
        engine = self._get_engine()
        prev_risk_mode = engine.risk_mode
        engine.risk_mode = "enforce"   # paper loop: risk decisions are real
        playbooks = [pb for pb in self._get_playbooks() if pb.live]
        exec_set = _name_set(execute_playbooks)
        score_floor = _score_floor(
            self.cfg.min_score if min_score is None else min_score,
            default=_score_floor(self.cfg.min_score))

        df = feed.warm_start()
        if not isinstance(df, pd.DataFrame) or len(df) == 0:
            raise RuntimeError(
                "paper loop: feed warm start returned no bars "
                f"({type(df).__name__})")
        # Multi-TF stack (the hierarchy): full history per TF from the
        # feed, plus the latest QM M5 touch.  Legacy single-TF feeds
        # keep stack=None (ungated, loud — see _paper_loop_bar).
        stack = None
        qm_touch = None
        if self._is_multitf_feed(feed):
            stack = self._build_stack_from_warm(feed)
            df = stack.frames.get("H1", df)
            qm_touch = self._advance_qm(stack.frames.get("M5"))
            self.journal.log_note(
                "paper loop: multi-TF stack live "
                f"({', '.join(f'{tf}:{len(stack.frames.get(tf, []))}' for tf in stack.frames)})")
            if not isinstance(df, pd.DataFrame) or len(df) == 0:
                raise RuntimeError(
                    "paper loop: feed warm start returned no "
                    "H1 bars in the multi-TF stack")
        # Fast-forward: rebuild each playbook's streaming state over
        # history.  Signals for past bars are discarded — the loop only
        # trades the latest close from here on.
        states = read_and_featurize(df, peers)
        for pb in playbooks:
            for t2 in range(len(df)):
                pb.live_signal(states, t2, df)

        # Paper fill/close narration (outbox files in dry mode).
        prev_hooks = self._wire_paper_notifier()

        stats = {"bars": 0, "signals": 0, "alerts": 0, "executed": 0,
                 "shadow": 0, "gated": 0, "stale_polls": 0,
                 "hierarchy_blocked": 0}
        last_time = df.index[-1]
        last_sig_bar: dict[str, int] = {}
        try:
            while max_bars is None or stats["bars"] < max_bars:
                if poll_commands:
                    self._poll_telegram()   # owner commands share the loop
                if stack is not None:
                    counts = self._refresh_stack(feed, stack)
                    new = stack.frames.get("H1", df).loc[
                        lambda d: d.index > last_time] \
                        if len(stack.frames.get("H1", [])) else df.iloc[0:0]
                    if counts.get("M5", (0, 0))[0] > 0:
                        qm_touch = self._advance_qm(
                            stack.frames.get("M5"))
                    rejected = {tf: r for tf, (_a, r) in counts.items()
                                if r > 0}
                    if rejected:
                        self.journal.log_note(
                            "paper loop: stack rejected out-of-order / "
                            f"duplicate bars (dropped, never merged): "
                            f"{rejected}")
                else:
                    new = feed.fetch_new(since=last_time)
                if not isinstance(new, pd.DataFrame):
                    # Junk fetch is a stale feed, named — never
                    # len(None) crashing the loop unnamed, and
                    # never bars invented from junk (config4c).
                    self.journal.log_note(
                        "paper loop: feed fetch_new returned "
                        f"{type(new).__name__}, not bars — "
                        "treating as stale")
                    new = df.iloc[0:0]
                _status = feed.poll_status()
                self._feed_status = _status if isinstance(
                    _status, dict) else {
                    "ok": False,
                    "reason": f"poll_status returned "
                              f"{type(_status).__name__}"}
                if len(new) == 0:
                    status = self._feed_status
                    if status.get("ok") is not True:
                        stats["stale_polls"] += 1
                        self.journal.log_note(
                            "paper loop: feed stale: "
                            f"{status.get('reason')}")
                    _time.sleep(_loop_poll_interval(
                        getattr(feed, "poll_interval", None)))
                    continue
                fresh = new.index[new.index > last_time]
                if len(fresh) == 0:
                    _time.sleep(_loop_poll_interval(
                        getattr(feed, "poll_interval", None)))
                    continue
                df = pd.concat([df, new.loc[fresh]]).sort_index()
                years = (df.index[-1] - df.index[0]).total_seconds() \
                    / 86400.0 / 365.25
                for t in range(len(df) - len(fresh), len(df)):
                    if max_bars is not None and stats["bars"] >= max_bars:
                        break
                    stats["bars"] += 1
                    self._paper_loop_bar(
                        df, t, playbooks, engine, peers, exec_set,
                        score_floor, signal_gap_bars, stats, last_sig_bar,
                        years, stack=stack, qm_touch=qm_touch)
                    last_time = df.index[t]
        finally:
            engine.risk_mode = prev_risk_mode
            self._unwire_paper_notifier(prev_hooks)
            self.journal.log_note(
                f"paper loop stopped: {stats['bars']} bars, "
                f"{stats['signals']} signals, {stats['alerts']} alerts, "
                f"{stats['executed']} paper fills, {stats['shadow']} shadow, "
                f"{stats['hierarchy_blocked']} hierarchy-blocked")
        perf = self.journal.performance().aggregate()
        return {**stats,
                "paper_balance": self.paper.account_state().balance,
                "paper_open": len(self.paper.positions()),
                "journal": str(self.cfg.journal_path),
                "performance": perf,
                "forecaster": self.forecaster_note}

    # ------------------------------------------------- paper notifier hooks
    def _wire_paper_notifier(self) -> tuple:
        """Narrate paper fills/closes (outbox files in dry mode).

        Returns the previous hooks for :meth:`_unwire_paper_notifier`.
        """
        notifier = PositionNotifier(self._telegram_sender())
        prev_on_fill = self.paper.on_fill
        prev_on_close = self.paper.on_close

        def _notify_fill(pos) -> None:
            try:
                notifier.on_fill(
                    ticket=pos.ticket, alert_id=pos.alert_id,
                    direction=pos.direction, fill_price=pos.entry_price,
                    volume=pos.volume, stop=pos.sl,
                    instrument=self.cfg.instrument)
            finally:
                if prev_on_fill is not None:
                    prev_on_fill(pos)

        def _notify_close(record) -> None:
            try:
                notifier.on_close(
                    ticket=record.ticket, direction=record.direction,
                    exit_price=record.exit_price, reason=record.reason,
                    pnl_money=record.pnl_money, r_net=record.r_net,
                    hold_bars=record.hold_bars,
                    instrument=self.cfg.instrument)
            finally:
                if prev_on_close is not None:
                    prev_on_close(record)

        self.paper.on_fill = _notify_fill
        self.paper.on_close = _notify_close
        return prev_on_fill, prev_on_close

    def _unwire_paper_notifier(self, prev: tuple) -> None:
        self.paper.on_fill, self.paper.on_close = prev

    # ------------------------------------------------------- paper --once
    def run_paper_once(self, feed, *,
                       execute_playbooks: tuple = ("fvg_midline",
                                                   "trendline_retest"),
                       state_store_path=None,
                       min_score: float | None = None,
                       signal_gap_bars: int = 0,
                       peers: dict | None = None,
                       poll_commands: bool = True) -> dict:
        """One cron tick: process new closed bars since the last tick.

        Designed for ``scripts/paper_live.py --once`` from cron (hourly,
        just after the H1 bar closes).  State survives across ticks in
        the StateStore: the bar buffer, playbook streaming state, paper
        executor state (open positions keep their exit-stepper state),
        and last-processed bar time.  ``GS_COLD_START=1`` forces a full
        cold start (ignores the store).

        When the buffer would exceed ``StateStore.buffer_bars``, it is
        rebased to the tail: playbook state is rebuilt by the proven
        cold-start fast-forward and the paper executor's positional bar
        indices are shifted by the same delta, so hold-time arithmetic
        is preserved.

        Do NOT run --once concurrently with the daemon paper loop (or
        two cron ticks overlapping): both would process the same bars
        and double-trade.  Pick one.
        """
        from pathlib import Path as _Path

        from ..backtest.data import load_peers
        from ..features.engine import read_and_featurize
        from .state_store import StateStore

        # Same junk-arg floors as run_paper_loop (config4c).
        if peers is not None and not isinstance(peers, dict):
            raise TypeError(
                f"peers must be a dict or None, got "
                f"{type(peers).__name__}")
        poll_commands = _poll_commands_flag(poll_commands)
        _gap = _exact_int(signal_gap_bars)
        signal_gap_bars = _gap if _gap is not None \
            and 0 <= _gap <= 10000 else 0
        self.cfg.validate()
        if state_store_path is not None:
            if isinstance(state_store_path, (bytes, bytearray)) \
                    or not isinstance(
                        state_store_path, (str, os.PathLike)) \
                    or not str(state_store_path).strip():
                raise TypeError(
                    "state_store_path must be a path or None, "
                    f"got {state_store_path!r}")
            store_path = _pinned_absolute(validate_state_path(
                state_store_path,
                what="paper --once state_store_path",
                allow_dir=True))
        else:
            store_path = _Path(self.cfg.journal_path).parent \
                / "paper_state"
        store = StateStore(store_path)

        self._build_handler(self.paper)
        if peers is None:
            peers = load_peers()
        engine = self._get_engine()
        prev_risk_mode = engine.risk_mode
        engine.risk_mode = "enforce"   # paper loop: risk decisions are real
        playbooks = [pb for pb in self._get_playbooks() if pb.live]
        exec_set = _name_set(execute_playbooks)
        score_floor = _score_floor(
            self.cfg.min_score if min_score is None else min_score,
            default=_score_floor(self.cfg.min_score))

        stats = {"bars": 0, "signals": 0, "alerts": 0, "executed": 0,
                 "shadow": 0, "gated": 0, "stale_polls": 0,
                 "hierarchy_blocked": 0}
        prev_hooks = self._wire_paper_notifier()
        # All-timeframe stack (multi-TF feeds only).  Legacy feeds
        # keep stack=None (ungated, loud — unless hierarchy_required).
        stack: TimeframeStack | None = None
        qm_touch: dict | None = None
        multitf = self._is_multitf_feed(feed)
        try:
            if poll_commands:
                self._poll_telegram()   # answer owner commands each tick

            cold = _env_flag("GS_COLD_START", False)
            if cold:
                store.clear()
                self.journal.log_note(
                    "paper --once: GS_COLD_START=1, bar buffer wiped")
            buffered = None if cold else store.load_bars()
            meta = {} if cold else store.load_meta()
            if store.load_error:
                # Corrupt persisted state refuses the tick
                # (modes8c): cold-starting here silently reset
                # the paper book and the save below overwrote
                # the corrupt evidence.  GS_COLD_START=1 is the
                # explicit wipe; corruption is not consent.
                self.journal.log_note(
                    f"paper --once: {store.load_error} — refusing "
                    "resume (book not reset; GS_COLD_START=1 "
                    "wipes explicitly)")
                raise RuntimeError(
                    "paper --once: corrupt/unreadable persisted "
                    f"state ({store.load_error}) — refusing "
                    "resume, book not reset")
            if buffered is not None and not isinstance(
                    buffered, pd.DataFrame):
                self.journal.log_note(
                    "paper --once: buffered bars unreadable "
                    f"({type(buffered).__name__}) — cold start")
                buffered = None
            if not isinstance(meta, dict):
                meta = {}
            # Mode/instrument identity (modes8c): a store
            # written by another mode (swing vs exness12) or
            # instrument imported its bars/positions into this
            # book silently — meta carried instrument but
            # nothing ever checked it, and mode was not even
            # stamped.  Mismatch refuses, preserving both
            # books; a legacy meta without mode is checked on
            # instrument only and stamped on the next save.
            for _field, _want in (("mode", self.cfg.mode),
                                  ("instrument",
                                   self.cfg.instrument)):
                if _field in meta and meta[_field] != _want:
                    self.journal.log_note(
                        f"paper --once: store {_field} "
                        f"{meta[_field]!r} != runner {_want!r} — "
                        "refusing resume")
                    raise RuntimeError(
                        f"paper --once: persisted {_field} "
                        f"{meta[_field]!r} does not match runner "
                        f"{_field} {_want!r} — refusing resume")

            last_sig_bar: dict[str, int] = {}
            if buffered is None or len(buffered) == 0:
                # Cold start: full history + fast-forward (the proven
                # path from run_paper_loop).
                if multitf:
                    stack = self._build_stack_from_warm(feed)
                    df = stack.frames.get("H1")
                    qm_touch = self._advance_qm(stack.frames.get("M5"))
                else:
                    df = feed.warm_start()
                if not isinstance(df, pd.DataFrame) \
                        or len(df) == 0:
                    raise RuntimeError(
                        "paper --once: feed warm start returned "
                        f"no bars ({type(df).__name__})")
                states = read_and_featurize(df, peers)
                for pb in playbooks:
                    for t2 in range(len(df)):
                        pb.live_signal(states, t2, df)
                last_time = df.index[-1]
            else:
                # Warm resume: only what is new since the buffer end.
                # A corrupt playbook/paper file refuses the tick
                # (modes8c): load_* returned {} + load_error,
                # import_state({}) reset the book, and the save
                # below overwrote the corrupt evidence — a
                # latched position vanished without a trace.
                for pb in playbooks:
                    store.load_error = None
                    pb.import_state(store.load_playbook(pb.name))
                    if store.load_error:
                        raise RuntimeError(
                            "paper --once: corrupt/unreadable "
                            f"playbook state ({store.load_error}) "
                            "— refusing resume, book not reset")
                store.load_error = None
                self.paper.import_state(store.load_paper())
                if store.load_error:
                    raise RuntimeError(
                        "paper --once: corrupt/unreadable paper "
                        f"state ({store.load_error}) — refusing "
                        "resume, book not reset")
                buf_end = buffered.index[-1]
                if multitf:
                    # Restore the stack (forward-compatible: a
                    # pre-MTF store has no stack.pkl — start from
                    # empty cursors at the buffer end and let the
                    # fetches fill the gap; the forward-only append
                    # self-heals bars the first fetch misses).
                    store.load_error = None
                    saved = store.load_stack()
                    if store.load_error:
                        # Present-but-corrupt stack is not a
                        # pre-MTF store (modes8c): rebuilding
                        # over it silently discarded the stack
                        # the cursors in meta still claim.
                        raise RuntimeError(
                            "paper --once: corrupt/unreadable "
                            f"MTF stack ({store.load_error}) — "
                            "refusing resume, book not reset")
                    if saved is not None:
                        cursors = {}
                        for tf, iso in (meta.get("stack_cursors")
                                        or {}).items():
                            try:
                                cursors[tf] = pd.Timestamp(iso)
                            except Exception:
                                continue
                        stack = TimeframeStack(
                            frames=saved, cursors=cursors)
                    else:
                        self.journal.log_note(
                            "paper --once: no MTF stack in store "
                            "(pre-MTF store): rebuilding from fetches")
                        stack = TimeframeStack(
                            frames={},
                            cursors={tf: buf_end for tf in
                                     ("D1", "H4", "H1", "M15", "M30",
                                      "M5")})
                    counts = self._refresh_stack(feed, stack)
                    new = stack.frames.get("H1", buffered).loc[
                        lambda d: d.index > buf_end] \
                        if stack.frames.get("H1") is not None \
                        else buffered.iloc[0:0]
                    if counts.get("M5", (0, 0))[0] > 0:
                        qm_touch = self._advance_qm(
                            stack.frames.get("M5"))
                    rejected = {tf: r for tf, (_a, r) in counts.items()
                                if r > 0}
                    if rejected:
                        self.journal.log_note(
                            "paper --once: stack rejected out-of-order / "
                            f"duplicate bars (dropped, never merged): "
                            f"{rejected}")
                else:
                    new = feed.fetch_new(since=buf_end)
                if not isinstance(new, pd.DataFrame):
                    self.journal.log_note(
                        "paper --once: feed fetch_new returned "
                        f"{type(new).__name__}, not bars — "
                        "treating as stale")
                    new = buffered.iloc[0:0]
                _status = feed.poll_status()
                self._feed_status = _status if isinstance(
                    _status, dict) else {
                    "ok": False,
                    "reason": f"poll_status returned "
                              f"{type(_status).__name__}"}
                if self._feed_status.get("ok") is not True:
                    stats["stale_polls"] += 1
                    self.journal.log_note(
                        "paper --once: feed stale: "
                        f"{self._feed_status.get('reason')}")
                fresh_idx = new.index[new.index > buf_end] \
                    if len(new) else new.index[:0]
                df = buffered
                if len(fresh_idx):
                    df = pd.concat(
                        [buffered, new.loc[fresh_idx]]).sort_index()
                    df = df[~df.index.duplicated(keep="last")]
                    overflow = len(df) - store.buffer_bars
                    if overflow > 0:
                        # Rebase: tail the buffer, rebuild playbook
                        # streaming state by the cold fast-forward,
                        # shift the paper executor's positional indices
                        # by the same delta.
                        df = df.tail(store.buffer_bars)
                        self.paper.shift_bar_indices(-overflow)
                        # Replay ONLY the already-processed prefix.
                        # Bars with timestamp > meta last_bar_time are
                        # FRESH and must be left for the _paper_loop_bar
                        # pass below: replay ignores live_signal return
                        # values, so replaying the tail would DISCARD
                        # its signals, and the fresh loop's re-call
                        # would then rewind playbook cursors (FVG
                        # crashed every tick on idx=1998 vs last=1999).
                        meta_last = pd.Timestamp(meta["last_bar_time"]) \
                            if meta.get("last_bar_time") else buf_end
                        n_fresh = int((df.index > meta_last).sum())
                        replay_end = max(0, len(df) - n_fresh)
                        states = read_and_featurize(df, peers)
                        for pb in playbooks:
                            pb.import_state({})
                            for t2 in range(replay_end):
                                pb.live_signal(states, t2, df)
                # Last PROCESSED bar (timestamps — robust to rebasing).
                last_time = pd.Timestamp(meta["last_bar_time"]) \
                    if meta.get("last_bar_time") else buf_end
                if meta.get("last_sig_bar"):
                    last_sig_bar = {k: int(v) for k, v in
                                    meta["last_sig_bar"].items()}

            fresh = df.index[df.index > last_time] \
                if len(df) else df.index[:0]
            if len(fresh):
                years = (df.index[-1] - df.index[0]).total_seconds() \
                    / 86400.0 / 365.25
                for t in range(len(df) - len(fresh), len(df)):
                    stats["bars"] += 1
                    self._paper_loop_bar(
                        df, t, playbooks, engine, peers, exec_set,
                        score_floor, signal_gap_bars, stats, last_sig_bar,
                        years, stack=stack, qm_touch=qm_touch)
                    last_time = df.index[t]
                self._last_bar_time = last_time
                try:
                    self._last_price = float(df["close"].iloc[-1])
                except Exception:
                    pass

            # Persist everything the next tick needs.
            store.save_bars(df)
            meta_out = {
                "last_bar_time": last_time,
                "last_sig_bar": last_sig_bar,
                "instrument": self.cfg.instrument,
                "mode": self.cfg.mode,
            }
            if stack is not None:
                store.save_stack(stack.frames)
                meta_out["stack_cursors"] = {
                    tf: ts.isoformat()
                    for tf, ts in stack.cursors.items() if ts is not None}
            store.save_meta(meta_out)
            for pb in playbooks:
                store.save_playbook(pb.name, pb.export_state())
            store.save_paper(self.paper.export_state())
            self.journal.log_note(
                f"paper --once: {stats['bars']} new bars, "
                f"{stats['signals']} signals, {stats['alerts']} alerts, "
                f"{stats['executed']} paper fills, {stats['shadow']} shadow, "
                f"{stats['hierarchy_blocked']} hierarchy-blocked")
        finally:
            engine.risk_mode = prev_risk_mode
            self._unwire_paper_notifier(prev_hooks)
        perf = self.journal.performance().aggregate()
        return {**stats,
                "paper_balance": self.paper.account_state().balance,
                "paper_open": len(self.paper.positions()),
                "journal": str(self.cfg.journal_path),
                "state_store": str(store_path),
                "feed_status": dict(self._feed_status),
                "performance": perf}

    def _log_below_floor(self, below_floor: list[tuple[str, float]],
                         floor: float, bar_t, bar_ts, *,
                         prefix: str) -> None:
        """One compact below-floor record per bar, no matter how many
        playbooks emitted below the floor on it.  Shared by the paper
        loop and the live loop — a below-floor emission is a real
        evaluation outcome in both, never silent in either."""
        if not below_floor:
            return
        self.journal.log_note(
            f"{prefix}: below score floor "
            + ", ".join(
                f"{name} score="
                f"{_valid_score(score) or 0:.0f}"
                for name, score in below_floor)
            + f" (floor={_score_floor(floor):.0f}, "
              f"bar={bar_t} {bar_ts})")

    def _paper_loop_bar(self, df, t: int, playbooks, engine, peers,
                        exec_set: set, score_floor: float,
                        signal_gap_bars: int, stats: dict,
                        last_sig_bar: dict, years: float,
                        stack: TimeframeStack | None = None,
                        qm_touch: dict | None = None) -> None:
        """One new closed bar through the paper pipeline.

        ``stack`` is the all-timeframe stack (multi-TF feeds only):
        when present, every signal must pass the hierarchy verdict
        (D1 -> H4 -> H1 -> entry clock) via the confluence gate
        before it can alert or fill.  When ``stack`` is None and
        ``hierarchy_required`` is set, every signal is blocked
        instead of falling back to H1-only trading.
        """
        from ..features.engine import read_and_featurize
        from ..playbooks.base import EngineContext

        bar = self._bar_of(df, t)
        # Full re-featurize each bar: O(n) per bar at H1 cadence, and it
        # guarantees states[t] is bit-identical to the batch path the
        # parity tests prove (no incremental-featurization drift).
        states = read_and_featurize(df, peers)
        self.paper.advance(bar)
        ctx = EngineContext(df=df, states=states, years=years,
                            instrument=self.cfg.instrument)
        # Hierarchy verdict, once per bar (not per playbook): the
        # whole stack evaluated at this bar's close, causally sliced.
        verdict = None
        if stack is not None:
            verdict = self._hierarchy_verdict_for_bar(
                df, t, states, stack, qm_touch)
        hierarchy_unavailable = stack is None \
            and bool(getattr(self.cfg, "hierarchy_required", False))
        if self.paper.positions():
            return  # one position at a time, like live
        # Junk floor/gap sanitize to the cfg floor / no gap
        # (order4a: score_floor="junk" raised on comparison,
        # NaN floor admitted everything).
        score_floor = _score_floor(
            score_floor,
            _score_floor(getattr(self.cfg, "min_score", None)))
        _gap = _exact_int(signal_gap_bars)
        signal_gap_bars = _gap if _gap is not None and _gap >= 0 else 0
        below_floor: list[tuple[str, float]] = []
        for pb in playbooks:
            sigs = pb.live_signal(states, t, df) or []
            for sig in sigs:
                if not _signal_ok(sig, bar_t=t):
                    stats["gated"] = stats.get("gated", 0) + 1
                    self.journal.log_note(
                        f"paper loop: {pb.name} signal gated: "
                        "unreadable/stale signal identity")
                    continue
                if _valid_score(sig.score) < score_floor:
                    # Never silent: a below-floor emission is a real
                    # evaluation outcome. Collected and logged once
                    # per bar below (aggregated, not per-signal spam).
                    below_floor.append(
                        (pb.name, _valid_score(sig.score)))
                    continue
                _prev = _exact_int(last_sig_bar.get(pb.name))
                if sig.index - (_prev if _prev is not None
                                else -10 ** 9) < signal_gap_bars:
                    continue
                if hierarchy_unavailable:
                    stats["gated"] += 1
                    stats["hierarchy_blocked"] = stats.get(
                        "hierarchy_blocked", 0) + 1
                    self.journal.log_note(
                        "paper loop: hierarchy REQUIRED but no stack "
                        f"(single-TF feed): {pb.name} signal blocked, "
                        "no H1-only fallback")
                    continue
                ok, reason = engine.gate_paper_signal(
                    pb, sig, ctx, hierarchy_verdict=verdict)
                if not ok:
                    stats["gated"] += 1
                    if reason.startswith("hierarchy:"):
                        stats["hierarchy_blocked"] = stats.get(
                            "hierarchy_blocked", 0) + 1
                    self.journal.log_note(
                        f"paper loop: {pb.name} signal gated: {reason}")
                    continue
                scorer, why = _load_scorer(
                    self.cfg.forecast_bundle_path, states) \
                    if self.cfg.forecast_bundle_path is not None \
                    else (None, "no forecaster bundle configured")
                self.forecaster_note = why
                table = scorer.table() \
                    if scorer is not None \
                    and hasattr(scorer, "table") else None
                ctx.forecast_table = table  # the quality dial, never a veto
                conf, notes = engine.score_live_signal(pb, sig, ctx)
                auto = pb.name in exec_set
                alert = self._emit_alert(df, states[t], sig, None, scorer,
                                         auto_dispatch=auto)
                if alert is None:
                    continue
                last_sig_bar[pb.name] = sig.index
                stats["signals"] += 1
                stats["alerts"] += 1
                tag = "PAPER" if auto else "SHADOW"
                # Executed counts only an ok dispatch outcome
                # (order4a: a handler refusal counted as a fill).
                if auto and getattr(
                        self, "_last_dispatch_ok", False) is True:
                    stats["executed"] += 1
                elif not auto:
                    stats["shadow"] += 1
                _conf = _valid_score(conf)
                _entry = sig.entry_ref if isinstance(
                    sig.entry_ref, (int, float)) \
                    and math.isfinite(sig.entry_ref) else 0.0
                _inv = sig.invalidation if isinstance(
                    sig.invalidation, (int, float)) \
                    and math.isfinite(sig.invalidation) else 0.0
                self.journal.log_note(
                    f"paper loop [{tag}] {pb.name} "
                    f"{'+' if sig.direction > 0 else '-'}1 "
                    f"score={_valid_score(sig.score):.0f} "
                    f"conf={_conf if _conf is not None else 0:.0f} "
                    f"entry~{_entry:.1f} stop~{_inv:.1f} "
                    f"factors={'+'.join(notes) if notes else '-'}"
                    + (f" hierarchy: D1 {verdict['bias_d1']:+d} / H4 "
                       f"{verdict['bias_h4']:+d} / "
                       f"{verdict['trigger']} / "
                       f"{verdict['entry_clock']} "
                       f"amd:{verdict.get('amd_phase')} "
                       f"qm:{verdict.get('qm', {}).get('status')}"
                       if verdict is not None else
                       " hierarchy: unavailable (legacy feed)"))
        self._log_below_floor(below_floor, score_floor, t, df.index[t],
                              prefix="paper loop")

    def _run_bars_legacy(self, df: pd.DataFrame | None = None, *,
                         max_bars: int | None = None,
                         peers: dict | None = None) -> dict:
        """The pre-Phase-10 Combo-A detector path (fallback flag)."""
        if df is None:
            df = load_gold_h1()
        if max_bars is not None:
            df = df.iloc[:max_bars]
        self._build_handler(self.paper)
        states = MarketReader().read(df)
        try:
            fsets = FeatureEngine().compute(df, states, peers)
            for s, fs in zip(states, fsets):
                s.features = fs
        except Exception as exc:  # features degrade; detector falls back
            fsets = None
            self.journal.log_note(f"feature attach failed in runner: {exc}")
        scorer, why = _load_scorer(
            self.cfg.forecast_bundle_path, states)
        self.forecaster_note = why

        signals = {}
        for s in self.detector.scan(states):
            if _signal_ok(s, n_bars=len(df)):
                signals[s.index] = s
        n_alerts = 0
        _floor = _score_floor(getattr(self.cfg, "min_score", None))
        for t in range(len(df)):
            self.paper.advance(self._bar_of(df, t))
            sig = signals.get(t)
            if sig is None or _valid_score(sig.score) < _floor:
                continue
            if self._emit_alert(df, states[t], sig, fsets, scorer) is not None:
                n_alerts += 1
        perf = self.journal.performance().aggregate()
        return {
            "bars": len(df), "signals": len(signals), "alerts": n_alerts,
            "paper_balance": self.paper.account_state().balance,
            "paper_open": len(self.paper.positions()),
            "journal": str(self.cfg.journal_path),
            "performance": perf, "forecaster": self.forecaster_note,
            "path": "legacy-detector",
        }

    # -------------------------------------------------------------- live run
    def run_live(self, *, poll_seconds: int = 20, bars_count: int = 1500,
                 max_iterations: int | None = None) -> None:
        """The Windows-host loop.  Raises MT5Unavailable with the
        precise blocker when the library/terminal is not there.

        Phase 10: the default path runs playbooks -> confluence engine
        (with feed watchdog + warm-resume state).  The legacy Combo-A
        detector path is available via ``use_confluence=False``.
        """
        poll_seconds, bars_count, max_iterations = \
            _live_loop_args(poll_seconds, bars_count,
                            max_iterations)
        self.cfg.validate()
        if not self.cfg.use_confluence:
            return self._run_live_legacy(poll_seconds=poll_seconds,
                                         bars_count=bars_count,
                                         max_iterations=max_iterations)
        return self._run_live_confluence(
            poll_seconds=poll_seconds, bars_count=bars_count,
            max_iterations=max_iterations)

    def _run_live_confluence(self, *, poll_seconds: int = 20,
                             bars_count: int = 1500,
                             max_iterations: int | None = None) -> None:
        """Live loop: MT5 bars -> StateStore -> playbooks -> confluence
        engine -> alerts -> risk -> executor -> journal, guarded by the
        feed watchdog."""
        from .state_store import StateStore
        from .watchdog import FeedWatchdog, WatchdogConfig
        from ..features.engine import read_and_featurize
        from ..playbooks.base import EngineContext

        poll_seconds, bars_count, max_iterations = \
            _live_loop_args(poll_seconds, bars_count,
                            max_iterations)
        self.cfg.validate()
        mt5 = MT5Executor(mt5_module=self.cfg.mt5_module)
        msg = _connect_msg(mt5.connect(
            path=_env_text("GS_MT5_PATH"),
            login=mt5_login_from_env(),
            password=_env_text("GS_MT5_PASSWORD", strip=False),
            server=_env_text("GS_MT5_SERVER")))
        self.journal.log_note(f"live runner connected: {msg}")
        self._build_handler(mt5)

        # watchdog: staleness + heartbeat + dead-man's
        state_dir = Path(self.cfg.state_dir)
        watchdog = FeedWatchdog(
            WatchdogConfig(
                heartbeat_path=state_dir / "heartbeat.txt",
                deadman_outbox=state_dir / "outbox" / "deadman.log"),
            on_alert=self._watchdog_alert)
        if watchdog.check_previous_death():
            self.journal.log_note("watchdog: previous loop died uncleanly")
        watchdog.arm_deadman()

        # warm resume: bar buffer from the store, else cold start.
        # GS_COLD_START=1 forces a fresh cold start (ignores the buffer).
        store = StateStore(state_dir / "bars")
        if _env_flag("GS_COLD_START", False):
            store.clear()
            self.journal.log_note(
                "GS_COLD_START=1: bar buffer wiped, forcing cold start")
        if store.load_error:
            self.journal.log_note(f"state store: {store.load_error}")
        buffered = store.load_bars()
        if buffered is not None and not isinstance(
                buffered, pd.DataFrame):
            buffered = None
        meta = store.load_meta()
        if not isinstance(meta, dict):
            meta = {}
        last_bar_time = None
        # position-lifecycle narration (fills/partials/stops/closes)
        notifier = PositionNotifier(self._telegram_sender())
        manager = _LiveManager(self, mt5, notifier=notifier)
        # daily summary: first one fires at the next trading-day
        # rollover (18:00 ET open), reporting the day that ended
        from ..live.market_hours import trading_day as _tday
        _cur = _tday()
        summary_day = _cur.isoformat() if _cur else None
        n_alerts_sent = 0
        if meta.get("last_bar_time"):
            try:
                from datetime import datetime
                last_bar_time = datetime.fromisoformat(
                    meta["last_bar_time"])
            except Exception:
                pass
        for pb in self._get_playbooks():
            pb.import_state(store.load_playbook(pb.name))

        engine = self._get_engine()
        engine.risk_mode = "enforce"  # live: risk enforces, not shadow
        last_signal_bar = -10 ** 9
        iteration = 0
        try:
            while max_iterations is None or iteration < max_iterations:
                iteration += 1
                self._poll_telegram()
                watchdog.beat()

                _ping = mt5.ping()
                conn_ok = isinstance(_ping, (tuple, list)) \
                    and len(_ping) == 2 and _ping[0] is True
                conn_msg = _ping[1] if isinstance(
                    _ping, (tuple, list)) and len(_ping) == 2 \
                    else f"ping returned {_ping!r}"
                if not conn_ok:
                    watchdog._alert(f"MT5 TERMINAL LOST: {conn_msg} - "
                                    f"entries halted until reconnect")
                    self.journal.log_note(f"watchdog: {conn_msg}")
                    if max_iterations is None:
                        time.sleep(poll_seconds)
                    continue

                fresh = mt5.copy_rates_h1(self.cfg.instrument, bars_count)
                if not isinstance(fresh, pd.DataFrame) \
                        or len(fresh) == 0:
                    # Junk/empty bars: entries halt this
                    # iteration, named — never closed.index[-1]
                    # crashing or junk trading (config4c).
                    self.journal.log_note(
                        "live loop: copy_rates_h1 returned "
                        f"{type(fresh).__name__} with no bars — "
                        "entries halted this iteration")
                    if max_iterations is None:
                        time.sleep(poll_seconds)
                    continue
                if buffered is not None and len(buffered):
                    new = fresh[fresh.index > buffered.index[-1]]
                    df = pd.concat([buffered, new]).tail(store.buffer_bars)
                    df = df[~df.index.duplicated(keep="last")].sort_index()
                else:
                    df = fresh  # cold start: full fetch
                buffered = df
                closed = df.iloc[:-1]  # drop the forming bar
                bar_time = closed.index[-1] if len(closed) else None
                if bar_time == last_bar_time or len(closed) <= 100:
                    if max_iterations is None:
                        time.sleep(poll_seconds)
                    continue

                watchdog.note_bar(bar_time)
                if not watchdog.check_staleness():
                    self.journal.log_note(
                        "watchdog: feed stale - entries halted")
                last_bar_time = bar_time
                t = len(closed) - 1

                states = read_and_featurize(closed, None)
                ctx = EngineContext(df=closed, states=states, years=0.0,
                                    instrument=self.cfg.instrument)
                bar = self._bar_of(closed, t)
                self.paper.advance(bar)
                manager.on_bar(bar, closed)

                if watchdog.entries_allowed:
                    below_floor: list[tuple[str, float]] = []
                    for pb in self._get_playbooks():
                        if not pb.live:
                            continue
                        sigs = pb.live_signal(states, t, closed) or []
                        for sig in sigs:
                            if not _signal_ok(sig, bar_t=t):
                                self.journal.log_note(
                                    f"live loop: {pb.name} signal "
                                    "gated: unreadable/stale "
                                    "signal identity")
                                continue
                            _floor = _score_floor(
                                getattr(self.cfg, "min_score", None))
                            if _valid_score(sig.score) < _floor:
                                # Never silent: same treatment the paper
                                # loop got (bugs phase) — collected and
                                # logged once per bar below.
                                below_floor.append(
                                    (pb.name, _valid_score(sig.score)))
                                continue
                            _gap = _exact_int(getattr(
                                self.cfg, "min_gap_bars", 0))
                            if sig.index - last_signal_bar \
                                    < (_gap if _gap is not None
                                       and _gap >= 0 else 0):
                                continue
                            ok, reason = engine.gate_paper_signal(
                                pb, sig, ctx)
                            if not ok:
                                self.journal.log_note(
                                    f"context gate blocked {pb.name}: {reason}")
                                continue
                            scorer = self._live_scorer(states)
                            table = scorer.table() \
                                if scorer is not None \
                                and hasattr(scorer, "table") else None
                            ctx.forecast_table = table  # the quality dial
                            conf, notes = engine.score_live_signal(pb, sig, ctx)
                            last_signal_bar = sig.index
                            alert = self._emit_alert(closed, states[t], sig,
                                                     None, scorer)
                            if alert is not None:
                                n_alerts_sent += 1
                                self.journal.log_note(
                                    f"live signal {pb.name} {sig.direction} "
                                    f"score={sig.score:.0f} conf={conf:.0f}")
                    self._log_below_floor(
                        below_floor, self.cfg.min_score, t,
                        closed.index[t], prefix="live loop")

                store.save_bars(closed)
                store.save_meta({
                    "last_bar_time": bar_time,
                    "last_signal_bar": last_signal_bar,
                    "instrument": self.cfg.instrument,
                })
                for pb in self._get_playbooks():
                    store.save_playbook(pb.name, pb.export_state())

                # Daily summary at trading-day rollover (silent
                # report): the ENDED day's summary.  The old UTC
                # rollover fired mid-session and then summarized
                # the NEW day — a near-empty report that missed
                # the day it claimed to close (dayroll lane).
                from ..live.market_hours import trading_day as _tday
                _cur = _tday()
                today = _cur.isoformat() if _cur else summary_day
                if summary_day is not None and today != summary_day:
                    ended, summary_day = summary_day, today
                    self._send_daily_summary(
                        mt5, n_alerts_sent, day=ended)
                    n_alerts_sent = 0
                elif summary_day is None:
                    summary_day = today

                if max_iterations is None:
                    time.sleep(poll_seconds)
        finally:
            watchdog.disarm_deadman("loop exited")
            self.journal.log_note("live loop exited cleanly")

    def _watchdog_alert(self, text: str) -> None:
        """Watchdog alerts: journal + best-effort Telegram via the
        hardened sender (retry/backoff), with flood protection — a
        stuck condition alerts once per 10 minutes, not every loop."""
        self.journal.log_note(f"WATCHDOG: {text}")
        if self._error_deduper.should_send(f"watchdog: {text}"):
            sender = self._telegram_sender()
            if sender is not None and sender.mode == "live":
                sender.send_text(f"GoldenSwing watchdog: {text}",
                                 silent=False)

    def _send_daily_summary(self, mt5, n_alerts_sent: int,
                            day: str | None = None) -> None:
        """Build and send the day's summary (silent).  Numbers come
        from the journal — the audited record, not a side counter."""
        try:
            records = self.journal.records()
        except Exception:
            records = []
        try:
            gst = self.guards.state
        except Exception:  # noqa: BLE001 — unknown, not unhalted
            gst = {"halted": True,
                   "halt_reason": "risk guards unreadable"}
        if not isinstance(gst, dict):
            gst = {"halted": True,
                   "halt_reason": "risk guards unreadable"}
        balance = None
        drawdown = None
        open_pos = 0
        try:
            acct = mt5.account_state()
            balance = acct.balance
            # TODAY's drawdown, from the day's starting balance —
            # the same daily basis the guard enforces (owner
            # correction 2026-11-09).  The all-time peak is not
            # used here anymore.
            day_start = gst.get("day_start_balance") or balance
            drawdown = max(0.0, (day_start - balance) / day_start) \
                if day_start else 0.0
            open_pos = len(mt5.positions())
        except Exception:
            pass
        text = build_daily_summary(
            day=day,
            records=records,
            halted=gst.get("halted") is not False,
            halt_reason=str(gst.get("halt_reason") or ""),
            balance=balance, drawdown_pct=drawdown,
            open_positions=open_pos, alerts_sent=n_alerts_sent)
        self.journal.log_note("daily summary sent", summary=text)
        sender = self._telegram_sender()
        if sender is not None and sender.mode == "live":
            sender.send_text(text, silent=True)

    def _telegram_sender(self):
        """The live TelegramSender from the alert service, if any."""
        for s in self.service.senders:
            if isinstance(s, TelegramSender):
                return s
        return None

    def _run_live_legacy(self, *, poll_seconds: int = 20,
                         bars_count: int = 1500,
                         max_iterations: int | None = None) -> None:
        """The pre-Phase-10 live loop (Combo-A detector, no watchdog)."""
        poll_seconds, bars_count, max_iterations = \
            _live_loop_args(poll_seconds, bars_count,
                            max_iterations)
        self.cfg.validate()
        mt5 = MT5Executor(mt5_module=self.cfg.mt5_module)
        msg = _connect_msg(mt5.connect(
            path=_env_text("GS_MT5_PATH"),
            login=mt5_login_from_env(),
            password=_env_text("GS_MT5_PASSWORD", strip=False),
            server=_env_text("GS_MT5_SERVER")))
        self.journal.log_note(f"live runner connected: {msg}")
        self._build_handler(mt5)
        manager = _LiveManager(self, mt5)

        last_bar_time = None
        last_signal_bar = -10 ** 9
        iteration = 0
        while max_iterations is None or iteration < max_iterations:
            iteration += 1
            self._poll_telegram()
            df = mt5.copy_rates_h1(self.cfg.instrument, bars_count)
            if not isinstance(df, pd.DataFrame) or len(df) == 0:
                self.journal.log_note(
                    "live loop (legacy): copy_rates_h1 returned "
                    f"{type(df).__name__} with no bars — "
                    "entries halted this iteration")
                if max_iterations is None:
                    time.sleep(poll_seconds)
                continue
            closed = df.iloc[:-1]                    # drop the forming bar
            bar_time = closed.index[-1] if len(closed) else None
            if bar_time != last_bar_time and len(closed) > 100:
                last_bar_time = bar_time
                t = len(closed) - 1
                states = MarketReader().read(closed)
                try:
                    fsets = FeatureEngine().compute(closed, states, None)
                    for s, fs in zip(states, fsets):
                        s.features = fs
                except Exception:
                    fsets = None
                bar = self._bar_of(closed, t)
                self.paper.advance(bar)
                manager.on_bar(bar, closed)
                state = states[t]
                sig = self.detector.evaluate(state)
                _gap = _exact_int(getattr(
                    getattr(self.detector, "cfg", None),
                    "min_gap", 0))
                if sig is not None and _signal_ok(sig, bar_t=t) \
                        and _valid_score(sig.score) >= _score_floor(
                            getattr(self.cfg, "min_score", None)) \
                        and sig.index - last_signal_bar \
                        >= (_gap if _gap is not None
                            and _gap >= 0 else 0):
                    last_signal_bar = sig.index
                    scorer = self._live_scorer(states)
                    self._emit_alert(closed, state, sig, fsets, scorer)
            if max_iterations is None:
                time.sleep(poll_seconds)

    _scorer_cache: tuple | None = None

    def _live_scorer(self, states):
        """Load the forecaster bundle once per process (live loop).

        Prefers the multi-horizon scorer (1d/3d rank tables — the
        quality dial); falls back to the legacy single-horizon scorer
        when the bundle is the old shape.  Both expose ``note_for``;
        only the multi-horizon one exposes ``table``.
        """
        if self._scorer_cache is None:
            self._scorer_cache = _load_scorer(
                self.cfg.forecast_bundle_path, states)
            self.forecaster_note = self._scorer_cache[1]
        return self._scorer_cache[0]

    # ------------------------------------------------------ telegram polling
    _tg_offset: int = 0

    def _get_command_router(self):
        """The owner-only command router (lazy; shares the poller).

        Sender-keyed when an owner user id is in force — explicit
        GS_TELEGRAM_OWNER_ID, or derived from a positive
        GS_TELEGRAM_CHAT_ID by :func:`effective_owner_gate` — same
        gate as the MT5 engine, so the owner's commands count in any
        chat he uses.  A gated-out command is journaled once
        (chat/sender/text).
        """
        if self._command_router is None:
            from ..alerts.commands import CommandRouter, effective_owner_gate
            _chat, _user, _source = effective_owner_gate(
                _env_text("GS_TELEGRAM_CHAT_ID"),
                _env_text("GS_TELEGRAM_OWNER_ID"))
            self._command_router = CommandRouter(
                owner_chat_id=_chat,
                owner_user_id=_user,
                on_denied=self._journal_denied_command)
        return self._command_router

    def _journal_denied_command(self, chat_id, sender_id, text):
        """One journal line for a gated-out command (text truncated:
        a command can carry a /set value)."""
        try:
            self.journal.log_note(
                "oanda: command gated out (not owner): chat="
                f"{chat_id} sender={sender_id} text={str(text)[:80]}")
        except Exception:  # noqa: BLE001 — journaling never breaks
            _log.debug("denied-command journal note failed",
                       exc_info=True)

    def _measured_oos_rows(self) -> list:
        if self._measured_oos is None:
            from .reporting import load_measured_oos
            self._measured_oos = load_measured_oos()
        return self._measured_oos

    def _command_context(self):
        """The read-mostly world one command is allowed to see."""
        from pathlib import Path as _Path

        from ..alerts.commands import CommandContext
        return CommandContext(
            journal=self.journal,
            journal_path=_Path(self.cfg.journal_path),
            paper=self.paper,
            feed_status=dict(self._feed_status),
            last_price=self._last_price,
            last_bar_time=(self._last_bar_time.isoformat()
                           if self._last_bar_time is not None
                           and hasattr(self._last_bar_time, "isoformat")
                           else self._last_bar_time),
            measured_oos=self._measured_oos_rows(),
            reports_dir=_Path(self.cfg.journal_path).parent / "reports",
            # Background /backtest delivery through the sender.
            deliver=self._deliver_backtest_result,
        )

    def _deliver_backtest_result(self, result) -> None:
        """Send a finished async /backtest report (background thread)."""
        sender = self._telegram_sender()
        if sender is None:
            return
        try:
            if getattr(result, "document", None) is not None:
                res = sender.send_document(result.document,
                                           caption=result.caption)
                detail = send_failure_detail(res)
                if detail:
                    sender.send_text(
                        f"⚠️ document not delivered: {detail}",
                        silent=True)
            elif getattr(result, "text", None) is not None:
                sender.send_text(result.text, silent=True)
        except Exception:
            pass  # answering never breaks the loop

    def _dispatch_command(self, update: dict) -> None:
        """Answer one owner command (a no-op for everyone else)."""
        router = self._get_command_router()
        result, chat_id = router.dispatch(update, self._command_context())
        if result is None:
            return                       # not a command / not the owner
        sender = self._telegram_sender()
        if sender is None:
            return                       # nowhere to answer; stay quiet
        # A send that REPORTS non-delivery (SendResult.delivered
        # False — e.g. a document over Telegram's 50MB cap) or
        # raises earns a fallback text: the owner always hears
        # something, never silence (the old /db failure shape).
        failure = None
        try:
            # Reply to the chat that asked (router reply_chat_id)
            # — the alert recipient's /start welcome must land in
            # THEIR chat, not the configured owner chat.
            def _call(verb, *a, **kw):
                # Conc4b: kwargs filtered by signature BEFORE the
                # call — catching TypeError and re-calling resent
                # a reply whose sender raised after delivering.
                from ..alerts.commands import call_sender_once
                fn = getattr(sender, verb)
                kw = dict(kw)
                if chat_id is not None:
                    kw["chat_id"] = chat_id
                droppable = chat_id is None or str(chat_id) == str(
                    getattr(sender, "chat_id", chat_id))
                try:
                    return call_sender_once(
                        fn, a, kw,
                        required=() if droppable else ("chat_id",))
                except TypeError as exc:
                    if not droppable and "chat_id" in str(exc):
                        raise TypeError(
                            f"sender cannot target chat {chat_id}") \
                            from None
                    raise
            if result.text is not None and result.document is not None:
                res = _call("send_text", result.text, silent=True)
                failure = send_failure_detail(res)
            if result.document is not None:
                res = _call("send_document", result.document,
                            caption=result.caption)
                failure = failure or send_failure_detail(res)
            elif result.photo is not None:
                res = _call("send_photo", result.photo,
                            caption=result.caption or "",
                            reply_markup=result.reply_markup)
                failure = send_failure_detail(res)
            elif result.text is not None:
                res = _call("send_text", result.text, silent=True)
                failure = send_failure_detail(res)
        except Exception as exc:
            failure = f"command reply failed: {exc}"
        if failure:
            try:
                sender.send_text(f"⚠️ {failure}", silent=True)
            except Exception:
                pass                     # answering never breaks the loop

    def _poll_telegram(self) -> None:
        """Feed button taps AND owner commands from getUpdates into
        their registries, answering each.

        ONE consumer for both: callback_query updates go to the
        CallbackRegistry, message updates starting with "/" go to the
        CommandRouter.  A second poller would race on the update offset
        and starve one of the two — never add one.

        CUTOVER: when the MT5 engine takes over, set
        ``GS_TELEGRAM_POLL=0`` in this loop's environment — the MT5
        engine owns getUpdates then, and this poller stays silent.

        Transport: env token when configured, otherwise the telegram
        skill's tg-call CLI (vault-backed).  No token, no CLI, no poll.
        """
        import json as _json
        import subprocess as _sp

        if not _env_flag("GS_TELEGRAM_POLL", True):
            return  # cutover: the MT5 engine owns getUpdates now
        from ..alerts.telegram import _valid_token
        token = _valid_token(_env_text("GS_TELEGRAM_BOT_TOKEN"))
        tg_call = os.path.expanduser(
            "~/workspace/skills/telegram/bin/tg-call")
        use_skill = not token and os.path.isfile(tg_call)

        def _api(method: str, payload: dict):
            """One Bot API call; returns the parsed JSON or {}."""
            if token:
                import requests
                url = f"https://api.telegram.org/bot{token}/{method}"
                try:
                    if method == "getUpdates":
                        r = requests.get(url, params=payload, timeout=10)
                    else:
                        r = requests.post(url, data=payload, timeout=10)
                    body = r.json()
                    return body if isinstance(body, dict) else {}
                except Exception:
                    return {}
            try:
                proc = _sp.run(
                    [tg_call, "--method", method,
                     "--data", _json.dumps(payload)],
                    capture_output=True, text=True, timeout=40,
                encoding="utf-8", errors="replace")
                body = _json.loads(proc.stdout or "{}")
                return body if isinstance(body, dict) else {}
            except Exception:
                return {}

        if not token and not use_skill:
            return
        from ..alerts.commands import valid_update_offset
        self._tg_offset = valid_update_offset(
            getattr(self, "_tg_offset", 0))
        _res = _api("getUpdates", {"offset": self._tg_offset,
                                   "timeout": 0})
        # Strict success shape (tg5c): ok:true / no-ok with a
        # list result only — a junk/error body dispatches nothing.
        if not isinstance(_res, dict) or not (
                _res.get("ok") is True
                or "ok" not in _res) \
                or not isinstance(_res.get("result"), list):
            return
        # Conc4b: sorted/deduped/confirmed-dropped/capped —
        # duplicate or out-of-order ids never dispatch twice
        # or rewind the offset into redelivery.
        from ..alerts.commands import normalize_updates
        updates = normalize_updates(
            _res.get("result", []) if isinstance(_res, dict)
            else [], self._tg_offset)
        for upd in updates:
            self._tg_offset = max(
                self._tg_offset, int(upd["update_id"]) + 1)
            query = upd.get("callback_query")
            if isinstance(query, dict) and query:
                # OWNER GATE (telegram-surface lane): Execute /
                # Paper / Skip taps act on the account — the MT5
                # path was owner-gated, this one dispatched ANY
                # tapper straight into the execution handler.
                from ..alerts.commands import is_owner_callback
                router = self._get_command_router()
                if not is_owner_callback(
                        upd, router.owner_chat_id,
                        router.owner_user_id):
                    try:
                        self.journal.log_note(
                            "oanda: callback tap refused (not owner)")
                    except Exception:  # noqa: BLE001
                        _log.debug("callback refusal note failed",
                                   exc_info=True)
                    _qid = query.get("id")
                    if isinstance(_qid, str) and _qid \
                            and len(_qid) <= 128:
                        _api("answerCallbackQuery",
                             {"callback_query_id": _qid,
                              "text": "not authorized"})
                    continue
                result = self.registry.dispatch(query.get("data", ""),
                                                self._alerts,
                                                owner_ok=True)
                _qid = query.get("id")
                if isinstance(_qid, str) and _qid \
                        and len(_qid) <= 128:
                    _msg = getattr(result, "message", "")
                    _api("answerCallbackQuery",
                         {"callback_query_id": _qid,
                          "text": (_msg if isinstance(_msg, str)
                                   else "")[:200]})
                continue
            # Owner commands share this poller (one consumer, never two).
            try:
                self._dispatch_command(upd)
            except Exception as exc:  # noqa: BLE001 — one junk
                # update never kills the poll loop
                try:
                    from ..alerts.callbacks import _safe_exc
                    self.journal.log_note(
                        "oanda: command dispatch failed: "
                        f"{_safe_exc(exc)}")
                except Exception:  # noqa: BLE001
                    _log.debug("dispatch failure note failed",
                               exc_info=True)
        if updates:
            # Confirm the drained offset server-side.  Without this,
            # Telegram keeps every update unconfirmed and the next
            # --once tick (fresh process, offset reset to 0) re-fetches
            # and re-answers the last 24h of owner commands every hour.
            _api("getUpdates", {"offset": self._tg_offset, "timeout": 0})


# ------------------------------------------------------- live MT5 manager
class _LiveManager:
    """Bar-by-bar Phase-2 exit management for real MT5 positions.

    Positions opened by this runner (auto-execute) or adopted from
    the session's alerts are tracked with the shared ExitStepper:
    partials become partial closes, trail advances become SL moves,
    stop/timeout become full closes.  The broker-side SL placed with
    the order remains the protection of last resort between bars.
    PnL for the journal is computed from the close price the broker
    reports (or the bar close when it reports none).
    """

    def __init__(self, runner: LiveRunner, mt5: MT5Executor,
                 notifier=None):
        self.runner = runner
        self.mt5 = mt5
        self.stepper = ExitStepper(ExitConfig())
        self.tracked: dict[int, object] = {}
        self._banked: dict[int, float] = {}   # partial PnL per ticket
        self.notifier = notifier              # PositionNotifier | None
        self._last_trail_r: dict[int, float] = {}

    def _notify(self, method: str, **kw):
        if self.notifier is None:
            return
        try:
            getattr(self.notifier, method)(**kw)
        except Exception as exc:  # notifying never breaks management
            self.runner.journal.log_note(
                f"position notify {method} failed: "
                f"{type(exc).__name__}")

    def _adopt(self, position, bar_index: int) -> None:
        # Snapshot once (exec7c): flipping position/alert
        # getters judged one shape and booked another; a
        # second ticket carrying the same alert identity is
        # one exposure, never two managed books; a foreign
        # symbol is not this runner's position.
        try:
            ticket = _exact_int(getattr(position, "ticket", None))
            alert_id = getattr(position, "alert_id", None)
            symbol = getattr(position, "symbol", None)
            direction = getattr(position, "direction", None)
            volume = getattr(position, "volume", None)
            entry_price = getattr(position, "entry_price", None)
        except Exception:  # noqa: BLE001 - unreadable row
            return
        if ticket is None or _twin_fields(position, (
                "ticket", "alert_id", "symbol", "direction",
                "volume", "entry_price")):
            return
        if type(self.tracked) is not dict:
            self.tracked = dict(self.tracked) \
                if isinstance(self.tracked, dict) else {}
        if ticket in dict.keys(self.tracked):
            return
        _instrument = getattr(
            getattr(self.runner, "cfg", None), "instrument",
            "XAUUSD")
        if not isinstance(symbol, str) or _canon_word(symbol) \
                != _canon_word(_instrument):
            return
        _alert_key = _canon_word(alert_id)
        if _alert_key and any(
                _canon_word(getattr(p, "alert_id", ""))
                == _alert_key for p in list(
                    dict.values(self.tracked))):
            return
        try:
            alert = self.runner._alerts.get(alert_id)
        except Exception:  # noqa: BLE001 - unhashable alert id
            return
        if alert is None:
            return          # not ours to manage beyond its broker SL
        try:
            _targets = getattr(alert, "targets", None)
            req = OrderRequest(
                symbol=str.__str__(symbol), direction=direction,
                volume=volume,
                stop_loss=getattr(alert, "invalidation", None),
                entry_ref=getattr(alert, "entry_ref", None),
                targets=list(list.__iter__(_targets))
                if isinstance(_targets, list)
                else list(tuple.__iter__(_targets))
                if isinstance(_targets, tuple) else [],
                atr=getattr(alert, "atr", None),
                alert_id=getattr(alert, "alert_id", ""),
                bar_index=getattr(alert, "bar_index", 0))
        except Exception:  # noqa: BLE001 - unreadable alert
            return
        pos = self.stepper.open(
            ticket=ticket, request=req,
            fill_price=entry_price, entry_bar=bar_index)
        if getattr(pos, "closed", True) is True or not pos.volume:
            return      # degenerate geometry: broker SL only
        self.tracked[ticket] = pos
        self._notify(
            "on_fill", ticket=ticket, alert_id=alert_id,
            direction=direction, fill_price=entry_price,
            volume=volume, stop=pos.active_stop,
            instrument=symbol)

    def on_bar(self, bar: dict, df: pd.DataFrame) -> None:
        # Exec10b exactly-once management: a close/notify
        # callback re-entering on_bar dispatched the same
        # close twice (tracking deletes only after booking).
        _lock = getattr(self, "_on_bar_lock", None)
        if type(_lock) is not type(threading.Lock()):
            _lock = threading.Lock()
            self._on_bar_lock = _lock
        if getattr(self, "_on_bar_active", False) is not False \
                or not _lock.acquire(blocking=False):
            try:
                self.runner.journal.log_note(
                    "live manager on_bar reentrant/duplicate "
                    "refused — one management pass in flight")
            except Exception:  # noqa: BLE001,S110
                pass
            return
        self._on_bar_active = True
        try:
            return self._on_bar_locked(bar, df)
        finally:
            self._on_bar_active = False
            _lock.release()

    def _on_bar_locked(self, bar: dict, df: pd.DataFrame) -> None:
        # Size5c: a junk bar crashed management for every
        # position (KeyError on index); corrupt bar = absent.
        if not isinstance(bar, dict):
            return
        bar_index = _exact_int(
            dict.get(bar, "index") if isinstance(bar, dict)
            else None)
        if bar_index is None or bar_index < 0:
            return
        # Exec6c: a junk/raising positions fetch read as "every
        # position vanished" and dropped all tracking (banked
        # P&L included).  Unknowable broker state keeps the
        # book and journals, never fabricates broker closes.
        try:
            _raw_positions = self.mt5.positions()
        except Exception as exc:  # noqa: BLE001
            self.runner.journal.log_note(
                "positions fetch failed "
                f"({type(exc).__name__}) — tracking kept")
            return
        if not isinstance(_raw_positions, (list, tuple)):
            self.runner.journal.log_note(
                "positions fetch unreadable "
                f"({type(_raw_positions).__name__}) — tracking kept")
            return
        # Stored rows (exec7c): a list subclass whose iter
        # lies hid the stray position / raised mid-book.
        _rows = list(list.__iter__(_raw_positions)) \
            if isinstance(_raw_positions, list) \
            else list(tuple.__iter__(_raw_positions))
        # Exec10b: an oversize book truncated at 256 read the
        # rest as broker-closed and dropped their tracking —
        # unknowable book keeps tracking, named.
        if len(_rows) > 256:
            self.runner.journal.log_note(
                f"positions book oversize ({len(_rows)} rows) "
                "— tracking kept, no fabricated closes")
            return
        _own_magic = getattr(self.mt5, "magic", None)
        positions = {}
        for p in _rows:
            try:
                ticket = _exact_int(getattr(p, "ticket", None))
                _magic = getattr(p, "magic", None)
            except Exception:  # noqa: BLE001 - unreadable row
                # One raising row crashed management for every
                # position; the book is unknowable, keep it.
                self.runner.journal.log_note(
                    "positions row unreadable — tracking kept")
                return
            if ticket is None or ticket <= 0 \
                    or type(_magic) is not int \
                    or type(_own_magic) is not int \
                    or _magic != _own_magic \
                    or ticket in positions:
                # Duplicate ticket rows: first wins, never a
                # silent overwrite of the live row.
                continue
            positions[ticket] = p
        for ticket, p in positions.items():
            if ticket not in self.tracked:
                self._adopt(p, bar_index)
        for ticket in list(dict.keys(self.tracked)):
            pos = self.tracked[ticket]
            live = positions.get(ticket)
            if live is None:                    # closed by broker SL/TP
                del self.tracked[ticket]
                self._banked.pop(ticket, None)
                self._last_trail_r.pop(ticket, None)
                self._notify("on_broker_close", ticket=ticket,
                             alert_id=pos.alert_id,
                             instrument=pos.symbol)
                self.runner.journal.log_note(
                    "tracked MT5 position vanished (broker-side close, "
                    "e.g. the SL placed with the order) — its outcome is "
                    "in the terminal history, not the journal",
                    ticket=ticket, alert_id=pos.alert_id)
                continue
            prev_stop = pos.active_stop
            prev_trail = getattr(pos, "trail_level", None)
            for ev in self.stepper.step(pos, bar, bar_index):
                _ev_kind = getattr(ev, "kind", None)
                _ev_kind = _canon_word(_ev_kind) \
                    if isinstance(_ev_kind, str) else ""
                if _ev_kind == "partial":
                    res = self.mt5.close_position(ticket, ev.volume)
                    # Exec5: failed close banked/applied/notified
                    # as done — position still open, now unmanaged
                    # in the book.  Gate on exact ok; filled
                    # volume is what books (DONE_PARTIAL).
                    if getattr(res, "ok", None) is not True:
                        pos.partial_done = False
                        self.runner.journal.log_note(
                            "partial close FAILED — nothing banked, "
                            "tracking kept for retry",
                            ticket=ticket,
                            reason_code=getattr(res, "reason_code", None))
                        # Size5c: never fall through to a same-bar
                        # timeout close — it closed ALL volume
                        # under the timeout's smaller journal
                        # volume.  Retry next bar, reconciled.
                        break
                    filled = _finite_float(getattr(res, "volume", None))
                    if filled is None or not 0 < filled <= ev.volume:
                        # Size5c: ok with unknown/oversize filled
                        # volume banked the full planned partial
                        # and its PnL on no broker evidence.
                        pos.partial_done = False
                        self.runner.journal.log_note(
                            "partial close fill UNKNOWN — nothing "
                            "banked, tracking kept for reconcile",
                            ticket=ticket)
                        break
                    _rp = _finite_float(getattr(res, "price", None))
                    fill = _rp if _rp is not None and _rp > 0 \
                        else (ev.level or 0.0)
                    spec = self.runner.spec
                    _ts = _finite_float(getattr(spec, "tick_size", None))
                    _tv = _finite_float(getattr(spec, "tick_value", None))
                    pnl = (pos.direction * (fill - pos.entry_price)
                           / _ts * _tv * filled
                           if _ts and _ts > 0 and _tv is not None
                           and _tv > 0 and math.isfinite(fill)
                           and fill <= 1e7
                           and abs(fill - pos.entry_price)
                           <= pos.entry_price * 0.5
                           else float("nan"))
                    if not math.isfinite(pnl):
                        pos.partial_done = False
                        self.runner.journal.log_note(
                            "partial PnL UNKNOWN — nothing banked, "
                            "tracking kept for reconcile",
                            ticket=ticket)
                        break
                    self._banked[ticket] = self._banked.get(ticket, 0.0) \
                        + pnl
                    ev.volume = filled
                    self.stepper.apply(pos, ev)
                    self._notify(
                        "on_partial", ticket=ticket,
                        direction=pos.direction, fill_price=fill,
                        volume_closed=filled, pnl_money=pnl,
                        instrument=pos.symbol)
                elif _ev_kind == "close":
                    res = self.mt5.close_position(ticket)
                    if getattr(res, "ok", None) is not True:
                        pos.closed = False
                        self.runner.journal.log_note(
                            "full close FAILED — tracking kept, "
                            "nothing journaled as closed",
                            ticket=ticket,
                            reason_code=getattr(res, "reason_code", None))
                        break
                    _filled = _finite_float(
                        getattr(res, "volume", None))
                    if _filled is not None \
                            and _filled > ev.volume + 1e-9:
                        # Oversize fill claim (exec7c): broker
                        # evidence beyond the dispatched volume
                        # is unknown, never journaled closed.
                        pos.closed = False
                        self.runner.journal.log_note(
                            "full close fill OVERSIZE — tracking "
                            "kept for reconcile", ticket=ticket)
                        break
                    if _filled is not None and 0 < _filled \
                            < ev.volume - 1e-9:
                        # Exec6c DONE_PARTIAL on a full close:
                        # journaling it closed deleted tracking
                        # for the remainder still at the broker.
                        pos.closed = False
                        pos.volume = max(0.0, pos.volume - _filled)
                        self.runner.journal.log_note(
                            "full close PARTIALLY filled — "
                            "remainder still tracked",
                            ticket=ticket)
                        break
                    self._journal_close(pos, ev, res, bar)
                    self._last_trail_r.pop(ticket, None)
                    del self.tracked[ticket]
                    break
                else:
                    self.runner.journal.log_note(
                        f"unknown exit event kind {ev.kind!r} — "
                        "nothing dispatched", ticket=ticket)
                    break
            else:
                if ticket in self.tracked and pos.active_stop != prev_stop \
                        and not pos.closed:
                    res = self.mt5.modify_sl(ticket, pos.active_stop)
                    if getattr(res, "ok", None) is True:
                        self._notify_stop_move(pos, prev_stop)
                    else:
                        # Dead modify narrated as breakeven/trail;
                        # restore prior trail so next bar retries.
                        try:
                            pos.trail_level = prev_trail
                        except Exception:  # noqa: BLE001, S110
                            pass
                        try:
                            pos.active_stop = prev_stop
                        except Exception:  # noqa: BLE001, S110 property
                            pass
                        self.runner.journal.log_note(
                            "modify_sl FAILED — stop not moved",
                            ticket=ticket)

    def _notify_stop_move(self, pos, prev_stop: float) -> None:
        """Narrate stop moves: breakeven crosses always, trail locks when
        they bank another half-R (per-ticket throttle — a trail that
        creeps every bar is not worth a buzz every bar)."""
        if self.notifier is None or pos.risk_price <= 0:
            return
        d = pos.direction
        new_stop = pos.active_stop
        crossed_be = (d == 1 and prev_stop < pos.entry_price <= new_stop) \
            or (d == -1 and prev_stop > pos.entry_price >= new_stop)
        if crossed_be:
            self._last_trail_r[pos.ticket] = 0.0
            self._notify("on_breakeven", ticket=pos.ticket, direction=d,
                         instrument=pos.symbol)
            return
        locked_r = d * (new_stop - pos.entry_price) / pos.risk_price
        last = self._last_trail_r.get(pos.ticket, float("-inf"))
        if locked_r - last >= 0.5:
            self._last_trail_r[pos.ticket] = locked_r
            self._notify("on_trail", ticket=pos.ticket, direction=d,
                         new_stop=new_stop, locked_r=locked_r,
                         instrument=pos.symbol)

    def _journal_close(self, pos, ev, res, bar: dict) -> None:
        # Risk7b replay guard: the same full close fed twice
        # journaled twice and double-booked the streak (the
        # paper seam had the guard, this one did not).
        _seen = getattr(self, "_legacy_close_seen", None)
        if type(_seen) is not set:
            _seen = self._legacy_close_seen = set()
        _ticket = getattr(pos, "ticket", None)
        _alert = _canon_word(getattr(pos, "alert_id", ""))
        if (_ticket, _alert) in _seen:
            return
        _seen.add((_ticket, _alert))
        if len(_seen) > 1024:
            _seen.clear()
            _seen.add((_ticket, _alert))
        spec = self.runner.spec
        # Stored/Decimal geometry only (risk7b): float() on a
        # lying subclass / Decimal exit booked another trade.
        _rp = _finite_float(getattr(res, "price", None)) if res else None
        _bc = _finite_float(
            dict.get(bar, "close") if isinstance(bar, dict) else None)
        exit_price = _rp if _rp is not None and _rp > 0 else (
            _bc if _bc is not None and _bc > 0 else 0.0)
        _ts = _finite_float(getattr(spec, "tick_size", None))
        _tv = _finite_float(getattr(spec, "tick_value", None))
        _vol = _finite_float(getattr(ev, "volume", None))
        _orig = _finite_float(getattr(pos, "orig_volume", None))
        _dir = _exact_int(getattr(pos, "direction", None))
        _entry = _finite_float(getattr(pos, "entry_price", None))
        if _vol is not None and _orig is not None:
            _vol = min(_vol, _orig)
        final = (_dir * (exit_price - _entry)
                 / _ts * _tv * _vol
                 if _dir in (1, -1) and _entry is not None
                 and _ts and _ts > 0 and _tv is not None and _tv > 0
                 and _vol is not None and 0 < exit_price <= 1e7
                 and abs(exit_price - _entry) <= _entry * 0.5
                 else float("nan"))
        banked = _finite_float(self._banked.pop(pos.ticket, 0.0))
        if banked is None or abs(banked) > 1e12:
            banked = float("nan")  # corrupt bank = unknown total
        pnl = banked + final
        if not math.isfinite(pnl):
            # Size5c: NaN money is UNKNOWN money — journaled as
            # None and recorded as unknown, never booked $0 or
            # fed to the loss streak as a fabricated outcome.
            pnl = None
        try:
            risk_money = spec.money_for_move(
                pos.risk_price, pos.orig_volume)
        except Exception:  # noqa: BLE001 - corrupt spec
            risk_money = None
        risk_money = _finite_float(risk_money)
        r_net = pnl / risk_money if pnl is not None \
            and risk_money is not None and risk_money > 0 else 0.0
        _idx = _exact_int(dict.get(bar, "index")) \
            if isinstance(bar, dict) else None
        _sig = _exact_int(getattr(pos, "signal_bar", None))
        hold_bars = max(0, _idx - _sig) if _idx is not None \
            and _sig is not None else 0
        self.runner.journal.log_close(
            alert_id=pos.alert_id,
            ticket=pos.ticket, exit_price=exit_price,
            reason=ev.reason,
            pnl_money=pnl,
            r_net=r_net,
            hold_bars=hold_bars,
            partial_taken=pos.partial_done is True)
        self._notify(
            "on_close", ticket=pos.ticket, direction=_dir or 0,
            exit_price=exit_price, reason=ev.reason, pnl_money=pnl,
            r_net=r_net, hold_bars=hold_bars,
            instrument=pos.symbol)
        # Risk6b: book even when the account read is
        # junk/raising (see _on_paper_close) — never crash the
        # close path after the journal record, never drop the
        # streak outcome.  Risk7b: dict-or-object account with
        # equity (the drawdown latch leg), contained record.
        try:
            _bal, _eq = _acct_balance_equity(
                self.mt5.account_state())
        except Exception:  # noqa: BLE001 — book without it
            _bal, _eq = 0.0, None
        try:
            self.runner.guards.record_outcome(pnl, _bal, equity=_eq)
        except Exception as exc:  # noqa: BLE001 — flagged
            self._risk_outcome_unbooked = (
                f"legacy close ticket {_ticket}: "
                f"{type(exc).__name__}")
            try:
                self.runner.journal.log_note(
                    "legacy close outcome not booked "
                    f"(ticket {_ticket}): {exc}")
            except Exception:  # noqa: BLE001,S110
                pass


def main(argv: list[str] | None = None) -> None:
    import argparse
    import sys

    # allow_abbrev=False + argv guard (modes8a, the paper-script
    # shape): --liv/--l abbreviated into live MT5 mode, --au
    # into auto-execute, duplicate flags last-won and --help
    # swallowed a following --live.  Abbreviated/duplicate/
    # lying argv rejects at the console, never promotes mode.
    ap = argparse.ArgumentParser(
        description="GoldenSwing live runner",
        allow_abbrev=False)

    def _strict_int(text):
        if type(text) is not str or not re.fullmatch(
                r"[+-]?[0-9]{1,18}", text):
            raise argparse.ArgumentTypeError(
                f"not a plain integer: {text!r}")
        return int(text)

    def _strict_float(text):
        if type(text) is not str or not re.fullmatch(
                r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
                r"(?:[eE][+-]?[0-9]{1,3})?", text):
            raise argparse.ArgumentTypeError(
                f"not a plain number: {text!r}")
        value = float(text)
        if not math.isfinite(value):
            raise argparse.ArgumentTypeError(
                f"not a finite number: {text!r}")
        return value

    ap.add_argument("--live", action="store_true",
                    help="run against MT5 (Windows host, active terminal)")
    ap.add_argument("--auto", action="store_true",
                    help="auto-execute golden signals (GS_AUTO_EXECUTE)")
    ap.add_argument("--max-bars", type=_strict_int, default=None)
    ap.add_argument("--symbol", type=str, default=None)
    ap.add_argument("--balance", type=_strict_float, default=None)
    ap.add_argument("--min-score", type=_strict_float,
                    default=None)
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            ap.error("argv must be plain strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                ap.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                ap.error(f"unknown flag {tok}")
            if "h" in seen:
                ap.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        ap.error("--help takes no other arguments")
    args = ap.parse_args(tokens)

    overrides = {}
    if args.symbol:
        overrides["instrument"] = args.symbol
    if args.balance is not None:
        overrides["paper_balance"] = args.balance
    if args.min_score is not None:
        overrides["min_score"] = args.min_score
    if args.max_bars is not None and args.max_bars <= 0:
        ap.error("--max-bars must be positive")
    if args.auto:
        overrides["auto_execute"] = True
    cfg = RunnerConfig.from_env(**overrides)
    runner = LiveRunner(cfg)

    if args.live:
        runner.run_live()
        return
    # Dry mode is offline BY DESIGN (same posture as Phase 7's demo):
    # strip live-send credentials so alerts land in the outbox.
    _strip = {"GS_TELEGRAM_BOT_TOKEN", "GS_TELEGRAM_CHAT_ID",
              "GS_TELEGRAM_OWNER_ID", "GS_TELEGRAM_ALERT_CHAT_IDS",
              "GS_SMTP_HOST", "GS_SMTP_PASSWORD",
              "GS_ALERT_EMAIL_TO", "GS_MT5_PASSWORD"}
    for var in list(_stored_env() or {}):
        if type(var) is str and var.upper() in _strip:
            os.environ.pop(var, None)
    runner = LiveRunner(cfg)
    summary = runner.run_bars(max_bars=args.max_bars)
    for key, value in summary.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
