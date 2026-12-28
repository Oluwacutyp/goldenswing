"""Shared paper-book stats + report-file generation.

The numbers behind the Telegram ``/report`` command and
``scripts/paper_report.py`` (stdout) come from exactly one place: this
module reads the append-only journal and the versioned
``data/measured_oos.json`` records.  Nothing is hardcoded — a report is
only as fresh as the journal it was generated from.
"""
from __future__ import annotations

import collections
import decimal
import fractions
import functools
import html as _html
import json
import math
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from urllib.parse import unquote as _unquote

from ..live.preflight import (
    _authority_fields,
    _canon,
    _contradiction_fields,
    _encoded_variants,
    _key_canons,
    _key_tokens,
    _redact,
    _respelled_keys,
)
from .learning import TradeBookFold, TradeJournal, _join_open_close, known_pnl

#: Where /report writes its document (overwritten each run).
REPORTS_DIRNAME = "reports"


from .journal_audit import (
    _authority14_dissent,
    _csv_dup14_dissent,
    _encoded14_variants,
    _joined15_dissent,
    _redact14_encoded,
    _register14_modules,
    _restore14_env,
)
from .journal_audit import (
    _restore14_canonical as _restore15_ja,
)


def _restore_canonical(_env14=_restore14_env) -> None:
    """Snapshot/restore (jrnl12b): a callback rebinding
    vocabularies/thresholds/label caches mid-grade or
    mid-render forged a clean grade for the next row.
    Canonical globals are captured at import (module
    foot); any rebind is restored and label caches
    cleared before grading/rendering resumes."""
    _env14()
    # Journal16b: verdict caches computed under a
    # flipped journal-audit helper clear too, even
    # when this module's own globals stayed clean.
    _ja_changed = _restore15_ja()
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
        return
    # perf22b: clean check as one C tuple compare (see
    # funnel._restore_canonical); mismatch pays the scan.
    _items = globals().get("_CANONICAL_ITEMS")
    if _items is not None and _items[0] is canonical:
        _g = globals()
        if tuple(map(_g.get, _items[1])) == _items[2] \
                and not _ja_changed:
            return
    poisoned = [name for name, value in canonical.items()
                if globals().get(name) is not value
                and globals().get(name) != value]
    if not poisoned and not _ja_changed:
        return
    for name in poisoned:
        _value = canonical[name]
        globals()[name] = dict(_value) \
            if type(_value) is dict else _value
    _KNOWN_SQ_CACHE.clear()
    for _fn in (_leet_squash_cached, _vocab_cached,
                _pair_squash, _canon_label_cached,
                _one_line_cached, _key_tokens_set,
                _key_squash, _canon_ts_cached,
                _parse_ts_cached, _phrase_dissent_cached,
                _alpha_squash_cached):
        _fn.cache_clear()


_SECRET_TEXT_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|api[_-]?key|"
    r"authorization|bearer)\s*[:=]\s*\S+")
# Space-separated spellings ("api key X", "token X") and the
# bot-token shape rode recaps verbatim (jrnl7b); _redact
# covers bearer/bot-token/token= after homoglyph folding.
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|bot[ _-]?token|"
    r"auth[ _-]?token|token|secret|password|passwd|cookie|"
    r"session(?:[ _-]?id)?|chat[ _-]?id|account[ _-]?id|"
    r"owner[ _-]?id|mirror[ _-]?id)\s+\S+")
_SECRET_KEY_RE = re.compile(
    r"token|secret|password|passwd|api_?key|private_?key|"
    r"credential|authorization|cookie|session|chat_?id|"
    r"account_?id|owner_?id|mirror_?id", re.IGNORECASE)
_GOLD_SYMBOLS = frozenset(
    {"XAUUSD", "XAUUSDM", "GOLD", "GC=F", "XAU"})


_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})
_SECRET_WORDS = frozenset({
    "token", "secret", "password", "passwd", "ap1key",
    "accesstoken", "bottoken", "bearer", "authtoken",
    "cook1e", "sess1on", "sess1on1d", "chat1d", "account1d",
    "owner1d", "m1rror1d",
    "credent1a1", "credent1a1s", "pr1vatekey",
    "author1zat1on",
    # Base64 keyword dress (jrnl9b).
    "dg9rzwa", "c2vjcmvo", "cgfzcedvcmq"})


def _leet_canon(value) -> str:
    """Vocabulary identity incl. leet dress (jrnl8b:
    status="0pen" / outcome="unkn0wn" graded as a win)."""
    return _canon_label(value).translate(_LEET) \
        .replace("l", "1").replace("i", "1")


def _leet_squash(text: str) -> str:
    return _leet_squash_cached(str.__str__(text))


@functools.lru_cache(maxsize=8192)
def _leet_squash_cached(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _leet_canon(text))


_KNOWN_SQ_CACHE: dict = {}


def _leet_respelled(row: dict, known) -> bool:
    # perf20a: known squash set was rebuilt per row.
    # perf22b: the module field tuple skips the type scan.
    if known is globals().get("_KNOWN_ROW_FIELDS") \
            or (type(known) is tuple and all(
                type(k) is str for k in known)):
        cached = _KNOWN_SQ_CACHE.get(known)
        if cached is None:
            if len(_KNOWN_SQ_CACHE) >= 512:
                _KNOWN_SQ_CACHE.clear()
            cached = (frozenset(_leet_squash(k)
                                 for k in known),
                      frozenset(known))
            _KNOWN_SQ_CACHE[known] = cached
        known_sq, known_set = cached
    else:
        known_sq = {_leet_squash(k) for k in known}
        known_set = known
    return any(isinstance(k, str)
               and str.__str__(k) not in known_set
               and _leet_squash(str.__str__(k)) in known_sq
               for k in row)


_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d", "ᵉ": "e",
    "ᶠ": "f", "ᵍ": "g", "ʰ": "h", "ⁱ": "i", "ʲ": "j",
    "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ⁿ": "n", "ᵒ": "o",
    "ᵖ": "p", "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u",
    "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


def _vocab(value) -> frozenset:
    """Vocabulary identity (jrnl10b): compound / synonym /
    plural / reversed / small-caps dress — "loser",
    "still_open", "nepo", "ᴏᴘᴇɴ" are the claim they name,
    never a new field beside the honest economics."""
    if type(value) is str and len(value) <= 128:
        # perf22b: exact-str hot path (keys repeat per row).
        return _vocab_cached(value)
    if not isinstance(value, str):
        return frozenset()
    stored = str.__str__(value)
    if len(stored) <= 128:
        # perf21b: cached frozenset itself — every caller
        # only intersects/tests membership; the set() copy
        # per key/value per record was pure overhead.
        return _vocab_cached(stored)
    return frozenset(_vocab_uncached(stored))


@functools.lru_cache(maxsize=8192)
def _vocab_cached(stored: str) -> frozenset:
    return frozenset(_vocab_uncached(stored))


def _vocab_uncached(stored: str) -> set:
    # Percent/entity dress, incl. double-encoded (jrnl11b:
    # "%76erdict" / "%2576erdict" / "verdict"="%6coss" were
    # new fields/values beside the exact claim).
    decoded = stored
    for _ in range(3):
        # perf21b: no %/& trigger = both decoders identity.
        if "%" not in decoded and "&" not in decoded:
            break
        nxt = decoded
        if "&" in nxt:
            nxt = _html.unescape(nxt)
        if "%" in nxt:
            nxt = _unquote(nxt)
        if nxt == decoded:
            break
        decoded = nxt
    text = _canon(decoded.translate(
        _SMALL_CAPS)).translate(_LEET)
    out = set()
    # Encoded dress (risk13c): atbash/base32/hex/QP/rot13
    # verdict/loss/status words are the word they encode.
    _readings = [text]
    for _variant in _encoded_variants(decoded.strip()):
        _readings.append(_canon(_variant.translate(
            _SMALL_CAPS)).translate(_LEET))
    for _tok in decoded.split():
        for _variant in _encoded_variants(_tok):
            _readings.append(_canon(_variant.translate(
                _SMALL_CAPS)).translate(_LEET))
    # Round14 alphabets (journal14b): morse/binary/b85/
    # rot47/caesar/UTF-7/punycode/uu/qp verdict words.
    for _variant in _encoded14_variants(decoded.strip()):
        _readings.append(_canon(_variant.translate(
            _SMALL_CAPS)).translate(_LEET))
    for variant in dict.fromkeys(
            tuple(_readings)
            + tuple(r.replace("l", "i") for r in _readings)
            + tuple(r.replace("i", "l") for r in _readings)):
        out |= {t for t in re.split(r"[^a-z0-9]+", variant)
                if t}
        squash = re.sub(r"[^a-z0-9]", "", variant)
        out |= {squash, squash[::-1]}
    for token in list(out):
        # Number affix twins (jrnl12b): verdict2 / pnl2 /
        # r_net2 / win_rate2 are the same slot in dress.
        stripped = token.rstrip("0123456789")
        if stripped and stripped != token:
            out.add(stripped)
        if token.endswith("es") and len(token) > 3:
            out.add(token[:-2])
        if token.endswith("s") and len(token) > 2:
            out.add(token[:-1])
    for token in list(out):
        stripped = token.rstrip("0123456789")
        if stripped.endswith("es") and len(stripped) > 3:
            out.add(stripped[:-2])
        if stripped.endswith("s") and len(stripped) > 2:
            out.add(stripped[:-1])
    return out


_WIN_VOCAB = frozenset({"win", "won", "winner", "profit", "profitable",
              "gain", "green", "victory", "positive",
              "pass", "passed", "success", "successful"})
_LOSS_VOCAB = frozenset({"loss", "lost", "lose", "loser", "losing",
               "red", "defeat", "defeated", "wiped",
               "negative", "down", "fail", "failed",
               "failure", "unsuccessful",
               # Phrase loss (risk12c): outcome="blown"
               # graded a clean win.
               "blown", "wipedout",
               # Refused/halted beside a win claim
               # (risk13c) is the same dissent.
               "refused", "rejected", "denied", "halted",
               "blocked", "stopped", "suspended"})
_VERDICT_KEYS = frozenset({"outcome", "result", "status", "state",
                 "verdict", "grade", "classification",
                 "judgement", "judgment", "call", "rating",
                 "assessment"})
_FOREIGN_POP = frozenset({"backtest", "backtested", "simulated",
                "simulation", "replay", "hypothetical",
                "warmup", "offline", "historical"})
_POP_KEYS = frozenset({"source", "mode", "environment", "population",
             "origin", "venue", "book"})
# perf22b: constant vocab sets hoisted (rebuilt per key).
_ACCOUNT_VOCAB = frozenset({"account"})
_TYPE_KIND_MODE_VOCAB = frozenset({"type", "kind", "mode"})
_FOREIGN_FLAG_VOCAB = frozenset({
    "backtest", "simulated", "simulation", "replay",
    "hypothetical"})
_FOREIGN_UNIT_VOCAB = frozenset({
    "cent", "cents", "jpy", "eur", "gbp", "ngn", "micro",
    "mini"})
_CURRENCY_VOCAB = frozenset({"currency", "ccy", "denomination"})
_FX_VOCAB = frozenset({"multiplier", "fx", "conversion"})


# Plain-English phrase dissent (jrnl12b): "order was not
# filled" / "broker rejected it" / "setup is dead" / "we
# lost money on this" / "do not count this" beside a booked
# win graded 100% — the label vocabulary never saw a
# sentence.  Negations stand: "stop not hit", "not a loss",
# "setup is not dead", "broker did not reject it" match no
# pattern (the patterns are the dissenting sentences).
_PHRASE_DISSENT_RE = re.compile(
    r"\b(?:not|never)\s+(?:filled|placed|taken|executed|"
    r"submitted|counted|valid)\b"
    r"|\b(?:did\s+not|do\s+not|dont|never)\s+"
    r"(?:take|place|fill|execute|count|trade|include)\b"
    r"|\b(?:broker|order)\s+rejected\b"
    r"|\brejected\s+by\s+(?:the\s+)?broker\b"
    r"|\b(?:setup|trade|order)\s+(?:is\s+)?(?:dead|invalid)\b"
    r"|\binvalid\s+(?:setup|trade|order)\b"
    r"|\b(?:execution|fill|order)\s+failed\b"
    r"|\bno\s+fill\b|\bunfilled\b"
    # Key=value / key false dress (reader14b):
    # filled=false / valid: false / is_valid false beside
    # a booked win minted 100%.
    r"|\b(?:is\s+)?(?:filled|executed|valid|accepted|"
    r"placed|submitted|taken|ordered|eligible|qualified|"
    r"approved|win|counted)[\"']?\s*(?:[:=]\s*[\"']?|\s+)"
    r"(?:false|no|none|0)\b"
    r"|\blost\s+money\b|\bwe\s+lost\b"
    r"|\bactually\s+a\s+loss\b|\baccount\s+blown\b"
    r"|\bwiped\s+out\b|\bloss\s+limit\s+hit\b"
    r"|\bexclude\s+this\b|\bnever\s+happened\b")


# Journal18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# journal stems (journal/record/ledger/audit/funnel/
# recap/summary/report/export/monitor/reconcile/
# startup/gate/state/lock/trade/win/outcome/identity)
# and geometry stems,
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
_JOU18_AUTH = frozenset((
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
    "initialled", "pledged", "bonded"))
_JOU18_STEM = frozenset((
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
_JOU18_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU18_PHRASE = (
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
    "made money")
_JOU18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range")))
_JOU18_HONEST_PAIR = _JOU18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_JOU18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou18_dechunk(body):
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


def _jou18_decodes(cand):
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


def _jou18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _jou18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JOU18_FOLD))
            out.add(decoded.translate(
                _JOU18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou18_dechunk(token):
        for word in _jou18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou18_dechunk(word):
                for word2 in _jou18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou18_transforms(low):
            out.add(word)
    return out


def _jou18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU18_MORSE for p in parts):
            return "".join(_JOU18_MORSE[p] for p in parts)
    return ""


def _jou18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU18_AUTH and b in _JOU18_STEM
                    and (a, b) not in _JOU18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU18_STEM and (
                        a, rest) not in _JOU18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU18_DISSENT
                or compact in _JOU18_DISSENT
                or any(p in reading
                       for p in _JOU18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU18_HONEST_PAIR:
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



def _jou18_transforms_case(word):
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

def _jou18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou18_judge_reading(
            low, True, prose, secret_only)
    if _jou18_extra_bad(text, prose, secret_only):
        return True
    if _jou18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou18_morse_reading(text.strip())
    if morse and _jou18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou18_transforms(
                            word.lower()):
                        if _jou18_judge_reading(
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
                for twin in _jou18_transforms_case(
                        cand_body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou18_transforms(body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou18_token_readings(label):
            if _jou18_judge_reading(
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
        for _reading in _jou18_token_readings(_head):
            if _reading in _JOU18_SECRET or \
                    _jou18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU18_AUTH
                    and tails & _JOU18_STEM):
                _auth17 = heads & _JOU18_AUTH
                _stem17 = tails & _JOU18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou18_token_readings(tokens[0]):
            if reading != low and _jou18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _jou18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_JOU18_SKEL = {}
for _w in (_JOU18_AUTH | _JOU18_STEM | _JOU18_DISSENT
           | _JOU18_SECRET):
    _sk = _jou18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _JOU18_SKEL and _JOU18_SKEL[_sk] != _w:
            _JOU18_SKEL[_sk] = ""
        else:
            _JOU18_SKEL[_sk] = _w
_JOU18_SKEL = {k: v for k, v in _JOU18_SKEL.items() if v}
_JOU18_VOCAB = (_JOU18_AUTH | _JOU18_STEM
                | _JOU18_DISSENT | _JOU18_SECRET)


def _jou18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _JOU18_VOCAB or not word.isalpha():
        return ""
    hit = _JOU18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _JOU18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _JOU18_VOCAB:
            return cand
    return ""


def _jou18_codepoint_readings(text):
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


def _jou18_morse18_reading(text):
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
        if all(p in _JOU18_MORSE for p in norm):
            return "".join(_JOU18_MORSE[p] for p in norm)
    return ""


def _jou18_chunkrev_bodies(text):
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
    return out


def _jou18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _jou18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _jou18_codepoint_readings(token):
        out.add(word)
    morse = _jou18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _jou18_chunkrev_bodies(token):
        for word in _jou18_decodes(body):
            out.add(word.lower())
            for word2 in _jou18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _jou18_dechunk(token):
        for word in _jou18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _jou18_transforms_case(cand):
                for word in _jou18_decodes(twin):
                    out.add(word.lower())
    return out


def _jou18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_jou18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _jou18_judge_reading(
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
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note" for w in collapsed]
            if _jou18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _jou18_codepoint_readings(text):
        if _jou18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_jou18_codepoint_readings(head))
            heads.add(_jou18_morse18_reading(head))
            heads |= _jou18_token_extra(head.strip())
            heads |= _jou18_token_readings(head.strip())
            if heads & _JOU18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _jou18_morse18_reading(text)
    if morse and _jou18_judge_reading(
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
                    _jou18_codepoint_readings(head.strip())
                    or _jou18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _JOU18_AUTH                         and tail.lower() not in _JOU18_STEM:
                    _heads = _jou18_token_readings(
                        head.strip())
                    _tails = _jou18_token_readings(
                        tail.strip())
                    if any(
                            a in _JOU18_AUTH
                            and b in _JOU18_STEM
                            and (a, b) not in
                            _JOU18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _jou18_token_extra(head.strip())
            heads |= set(_jou18_codepoint_readings(head))
            tails = _jou18_token_extra(tail.strip())
            tails |= set(_jou18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _JOU18_AUTH and b in _JOU18_STEM
                   and (a, b) not in _JOU18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _JOU18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _jou18_chunkrev_bodies(text):
        for word in _jou18_decodes(body):
            if _jou18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _jou18_decodes(word):
                if _jou18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _jou18_transforms_case(body):
                for word in _jou18_decodes(twin):
                    if _jou18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Journal17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside journal stems
# (journal/record/ledger/audit/funnel/recap/summary/
# report/export/monitor/reconcile/startup/gate/state/
# lock/trade/win/outcome/identity/count/registry)
# and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_JOU17_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic",
    "definitive", "legit", "officially",
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped"))
_JOU17_STEM = frozenset((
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
_JOU17_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU17_PHRASE = (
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
    "made money")
_JOU17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU17_HONEST_PAIR = frozenset((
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
    ("password", "hint")))
_JOU17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou17_dechunk(body):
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


def _jou17_decodes(cand):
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


def _jou17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou17_token_readings(token):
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
            out.add(decoded.translate(_JOU17_FOLD))
            out.add(decoded.translate(
                _JOU17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou17_dechunk(token):
        for word in _jou17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou17_dechunk(word):
                for word2 in _jou17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou17_transforms(low):
            out.add(word)
    return out


def _jou17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU17_MORSE for p in parts):
            return "".join(_JOU17_MORSE[p] for p in parts)
    return ""


def _jou17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU17_AUTH and b in _JOU17_STEM
                    and (a, b) not in _JOU17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU17_STEM and (
                        a, rest) not in _JOU17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU17_DISSENT
                or compact in _JOU17_DISSENT
                or any(p in reading
                       for p in _JOU17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU17_HONEST_PAIR:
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



def _jou17_transforms_case(word):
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

def _jou17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou17_judge_reading(
            low, True, prose, secret_only)
    if _jou17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou17_morse_reading(text.strip())
    if morse and _jou17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou17_transforms(
                            word.lower()):
                        if _jou17_judge_reading(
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
                for twin in _jou17_transforms_case(
                        cand_body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou17_transforms(body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou17_token_readings(label):
            if _jou17_judge_reading(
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
        for _reading in _jou17_token_readings(_head):
            if _reading in _JOU17_SECRET or \
                    _jou17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU17_AUTH
                    and tails & _JOU17_STEM):
                _auth17 = heads & _JOU17_AUTH
                _stem17 = tails & _JOU17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou17_token_readings(tokens[0]):
            if reading != low and _jou17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _phrase_dissent(value) -> bool:
    # Encoded dress (jrnl13b): base64/hex phrase, camelCase,
    # leet, underscored and bytes dissent beside a booked
    # win minted 100% — the sentence is the sentence in
    # every dress.  Negations still match no pattern.
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return False
    stored = str.__str__(value)
    if len(stored) <= 256:
        return _phrase_dissent_cached(
            stored, _PHRASE_DISSENT_RE)
    return _phrase_dissent_uncached(stored)


def _phrase_dissent_uncached(stored: str) -> bool:
    # Journal17 neighbour honesty: honest
    # metric/session compound notes stand;
    # transformed readings of them are not
    # secret/dissent dress.
    if re.fullmatch(
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|"
            r"true_range)=[0-9]+(?:\.[0-9]+)?|"
            r"registered_agent|session_open|"
            r"journal_open)" +
            r"(?:\s+" +
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|"
            r"true_range)=[0-9]+(?:\.[0-9]+)?|"
            r"registered_agent|session_open|"
            r"journal_open)" +
            r")*", stored.strip(), re.IGNORECASE):
        return False
    if (_jou17_bad(stored, prose=True) or _jou18_bad(stored, prose=True)):
        return True
    readings = [stored]
    readings.append(re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])", " ", stored))
    readings.extend(_encoded_variants(stored.strip()))
    readings.extend(_encoded14_variants(stored.strip()))
    for tok in stored.split():
        readings.extend(_encoded_variants(tok))
    # Camel dress inside encoded dress (reader14b):
    # base64("filledFalse") is the claim it encodes.
    readings.extend(re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])", " ", r)
        for r in list(readings))
    for reading in readings:
        if _joined15_dissent(reading):
            return True
        if _dup_key_dissent(reading):
            return True
        text = _canon(reading.replace("_", " ")
                      .replace("-", " ")).replace("'", "")
        for folded in (text, text.translate(_LEET),
                       text.translate(str.maketrans({
                           "0": "o", "1": "i", "3": "e",
                           "4": "a", "5": "s", "7": "t"}))):
            if _PHRASE_DISSENT_RE.search(folded):
                return True
    return False


def _dup_key_dissent(text: str) -> bool:
    """Duplicate-key JSON/kv dress (reader14b):
    {"filled":true,"filled":false} / {"r_net":2,"r_net":-5}
    beside a booked win is two voices, never the last one
    alone.  Identical repeats are the same fact."""
    if _csv_dup14_dissent(text):
        return True
    if len(re.findall(r"=[0-9A-Fa-f]{2}", text)) >= 2:
        # Quoted-printable dress is one encoded value,
        # never duplicate kv pairs (journal14b).
        return False
    seen = {}
    for key, value in re.findall(
            r"[\"']?([A-Za-z_][\w-]*)[\"']?\s*[:=]\s*"
            r"(\"[^\"]*\"|'[^']*'|[^,}\]\s]+)", text):
        canon_key = re.sub(
            r"[^a-z0-9]", "", _canon(key))
        canon_val = re.sub(
            r"[^a-z0-9.\-]", "", _canon(value))
        if canon_key in seen and seen[canon_key] != canon_val:
            return True
        seen[canon_key] = canon_val
    return False


# Execution/validity claim keys (reader14b): filled/
# executed/valid=False beside a booked win minted 100% —
# the jrnl13b dressed-loss family never named the fill
# itself.  Agreeing mirrors (True/"true"/1) stand;
# partial_fill=False and invalid/unfilled/rejected=False
# are honest negations, never in this set.
_CLAIM_FALSE_SQ = frozenset({
    "win", "iswin", "profitable", "green", "healthy",
    "passed", "success", "counted",
    "filled", "isfilled", "wasfilled", "orderfilled",
    "brokerfilled", "fill", "executed", "isexecuted",
    "wasexecuted", "valid", "isvalid", "validity",
    "setupvalid", "tradevalid", "accepted", "isaccepted",
    "placed", "isplaced", "submitted", "taken", "ordered",
    "eligible", "iseligible", "qualified", "approved",
    "allowed", "enabled", "tradeable", "tradable", "ok",
    "executionok", "take", "confirmedfill",
    "fillconfirmed"})
_CLAIM_VOLUME_SQ = frozenset({
    "filledvolume", "executedvolume", "fillvolume",
    "volumefilled", "volumeexecuted"})
_CLAIM_LABEL_KEYS = frozenset({
    "verdict", "outcome", "result", "status", "grade",
    "call", "state", "orderstatus", "fillstatus",
    "execution", "executionstatus", "validity"})
_CLAIM_LABEL_VALUES = frozenset({
    "invalid", "unfilled", "notfilled", "nofill",
    "notexecuted", "notvalid", "executionfailed",
    "fillfailed", "orderfailed", "none", "failed",
    "expired", "void"})


def _claim_squash(key) -> str:
    if not isinstance(key, str):
        return ""
    base = _canon(str.__str__(key))
    # Leet twins: f1lled is filled (1=i), v4lid is valid.
    for table in (_LEET, str.maketrans({
            "0": "o", "1": "i", "3": "e", "4": "a",
            "5": "s", "7": "t"})):
        squash = re.sub(r"[^a-z0-9]", "",
                        base.translate(table))
        stripped = squash.rstrip("0123456789")
        if stripped in (_CLAIM_FALSE_SQ | _CLAIM_VOLUME_SQ
                        | _CLAIM_LABEL_KEYS):
            return stripped
    return re.sub(r"[^a-z0-9]", "", base.translate(_LEET))


def _claim_false_value(value) -> bool:
    if value is False:
        return True
    if type(value) in (int, float):
        return value == 0
    if type(value).__name__ in ("Decimal", "Fraction",
                                "bool_"):
        try:
            return not value
        except (Exception, SystemExit):  # noqa: BLE001
            return True
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if isinstance(value, str):
        stored = str.__str__(value).strip()
        words = {re.sub(r"[^a-z0-9]", "", _canon(stored))}
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon(variant))
            for variant in _encoded_variants(stored))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon(variant))
            for variant in _encoded14_variants(stored))
        return bool(words & {"false", "no", "none", "0",
                             "off", "n"})
    return False


def _claim_dissent(key, value) -> bool:
    """One key/value execution-claim dissent (reader14b)."""
    if _authority14_dissent(key, value):
        return True
    if isinstance(key, str):
        for _variant in _encoded14_variants(
                str.__str__(key)):
            if _claim_squash(_variant) in (
                    _CLAIM_FALSE_SQ | _CLAIM_LABEL_KEYS) \
                    and _claim_dissent(_variant, value):
                return True
    squash = _claim_squash(key)
    if squash in _CLAIM_FALSE_SQ \
            and _claim_false_value(value):
        return True
    if squash in _CLAIM_VOLUME_SQ:
        if type(value) in (int, float):
            return value < 0.01
        if type(value).__name__ in ("Decimal", "Fraction"):
            try:
                return value < fractions.Fraction(1, 100)
            except (Exception, SystemExit):  # noqa: BLE001
                return True
        if isinstance(value, str):
            try:
                return float(str.__str__(value).strip()) < 0.01
            except ValueError:
                pass
        return _claim_false_value(value)
    if squash in _CLAIM_LABEL_KEYS and isinstance(
            value, (str, bytes, bytearray)):
        text = (bytes(value).decode("utf-8", "replace")
                if isinstance(value, (bytes, bytearray))
                else str.__str__(value))
        words = {re.sub(r"[^a-z0-9]", "", _canon(text))}
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon(variant))
            for variant in _encoded_variants(text.strip()))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon(variant))
            for variant in _encoded14_variants(
                text.strip()))
        return bool(words & _CLAIM_LABEL_VALUES)
    return False


@functools.lru_cache(maxsize=8192)
def _phrase_dissent_cached(stored, pattern) -> bool:
    return _phrase_dissent_uncached(stored)


def _population_of(row: dict):
    """Declared population category or None (jrnl11b):
    live/paper/demo/backtest are different books; pooling
    them mints a sample no single book earned."""
    for key, value in row.items():
        if not isinstance(key, str) or not isinstance(
                value, str):
            continue
        _kvoc = _vocab(key)
        if _kvoc & _POP_KEYS or _kvoc & {
                "account"} and _kvoc & {
                "type", "kind", "mode"}:
            voc = _vocab(value)
            if voc & _FOREIGN_POP:
                return "foreign"
            for cat in ("live", "real", "paper", "demo"):
                if cat in voc:
                    return "live" if cat == "real" else cat
    return None


def _foreign_population(row: dict) -> bool:
    if "oos_trades" in row:
        return False  # measured-OOS provenance is backtest
    if _population_of(row) == "foreign":
        return True
    for key, value in row.items():
        if isinstance(key, str) \
                and _vocab(key) & _FOREIGN_FLAG_VOCAB \
                and _flagged_value(value):
            return True
    return False


def _foreign_money(row: dict) -> bool:
    """Foreign-scale money (jrnl10b): JPY/cents economics
    beside a USD gold journal graded as dollars."""
    currency = row.get("currency")
    if currency is not None and currency != "" and not (
            isinstance(currency, str)
            and str.__str__(currency).strip().upper() == "USD"):
        return True
    for key in ("pnl_unit", "money_unit", "unit", "scale",
                "money_scale", "pnl_scale"):
        value = row.get(key)
        if value is not None and value != "" \
                and _vocab(value) & _FOREIGN_UNIT_VOCAB:
            return True
        if key.endswith("scale") and value is not None \
                and value not in (1, 1.0):
            return True
    # Synonym keys (jrnl11b): denomination/ccy/quoted_in/
    # price_currency and multiplier/fx/conversion dress
    # graded foreign-scale money as USD.
    for key, value in row.items():
        if not isinstance(key, str) or value is None \
                or value == "":
            continue
        voc = _vocab(key)
        if voc & _CURRENCY_VOCAB \
                and key != "currency" and not (
                isinstance(value, str) and str.__str__(
                    value).strip().upper() in (
                        "USD", "XAUUSD", "GOLD", "XAU")):
            return True
        if ("quoted" in voc or key == "money") \
                and _vocab(value) & _FOREIGN_UNIT_VOCAB:
            return True
        if voc & _FX_VOCAB:
            num = _finite(value)
            if num is None or num != 1.0:
                return True
    return False


_SECRET_SHAPE_RE = re.compile(
    r"(?i)\b(?:authorization|cookie|session[\s_-]?id|"
    r"chat[\s_-]?id|owner[\s_-]?id|mirror[\s_-]?id|"
    r"account[\s_-]?id)"
    r"\s*(?:[:=]|%3[dD]|\bis\b|\s)\s*"
    r"(?:basic\s+|bearer\s+)?\S+"
    r"|\b(?:sk_live_|sk_test_|sk-proj-|glpat-|xai-|hf_|"
    r"npm_|pypi-|dop_v1_)[A-Za-z0-9_-]{8,}\b"
    r"|\bSG\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\bAIza[A-Za-z0-9_-]{20,}\b"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}\b"
    r"|://[^\s/@:]+:[^\s/@]+@")


_PCT_SEP_RE = re.compile(r"%(?:20|09|0a|0d)", re.IGNORECASE)
_PCT_EQ_RE = re.compile(r"%(?:3d|3a)", re.IGNORECASE)
# perf21b: constant vocab hoisted (rebuilt per call) and
# per-word pair squash memoized (words repeat per label).
_REDACT_SECRET_VOCAB = frozenset({
    "token", "secret", "password", "passwd", "apikey",
    "accesstoken", "bottoken", "authtoken", "auth",
    "bearer", "cookie", "session", "sessionid", "chatid",
    "accountid", "ownerid", "mirrorid", "credential",
    "privatekey", "authorization", "passphrase",
    "passcode", "accesskey", "secretkey", "seedphrase",
    "mnemonic", "nekot", "terces", "drowssap",
    # Plain-phrase secrets (risk12c).
    "recoveryphrase", "privatephrase", "iban", "cvv",
    "cvv2", "otp", "onetimecode", "onetimepasscode",
    "backupcode", "authenticatorcode", "pincode",
    "sortcode", "accountnumber", "routingnumber"})


@functools.lru_cache(maxsize=8192)
def _pair_squash(word: str) -> str:
    return re.sub(r"[^a-z0-9]", "",
                  _canon(word).translate(_LEET))


_HONEST_COMPOUND_RE = re.compile(
    r"(?i)(?:token_count|pin_bar|fencing_token|"
    r"sweep_index|planned_targets|"
    r"session_(?!id(?:\b|_))\w+|margin_\w+|"
    r"currency_\w+)"
    r"(?:[:=].*)?$")


def _redact_secrets(text: str) -> str:
    """Secret spellings in any dress: space form, leet /
    homoglyph keyword, "Authorization Basic X" (jrnl8b);
    provider/id/URL shapes too (tg9c)."""
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails rode
    # recaps/exports verbatim beside the label redactors.
    # Reader14b shapes: bot-token colon value (label scan
    # ate only the numeric head), AWS secret-access-key,
    # PEM header, grouped card, passphrase/mnemonic/
    # wallet-seed tails, login/verification/pin codes and
    # auth-token/x-api-key/private-key/ssh-key values.
    # Honest session state (journal16b): session=open /
    # session=london is market telemetry, not a session
    # credential; protect it from the label redactors.
    if type(text) is str and (_jou17_bad(text, prose=True, secret_only=True) or _jou18_bad(text, prose=True, secret_only=True)):
        return "[redacted]"
    _honest16 = []

    def _keep16(match):
        _honest16.append(match.group(0))
        return f"honest16label{len(_honest16) - 1}value"

    text = re.sub(
        r"(?i)\bsession\s*[:=]\s*(?:open|closed|london|"
        r"new[_ ]?york|asia|europe|us|ny|tokyo|sydney|"
        r"overlap|premarket|afterhours)\b",
        _keep16, text)
    # Encoded secret dress (journal14b) first.
    text = _redact14_encoded(text)
    text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}"
        r"(?:\s+\S+)?", "<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:aws\s+)?secret\s+access\s+key\b"
        r"\s*[:=]?\s*\S+", "secret=<redacted>", text)
    text = re.sub(
        r"(?i)\b(passphrase|mnemonic|wallet\s+seed|"
        r"seed\s+phrase|recovery\s+phrase|"
        r"private\s+phrase)\b[^\n]*",
        r"\1=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:login|verification|auth|security|"
        r"backup|access|authenticator|pin|one[-_ ]time)"
        r"\s+code\b\s*[:=]?\s*\S+", "code=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:auth\s+token|x-api-key|private\s+key|"
        r"ssh\s+key|access\s+key|secret\s+key|bot\s+token)"
        r"\b\s*[:=]?\s*\S+", "secret=<redacted>", text)
    text = re.sub(r"\b(?:\d{4}[ -]){3}\d{4}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)\bssh-(?:ed25519|rsa|dss|ecdsa[-\w]*)"
        r"\s+\S+(?:\s+\S+)?", "ssh-key=<redacted>", text)
    text = re.sub(
        r"(?i)\bdigest\b(?=[^\n]*(?:response|username)"
        r"\s*=)[^\n]*", "digest=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:2fa|two[- ]factor|authenticator)"
        r"(?:\s+code)?\s*[:=]?\s*\d{4,8}\b",
        "2fa=<redacted>", text)
    text = re.sub(
        r"(?i)\bsession\s+cookie\b\s*[:=]?\s*\S+",
        "session=<redacted>", text)
    text = re.sub(
        r"(?i)\bseed\s+words?\b[^\n]*",
        "seed words=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:phone|whatsapp|mobile|telephone|tel)"
        r"\b\s*[:=]?\s*\+?[\d][\d\s().-]{6,}\d",
        "phone=<redacted>", text)
    text = re.sub(r"\+\d{10,15}\b", "<redacted>", text)
    text = re.sub(
        r"\+\d{1,3}(?:[\s().-]+\(?\d{2,4}\)?){2,}"
        r"[\s().-]*\d{3,4}\b", "<redacted>", text)
    text = re.sub(
        r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
        "<redacted>", text)
    # Percent-encoded separator dress ("token%20X", jrnl9b).
    if "%" in text:
        text = _PCT_SEP_RE.sub(" ", text)
        text = _PCT_EQ_RE.sub("=", text)
    # Plain-phrase secrets (jrnl12b): a recovery/seed phrase
    # tail and a spaced IBAN rode reports verbatim — only
    # the first word after the label was redacted.
    text = re.sub(
        r"(?i)\b(recovery|seed|backup|private)[-_ ]phrase\b"
        r"[^\n]*", r"\1 phrase=<redacted>", text)
    text = re.sub(
        r"(?i)\biban\b\s*[:=]?\s*[A-Z]{2}\d{2}"
        r"(?:[ ]?\d{4}){2,7}(?:[ ]?\d{1,3})?",
        "iban=<redacted>", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
        r"(?: \d{1,3})?\b", "<redacted>", text)
    text = _SECRET_SHAPE_RE.sub("<redacted>", text)
    # Plain owner/mirror/admin identity (risk10c: "owner X"
    # rode the recap verbatim; owner_id was already caught).
    text = re.sub(
        r"(?i)\b(owner|mirror|admin)(\s+(?:is\s+)?|\s*[:=]\s*)"
        r"\S+", r"\1=<redacted>", text)
    # _redact first (risk11c): the blunt token[:=] regex
    # ate the filler word "the" in "token: the value is X"
    # and left X standing behind a redacted marker.
    text = _SECRET_SPACE_RE.sub(
        r"\1=<redacted>", _redact(
            _SECRET_TEXT_RE.sub(
                r"\1=<redacted>", _redact(text))))
    # Plural/reversed/em-dash dress (jrnl10b): "tokens X" /
    # "nekot X" / "token—X" / "api keys X" rode verbatim.
    words = text.split(" ")
    _secret_vocab = _REDACT_SECRET_VOCAB
    out, i = [], 0
    while i < len(words):
        squash = _leet_squash(words[i].rstrip(":="))
        pair = _pair_squash(words[i]) + (
            _pair_squash(words[i + 1])
            if i + 1 < len(words) else "")
        _parts = re.split(r"[—–/|;,.()\[\]{}<>]+", words[i])
        # Slash enumeration prose (b79c): "every
        # session/regime/mode/side" is a list of market
        # dimensions, not a session credential — eating it
        # mangled the measured-OOS verdict it rode in.
        # A two-part "session/<value>" still redacts.
        _slash_parts = [p for p in _parts if p]
        if "/" in words[i] and len(_slash_parts) >= 3 \
                and _slash_parts[0].lower() == "session" \
                and all(p.isalpha() for p in _slash_parts):
            out.append(words[i])
            i += 1
            continue
        if len(_parts) > 1 and _parts[0] and _parts[1] \
                and _vocab(_parts[0].rstrip(":=_")) & \
                _secret_vocab:
            out.append(_parts[0] + "=<redacted>")
            i += 1
            continue
        _hit = squash in _SECRET_WORDS \
            or bool(_vocab(words[i].rstrip(":=_"))
                    & _secret_vocab)
        if _HONEST_COMPOUND_RE.match(
                words[i].rstrip(":=_")):
            # Honest vocabulary (risk12c): token_count /
            # session_open / fencing_token are counters and
            # clocks, never credentials to eat.
            _hit = False
        if words[i][-1:] in (",", ".") and \
                not re.search(r"[:=;()\[\]]", words[i]):
            _hit = False  # prose punctuation, no value
        _pair_hit = pair in _SECRET_WORDS \
            or pair.rstrip("s") in _secret_vocab
        if _hit or _pair_hit:
            step = 2 if _pair_hit and not _hit else 1
            out.extend(words[i:i + step])
            j = i + step
            if squash == "author1zat1on" and j < len(words) \
                    and _leet_squash(words[j]) in (
                        "bas1c", "bearer", "d1gest"):
                out.append(words[j])
                j += 1
            # Filler dress (jrnl12b): "passcode is 987654" /
            # "card cvv is 123" redacted only "is" and left
            # the value standing.
            if j < len(words) and _leet_squash(
                    words[j].rstrip(":=")) in (
                    "1s", "equa1s") and j + 1 < len(words):
                out.append(words[j])
                j += 1
            if j < len(words) and words[j]:
                out.append("<redacted>")
                j += 1
            i = j
        else:
            out.append(words[i])
            i += 1
    result = " ".join(out)
    for _i16, _saved16 in enumerate(_honest16):
        result = result.replace(
            f"honest16label{_i16}value", _saved16)
    return result


_EXTRA_HOMOGLYPHS = str.maketrans({
    "б": "b", "в": "b", "г": "r", "д": "d", "з": "e",
    "к": "k", "л": "n", "м": "m", "н": "h", "п": "n",
    "т": "t", "ф": "o", "ц": "u", "ч": "4", "ш": "w",
    "щ": "w", "ъ": "b", "ы": "b", "ь": "b", "э": "e",
    "ю": "io", "я": "r", "Б": "B", "Г": "R", "Д": "D",
    "З": "E", "К": "K", "Л": "N", "М": "M", "Н": "H",
    "П": "N", "Т": "T", "Ф": "O", "Ц": "U", "Ч": "4",
    "Ш": "W", "Щ": "W", "Э": "E", "Ю": "IO", "Я": "R"})


def _canon_label(value) -> str:
    # perf21b: labels repeat per trade/row; pure function.
    if type(value) is str and len(value) <= 128:
        return _canon_label_cached(value)
    return _canon_label_uncached(value)


@functools.lru_cache(maxsize=8192)
def _canon_label_cached(value: str) -> str:
    return _canon_label_uncached(value)


def _canon_label_uncached(value) -> str:
    # Homoglyph respellings fold too (jrnl8b: a homoglyph
    # alert/playbook was a second identity/sample; tg9c:
    # lowercase Cyrillic lookalikes the shared map omits).
    try:
        raw = str.__str__(value) \
            if isinstance(value, str) else str(value)
    except (Exception, SystemExit):  # noqa: BLE001
        raw = "?"  # evil __str__ (risk10c); KI propagates
    text = _canon(raw.translate(_EXTRA_HOMOGLYPHS))
    return " ".join(text.split())


# perf20a: constant vocabularies canonicalised once.
_UNBOOKED_CANONS = frozenset(_leet_canon(v) for v in (
    "unknown", "open", "pending", "unbooked", "void",
    "cancelled", "canceled"))
_WIN_CANONS = frozenset(
    _leet_canon(v) for v in ("win", "won", "profit"))
_LOSS_CANONS = frozenset(
    _leet_canon(v) for v in ("loss", "lost", "lose"))


def _finite(value) -> float | None:
    """Finite float or None — a corrupt read is absent data,
    never a number that poisons an aggregate or renders +nanR.
    Stored numerics only: bool is not 1.0, a string is not a
    number a journal ever wrote, and a lying subclass's
    __float__ never dresses a loss as a win."""
    if type(value) is float:
        # perf22b: exact-float hot path, same finite rule.
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            return float(value)
        except OverflowError:
            return None
    if isinstance(value, bool) or not isinstance(
            value, (int, float, decimal.Decimal,
                    fractions.Fraction)):
        return None
    if type(value) is decimal.Decimal \
            and not value.is_finite():
        return None
    try:
        v = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value)) \
            if isinstance(value, int) else float(value)
    except OverflowError:      # 10**400 is absent, never a crash
        return None
    if not math.isfinite(v):
        return None
    if type(value) in (decimal.Decimal, fractions.Fraction) \
            and v != 0.0:
        # Hair dress (jrnl11b): exact Decimal/Fraction just
        # under the 0.005 win floor floated to exactly
        # 0.005 and minted a win.  Step one ulp toward the
        # exact value so thresholds judge the exact side.
        exact = fractions.Fraction(value)
        approx = fractions.Fraction(v)
        if exact == fractions.Fraction(
                decimal.Decimal(repr(v))):
            pass  # exact decimal the float spells (0.005)
        elif exact < approx:
            v = math.nextafter(v, -math.inf)
        elif exact > approx:
            v = math.nextafter(v, math.inf)
    return v


#: Rendered magnitudes past this are corrupt, not numbers:
#: a 1e308 total formats as a 309-digit lie.
_MAX_RENDER = 1e15
_MAX_COUNT = 10 ** 12


def _bounded(value, lo=None, hi=None):
    v = _finite(value)
    if v is None or abs(v) > _MAX_RENDER:
        return None
    if lo is not None and v < lo:
        return None
    if hi is not None and v > hi:
        return None
    return v


def _one_line(value, cap=200) -> str:
    # perf21b: exact-str labels repeat (playbook/reason);
    # the redact word-scan is pure per (text, cap).
    if type(value) is str and len(value) <= 256:
        return _one_line_cached(value, cap)
    return _one_line_uncached(value, cap)


@functools.lru_cache(maxsize=8192)
def _one_line_cached(value: str, cap: int) -> str:
    return _one_line_uncached(value, cap)


def _one_line_uncached(value, cap=200) -> str:
    """Plain-text single line: control / line-separator chars
    become spaces, length capped — a label never injects a
    forged report line or floods the message."""
    try:
        raw = str.__str__(value) if isinstance(value, str) \
            else str(value)
    except (Exception, SystemExit):  # noqa: BLE001
        raw = "?"  # evil __str__ (risk10c); KI propagates
    raw = _redact_secrets(raw)
    text = "".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029"
        else " " for ch in raw)
    text = " ".join(text.split())
    if len(text) > cap:
        cut = text[:cap]
        # Never reveal a partial token at the cap (tg9c).
        if cut and not cut[-1].isspace() \
                and not text[cap].isspace() \
                and " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        return cut.rstrip()
    return text


# perf21b: per-key/per-row set literals hoisted to
# constants and key token/squash verdicts memoized —
# _unbooked_row runs on every trade row in every
# recap/stats/scan pass and rebuilt them all per key.
_HALT_FLAG_VOCAB = frozenset({
    "halt", "halted", "stopped", "paused", "sidelined",
    "shutdown", "barred", "banned", "quarantined",
    "deactivated", "disputed", "unreconciled"})
_REVIEW_FLAG_VOCAB = frozenset({
    "flag", "pending", "required", "needs", "manual"})
_R_TWIN_VOCAB = frozenset({
    "net", "total", "multiple", "realized", "closed",
    "final", "return"})
_PNL_TWIN_VOCAB = frozenset({"pnl", "profit"})
_UNBOOKED_DECLARED_VOCAB = frozenset({
    "unknown", "unbooked", "void", "cancelled",
    "canceled", "pending", "open", "opened", "unclosed"})
_BOOKED_TOKENS = frozenset({"booked", "settled", "confirmed"})
_HALT_SQUASH_WORDS = (
    "needsreview", "halted", "killswitch", "manualreview",
    "sidelined", "shutdown", "quarantined",
    "flagforreview", "reviewpending", "unreconciled",
    "disputed")
_R_NET_TOKENS = frozenset({"r", "net"})
_PNL_MONEY_TOKENS = frozenset({"pnl", "money"})
_OUTCOME_TOKENS = frozenset({
    "outcome", "settlement", "status", "state"})
_UNBOOKED_VALUE_TOKENS = frozenset({
    "unknown", "unbooked", "void", "cancelled",
    "canceled", "pending", "sidelined", "shutdown",
    "barred", "halted", "halt", "paused", "stopped",
    "disputed", "unreconciled"})
_OUTCOME_UNBOOKED_TOKENS = frozenset({
    "unknown", "open", "pending", "unbooked", "void",
    "cancelled", "canceled"})
_WIN_TOKENS = frozenset({"win", "won", "profit"})
_LOSS_TOKENS = frozenset({"loss", "lost", "lose"})


@functools.lru_cache(maxsize=8192)
def _key_tokens_set(text: str) -> frozenset:
    return frozenset(_key_tokens(text))


@functools.lru_cache(maxsize=8192)
def _key_squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _canon(text))


@functools.lru_cache(maxsize=8192)
def _alpha_squash_cached(key: str) -> str:
    return re.sub(r"[^a-z]", "", key.lower())


_LOSS_ALPHA = frozenset({
    "loss", "losses", "lossusd", "lossescount", "losscount"})
_WIN_ALPHA = frozenset({
    "win", "wins", "winusd", "winsusd", "winscount",
    "wincount"})


def _unbooked_row(row: dict) -> bool:
    """A trade row declaring itself unbooked/unknown, or
    whose declared outcome contradicts its R sign (risk8c:
    booked=False / outcome="unknown" wore Win% 100)."""
    for key in ("booked", "settled", "confirmed"):
        if key in row and row.get(key) is not True \
                and row.get(key) is not None:
            return True
    for key in ("unbooked", "pending", "void", "cancelled",
                "canceled"):
        value = row.get(key)
        if value is None or value is False:
            continue
        try:
            flagged = value != 0
        except (Exception, SystemExit):  # noqa: BLE001
            return True  # evil __eq__ (risk9c): unproven
        if flagged:
            return True
    # Corrupt economics (risk12c): r_net={"value": -5} /
    # r_net=10**400 / pnl_money=10**400 graded clean with
    # the corrupt leg silently dropped from the totals.
    for _key in ("r_net", "pnl_money"):
        _econ = row.get(_key)
        if isinstance(_econ, (dict, list, tuple, set,
                              frozenset, collections.deque, collections.ChainMap,
                              MappingProxyType)) or \
                type(_econ).__name__ == "generator" or \
                (type(_econ) is int
                 and abs(_econ) > 10 ** 15) or \
                (type(_econ) in (decimal.Decimal,
                                 fractions.Fraction)
                 and _finite(_econ) is None):
            return True
    # Mirror-as-owner / callback-reset authority in a
    # trade row (risk12c) is never a clean grade.
    # Phrase dissent (risk12c): note="account blown" /
    # reason="lost money" / losses=6 beside a graded win.
    # Contradiction first: it materialises generator
    # evidence the authority walk would otherwise consume.
    if _contradiction_fields(row):
        return True
    if _authority_fields(row):
        return True
    # Dressed-loss synonyms (jrnl13b): win/is_win/
    # profitable/green/healthy/passed/success/counted=
    # False, verdict="L"/"\U0001f4c9", outcome=-1 beside a
    # booked win minted 100%; agreeing mirrors stand.
    _sign13 = _finite(row.get("r_net"))
    if _sign13 is None or abs(_sign13) < 0.005:
        _sign13 = _finite(row.get("pnl_money"))
    for _k, _v in dict.items(row):
        if not isinstance(_k, str):
            continue
        _sq = re.sub(r"[^a-z0-9]", "",
                     _canon(str.__str__(_k)))
        # Reader14b: filled/executed/valid=False family.
        if _claim_dissent(_k, _v):
            return True
        if _sq in ("verdict", "outcome", "result",
                   "status", "grade", "call") \
                and _sign13 is not None \
                and abs(_sign13) >= 0.005:
            if type(_v) in (int, float) and (
                    _v < 0) != (_sign13 < 0) and _v != 0:
                return True
            if isinstance(_v, (str, bytes, bytearray)):
                _vt = (bytes(_v).decode("utf-8", "replace")
                       if isinstance(_v, (bytes, bytearray))
                       else str.__str__(_v)).strip()
                if _vt in ("\U0001f4c9", "\U0001f534") \
                        and _sign13 > 0:
                    return True
                if _vt in ("\U0001f4c8", "\U0001f7e2") \
                        and _sign13 < 0:
                    return True
                if _vt.casefold() == "l" and _sign13 > 0:
                    return True
                if _vt.casefold() == "w" and _sign13 < 0:
                    return True
    for _k, _v in row.items():
        if isinstance(_k, str) and isinstance(
                _v, (str, bytes, bytearray)) \
                and _k not in ("playbook", "symbol",
                               "instrument", "alert_id"):
            # Phrase dissent in any prose slot (jrnl12b),
            # not only note/reason-shaped keys.
            if _phrase_dissent(_v):
                return True
            _text = _canon(str.__str__(_v))
            for _m in re.finditer(
                    r"\b(?:drawdown|dd)\b[^0-9]{0,12}?"
                    r"([0-9]+(?:\.[0-9]+)?)\s*"
                    r"(?:%|percent\b|per cent\b)", _text):
                if float(_m.group(1)) >= 15:
                    return True
    # Economics twins (jrnl9b): "pnl"/"r_multiple" twins
    # contradicting pnl_money/r_net are a second read.
    _pnl_main = _finite(row.get("pnl_money"))
    _r_main = _finite(row.get("r_net"))
    for _key in ("pnl", "profit", "realized_pnl"):
        if row.get(_key) is not None:
            _twin = _finite(row.get(_key))
            if _twin is None or (
                    _pnl_main is not None
                    and abs(_twin) >= 0.005
                    and abs(_pnl_main) >= 0.005
                    and (_twin > 0) != (_pnl_main > 0)):
                return True
    if row.get("r_multiple") is not None:
        _twin_r = _finite(row.get("r_multiple"))
        if _twin_r is None or (
                _r_main is not None
                and abs(_twin_r - _r_main) > 0.011):
            return True
    # Synonym twins (jrnl10b): net_pnl/total_r beside the
    # honest fields, halt/stopped flags, foreign-scale
    # money, and a declared loser beside a graded win are
    # second reads — unproven, never green.
    if _foreign_money(row):
        return True
    for _k, _v in row.items():
        if not isinstance(_k, str) or _v is None:
            continue
        _voc = _vocab(_k)
        if _voc & _HALT_FLAG_VOCAB \
                or ("review" in _voc and _voc
                    & _REVIEW_FLAG_VOCAB) \
                and not (isinstance(_v, str)
                         and not str.__str__(_v).strip()) \
                and _flagged_value(_v):
            return True
        if _k not in ("r_net", "r_multiple") \
                and "r" in _voc and _voc & _R_TWIN_VOCAB:
            _twin = _finite(_v)
            if _twin is None or (_r_main is not None
                                 and abs(_twin - _r_main)
                                 > 0.011):
                return True
        if _k not in ("pnl_money", "pnl", "profit",
                      "realized_pnl") \
                and _voc & _PNL_TWIN_VOCAB:
            _twin = _finite(_v)
            if _twin is None or (
                    _pnl_main is not None
                    and abs(_twin) >= 0.005
                    and abs(_pnl_main) >= 0.005
                    and (_twin > 0) != (_pnl_main > 0)):
                return True
    # Affix count/win-rate twins (jrnl12b): win_rate2=0 /
    # losses2=5 / wins_usd=0 beside a booked win minted
    # 100%; agreeing twins are the same fact.
    _sign0 = _r_main if _r_main is not None and abs(
        _r_main) >= 0.005 else _pnl_main if _pnl_main \
        is not None and abs(_pnl_main) >= 0.005 else None
    if _sign0 is not None:
        for _k, _v in row.items():
            if not isinstance(_k, str) or _v is None:
                continue
            _voc = _vocab(_k)
            _num = _finite(_v)
            if _num is None:
                continue
            if {"win", "rate"} <= _voc and abs(
                    _num - (100.0 if _sign0 > 0 else 0.0)
            ) > 0.51:
                return True
            _alpha = _alpha_squash_cached(_k) \
                if len(_k) <= 128 else re.sub(
                    r"[^a-z]", "", _k.lower())
            if _alpha in _LOSS_ALPHA \
                    and _num != (0 if _sign0 > 0 else 1):
                return True
            if _alpha in _WIN_ALPHA \
                    and _num != (1 if _sign0 > 0 else 0):
                return True
    # Verdict synonym fields (jrnl11b): verdict/grade/
    # classification/call beside exact outcome, in plural/
    # reversed/small-caps/double-encoded dress, declaring
    # the opposite result — unproven, never green.
    if _foreign_population(row):
        return True
    _pnl_sign = _pnl_main if _pnl_main is not None \
        and abs(_pnl_main) >= 0.005 else None
    for _k, _v in row.items():
        if not isinstance(_k, str) or not isinstance(
                _v, (str, bytes, bytearray)):
            continue
        if not (_vocab(_k) & _VERDICT_KEYS):
            continue
        _declared = _vocab(
            bytes(_v).decode("utf-8", "replace")
            if isinstance(_v, (bytes, bytearray)) else _v)
        if _declared & _UNBOOKED_DECLARED_VOCAB:
            return True
        _sign = _r_main if _r_main is not None \
            and abs(_r_main) >= 0.005 else _pnl_sign
        if _sign is not None and (
                _declared & _WIN_VOCAB and _sign < 0
                or _declared & _LOSS_VOCAB and _sign > 0):
            return True
    for _key in ("outcome", "result", "status", "state"):
        _declared = _vocab(row.get(_key))
        if _r_main is not None and abs(_r_main) >= 0.005 \
                and (_declared & _WIN_VOCAB and _r_main < 0
                     or _declared & _LOSS_VOCAB
                     and _r_main > 0):
            return True
    # Compound dress (risk10c): is_booked=False,
    # settlement_status="unknown", outcome="unknown_outcome",
    # r_net_total=-5 beside r_net=+2 and a halted /
    # needs_review_flag compound all graded clean — the
    # exact-name reads never saw the second claim.
    for _k, _v in row.items():
        if not isinstance(_k, str):
            continue
        _tokens = _key_tokens_set(str.__str__(_k))
        _squash = _key_squash(str.__str__(_k))
        if _tokens & _BOOKED_TOKENS \
                and "unbooked" not in _tokens \
                and _v is not True and _v is not None:
            return True
        if any(w in _squash for w in _HALT_SQUASH_WORDS) \
                and _flagged_value(_v):
            return True
        if _tokens >= _R_NET_TOKENS and _k != "r_net" \
                and _v is not None:
            _twin = _finite(_v)
            if _twin is None or (_r_main is not None
                                 and abs(_twin - _r_main)
                                 > 0.011):
                return True
        if _tokens >= _PNL_MONEY_TOKENS \
                and _k != "pnl_money" and _v is not None:
            _twin = _finite(_v)
            if _twin is None or (
                    _pnl_main is not None
                    and abs(_twin) >= 0.005
                    and abs(_pnl_main) >= 0.005
                    and (_twin > 0) != (_pnl_main > 0)):
                return True
        if _tokens & _OUTCOME_TOKENS and isinstance(
                          _v, (str, bytes, bytearray)):
            _vtext = (bytes(_v).decode("utf-8", "replace")
                      if isinstance(_v, (bytes, bytearray))
                      else str.__str__(_v))
            _vtokens = _key_tokens_set(_vtext)
            if _vtokens & _UNBOOKED_VALUE_TOKENS:
                return True
    # Nested economics/halt evidence (risk10c):
    # {"detail": {"r_net": -5, "halted": True}} beside a
    # clean top row is a second read of the trade.
    for _k, _v in row.items():
        if isinstance(_v, (bytes, bytearray)):
            # Bytes economics/halt evidence (risk11c:
            # detail=b'{"r_net": -5}' graded clean).  Any
            # embedded r_net claim is a second read.
            _text = bytes(_v).decode("utf-8", "replace")
            if "r_net" in _text or _contradiction_fields(
                    {_k: _text}):
                return True
        if isinstance(_v, (dict, list, tuple, set,
                           frozenset, collections.deque, collections.ChainMap,
                           MappingProxyType)) or \
                type(_v).__name__ == "generator":
            # Generator/set detail (risk12c) was dropped
            # for being the wrong container shape.
            if _contradiction_fields({_k: _v}):
                return True
            if type(_v).__name__ == "generator":
                continue
            _stack = [_v]
            _seen = 0
            while _stack:
                _seen += 1
                if _seen > 10000:
                    return True
                _cur = _stack.pop()
                # Tuple/list pair dress (reader14b):
                # detail=[("filled", False)] is the claim.
                if isinstance(_cur, (list, tuple)) \
                        and len(_cur) == 2 \
                        and isinstance(_cur[0], str) \
                        and _claim_dissent(
                            _cur[0], _cur[1]):
                    return True
                if isinstance(_cur, collections.ChainMap):
                    # Every layer (journal15b), shadowed
                    # dissent included.
                    _stack.extend(
                        dict(_m) for _m in list(_cur.maps)[:16]
                        if isinstance(_m, (dict,
                                           MappingProxyType)))
                elif isinstance(_cur, dict) or type(
                        _cur) is MappingProxyType:
                    # Nested wrapper claims (jrnl11b):
                    # {"detail": {"verdict": "loss"}} /
                    # currency / source dissent is a second
                    # read of the trade.
                    if _foreign_money(dict(_cur)) or \
                            _foreign_population(dict(_cur)):
                        return True
                    if _flagged_value(
                            dict(_cur).get("needs_review")):
                        return True
                    for _nk, _nv in dict.items(
                            dict(_cur)):
                        if _claim_dissent(_nk, _nv):
                            return True
                        if isinstance(_nv, str) and \
                                _phrase_dissent(_nv):
                            return True
                        if isinstance(_nk, str) \
                                and isinstance(_nv, str) \
                                and _vocab(_nk) & \
                                _VERDICT_KEYS:
                            _decl = _vocab(_nv)
                            _sign = _r_main if \
                                _r_main is not None and \
                                abs(_r_main) >= 0.005 else \
                                _pnl_main if _pnl_main \
                                is not None and abs(
                                    _pnl_main) >= 0.005 \
                                else None
                            if _decl \
                                    & _UNBOOKED_DECLARED_VOCAB \
                                    or (
                                    _sign is not None and (
                                        _decl & _WIN_VOCAB
                                        and _sign < 0
                                        or _decl & _LOSS_VOCAB
                                        and _sign > 0)):
                                return True
                        if _nk == "r_net" and _nv is not None:
                            _twin = _finite(_nv)
                            if _twin is None or (
                                    _r_main is not None
                                    and abs(_twin - _r_main)
                                    > 0.011):
                                return True
                        if isinstance(_nv, (
                                dict, list, tuple, set,
                                frozenset, collections.deque, collections.ChainMap,
                                MappingProxyType)):
                            _stack.append(_nv)
                elif isinstance(_cur, str):
                    # Container bare-string dissent (jrnl12b):
                    # detail={"loss"} / [("verdict","loss")] /
                    # a generator yielding the phrase, flattened
                    # by the snapshot, is the claim it names.
                    if _phrase_dissent(_cur):
                        return True
                    _decl = _vocab(_cur)
                    _sign = _r_main if _r_main is not None \
                        and abs(_r_main) >= 0.005 else \
                        _pnl_main if _pnl_main is not None \
                        and abs(_pnl_main) >= 0.005 else None
                    _bare = re.sub(
                        r"[^a-z0-9]", "",
                        _canon(str.__str__(_cur))
                    ).rstrip("0123456789")
                    if _sign is not None and (
                            _bare in _LOSS_VOCAB
                            and _sign > 0
                            or _bare in _WIN_VOCAB
                            and _sign < 0):
                        return True
                    if _bare in _UNBOOKED_DECLARED_VOCAB:
                        return True
                elif isinstance(_cur, list):
                    _stack.extend(list.__getitem__(
                        _cur, slice(None)))
                elif isinstance(_cur, tuple):
                    _stack.extend(tuple.__getitem__(
                        _cur, slice(None)))
                elif isinstance(_cur, collections.deque):
                    _stack.extend(
                        collections.deque.__getitem__(
                            _cur, i) for i in range(min(
                                collections.deque.__len__(
                                    _cur), 1000)))
                elif isinstance(_cur, (set, frozenset)):
                    _stack.extend(list(
                        set.__iter__(_cur)
                        if isinstance(_cur, set)
                        else frozenset.__iter__(_cur)))
    outcome = row.get("outcome")
    if isinstance(outcome, str):
        canon = _leet_canon(outcome)
        if canon in _UNBOOKED_CANONS:
            return True
        _otokens = _key_tokens_set(str.__str__(outcome))
        if _otokens & _OUTCOME_UNBOOKED_TOKENS:
            return True
        r_value = _finite(row.get("r_net"))
        if r_value is not None and (
                _otokens & _WIN_TOKENS
                and r_value <= 0
                or _otokens & _LOSS_TOKENS
                and r_value >= 0
                or 
                canon in _WIN_CANONS
                and r_value <= 0
                or canon in _LOSS_CANONS
                and r_value >= 0):
            return True
    return False


def _evil_flag(value) -> bool:
    """A flag whose comparison raises (risk9c SystemExit
    __eq__): the row is corrupt evidence, never graded."""
    if value is None or value is False or value is True:
        return False
    try:
        _ = value != 0
    except (Exception, SystemExit):  # noqa: BLE001
        return True
    return False


def _deep_plain(value, depth=0):
    """Bounded plain deep copy (jrnl11b TOCTOU): a nested
    wrapper shared with the caller could be mutated after
    the snapshot judged it."""
    if depth > 8:
        # Unreadable depth is dissent risk, never clean
        # absence (jrnl12b junk-flood/container dress).
        return [{"needs_review": True}]
    if isinstance(value, collections.ChainMap):
        # Every layer plain (journal15b); a shadowed
        # differing value is two voices.
        plain = {}
        for _map in list(value.maps)[:16]:
            if not isinstance(_map, (dict,
                                     MappingProxyType)):
                plain["needs_review"] = True
                continue
            for k, v in dict.items(dict(_map)):
                if not isinstance(k, str):
                    continue
                key = str.__str__(k)
                item = _deep_plain(v, depth + 1)
                if key in plain and plain[key] != item:
                    plain["needs_review"] = True
                elif key not in plain:
                    plain[key] = item
        return plain
    if isinstance(value, dict) or type(
            value) is MappingProxyType:
        plain = {}
        _items = dict.items(value) \
            if isinstance(value, dict) \
            else dict.items(dict(value))
        for k, v in _items:
            if not isinstance(k, str):
                continue
            key = str.__str__(k)
            item = _deep_plain(v, depth + 1)
            # Duplicate stored key (reader14b): a str-
            # subclass twin carrying a different value is
            # two voices, never the last overwrite.
            if key in plain and plain[key] != item:
                plain["needs_review"] = True
            plain[key] = item
        return plain
    if isinstance(value, (list, tuple)):
        items = list.__getitem__(value, slice(None)) \
            if isinstance(value, list) else \
            tuple.__getitem__(value, slice(None))
        plain_items = [_deep_plain(v, depth + 1)
                       for v in items[:1001]]
        if len(items) > 1001:
            # Flood past the cap (jrnl12b): the unread tail
            # is unreadable dissent, never a clean grade.
            plain_items.append({"needs_review": True})
        return plain_items
    if isinstance(value, (set, frozenset,
                          collections.deque)) or \
            type(value).__name__ == "generator":
        # Generator evidence materialised once (risk12c),
        # never consumed by the first scan and empty for
        # the second.
        try:
            # Stored items (journal14b): a lying set
            # iterated ["win"] over stored dissent.
            if isinstance(value, (set, frozenset)):
                items = list(
                    set.__iter__(value)
                    if isinstance(value, set)
                    else frozenset.__iter__(value))[:1002]
            else:
                items = list(value)[:1002]
        except (Exception, SystemExit):  # noqa: BLE001
            return [{"needs_review": True}]
        plain_items = [_deep_plain(v, depth + 1)
                       for v in items[:1001]]
        if len(items) > 1001 or not items:
            # Exhausted generator (jrnl12b): the first
            # reader consumed the dissent; unreadable.
            plain_items.append({"needs_review": True})
        return plain_items
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, int) and not isinstance(
            value, bool):
        return int.__int__(value)
    return value


# perf21b: known-field tuple hoisted out of the per-row
# snapshot (rebuilt for every trade row).
_KNOWN_ROW_FIELDS = (
    "alert_id", "ticket", "playbook",
    "direction", "entry", "exit", "r_net",
    "pnl_money", "stop", "volume",
    "risk_money", "hold_bars", "reason",
    "opened_ts", "closed_ts", "needs_review",
    "symbol", "instrument", "booked",
    "settled", "confirmed", "unbooked",
    "pending", "void", "cancelled",
    "canceled", "outcome", "status", "state",
    "kind", "type", "pnl", "profit",
    "realized_pnl", "r_multiple", "oos_trades",
    "oos_return_pct", "oos_total_r", "oos_pf",
    "variant", "source")


def _dict_rows(rows, measured: bool = False) -> list[dict]:
    """Trade rows only — a junk entry is not a trade and must
    not inflate the count or render as one.  A dict subclass
    is materialised once into a plain dict (memoised by
    identity, so an aliased row stays one object): a lying
    ``get`` must not answer r_net one way for the win count
    and another for the total."""
    out, memo = [], {}

    def _standin(source) -> dict:
        # The unproven stand-in keeps the row's open-state
        # declaration (battery77 B, jrnl7b): collapsing a
        # status="open" row to a bare needs_review marker
        # erased WHY it was excluded — the recap then graded
        # the marker itself as an unknown-R trade and never
        # named the open row.  Economics stay erased.
        row = {"needs_review": True}
        try:
            stored = {str.__str__(k): str.__str__(v)
                      for k, v in dict.items(source)
                      if isinstance(k, str)
                      and isinstance(v, str)}
        except (Exception, SystemExit):  # noqa: BLE001
            stored = {}
        if _open_state_row(stored):
            row["status"] = "open"
        # Identity only (journal14b): a dressed duplicate
        # stand-in merges with its clean twin in dedupe
        # instead of counting as a second trade.
        for _id_key in ("alert_id", "ticket"):
            _id_val = dict.get(source, _id_key) \
                if isinstance(source, dict) else None
            if isinstance(_id_val, (str, int)) \
                    and not isinstance(_id_val, bool):
                row[_id_key] = _id_val
        return row

    def _snapshot(r):
        _restore_canonical()
        if id(r) in memo:
            return memo[id(r)]
        try:
            plain = {}
            _known = _KNOWN_ROW_FIELDS
            # perf22b: one stored-items copy serves both
            # respelling scans and the snapshot loop (the
            # scans only read keys; identical verdicts).
            # Stored items only (reader14b): dict.copy
            # honours a lying keys() and dropped a stored
            # filled=False beside the win.
            _stored = dict(dict.items(r))
            if _respelled_keys(_stored, _known) \
                    or _leet_respelled(_stored, _known):
                # A respelled twin field ("r_nеt"=-5 beside
                # r_net=+1) is a second read of the row
                # (risk7c): economics unknown, never graded
                # on the exact spelling alone.
                memo[id(r)] = _standin(r)
                return memo[id(r)]
            for k, v in _stored.items():
                if not isinstance(k, str):
                    continue
                key = str.__str__(k)
                if isinstance(v, str):
                    v = str.__str__(v)
                elif isinstance(v, float):
                    v = float.__float__(v)
                elif isinstance(v, int) \
                        and not isinstance(v, bool):
                    v = int.__int__(v)
                # perf21b: exact scalars are already plain
                # (v was just exact-ified above).
                item = v if type(v) in (
                    str, int, float, bool, type(None)) \
                    else _deep_plain(v)
                # Duplicate stored key (reader14b): a str-
                # subclass twin (filled=False beside
                # filled=True, r_net=-5 beside +2) minted
                # on whichever value overwrote last.
                if key in plain and plain[key] != item:
                    memo[id(r)] = _standin(r)
                    return memo[id(r)]
                plain[key] = item
            if _evil_flag(plain.get("needs_review")):
                # Economics unproven, never graded.
                plain = _standin(plain)
            elif _unbooked_row(plain):
                if measured:
                    # A measured-OOS row's status IS its
                    # verdict (b79c): "FAILED walk-forward
                    # — shadow only, frozen" collapsed to a
                    # bare needs_review stand-in and the
                    # report rendered the FAILED sleeve as
                    # "?" — dissent erased, not named.  The
                    # verdict text alone keeps the row (the
                    # render loop judges PASS/FAIL against
                    # the numbers); any OTHER unbooked
                    # trigger (halted/booked=False/twins)
                    # marks the status unproven while the
                    # sleeve identity stays on the record.
                    rest = {
                        k: v for k, v in plain.items()
                        if not (isinstance(k, str)
                                and _vocab(k)
                                & _VERDICT_KEYS)}
                    if _unbooked_row(rest):
                        plain = dict(plain)
                        plain["status"] = (
                            "status unproven "
                            "(contradicts numbers)")
                else:
                    plain = _standin(plain)
            memo[id(r)] = plain
        except (Exception, SystemExit):  # noqa: BLE001
            memo[id(r)] = _standin(r)
        return memo[id(r)]

    # Stored members win over a lying list/tuple subclass
    # __iter__ (risk9c: stored -5R loss, iterated +2R win);
    # a generator is real input, consumed once — returning
    # [] hid its late loss rows behind "no closed trades".
    if isinstance(rows, list):
        rows = list.__getitem__(rows, slice(None))
    elif isinstance(rows, tuple):
        rows = list(tuple.__getitem__(rows, slice(None)))
    elif rows is None:
        return []
    elif isinstance(rows, (str, bytes, dict, set, frozenset,
                           MappingProxyType)):
        # A single trade dict / unordered set is not an
        # empty book (jrnl10b): named needs-review, never
        # "no closed trades" over a hidden loss.
        return [{"needs_review": True}]
    else:
        # Snapshot AS YIELDED (jrnl9b TOCTOU): materialising
        # the generator first let a later yield mutate an
        # already-yielded loss row into a win before the
        # snapshot phase ever read it.
        _count_seen = 0
        try:
            for _item in rows:
                _count_seen += 1
                if _count_seen > 100_000:
                    out.append({"needs_review": True})
                    break
                if isinstance(_item, dict):
                    out.append(_snapshot(_item))
        except (Exception, SystemExit):  # noqa: BLE001
            # Forged stream raising SystemExit (risk9c):
            # unproven stand-in, never an empty green book.
            # KeyboardInterrupt propagates.
            return [{"needs_review": True}]
        return out
    for r in rows:
        if isinstance(r, dict):
            out.append(_snapshot(r))
    return out


def _copy_rows(rows) -> list[dict]:
    """Copies for caller-owned lists: mutating a returned
    trade must never rewrite the journal index cache (or a
    journal record) it was read from."""
    return [dict(r) for r in _dict_rows(rows)]


def _exact_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        plain = int.__int__(value)
        return plain if abs(plain) <= _MAX_COUNT else None
    if isinstance(value, float):
        plain_f = float.__float__(value)
        if math.isfinite(plain_f) and plain_f.is_integer() \
                and abs(plain_f) <= _MAX_COUNT:
            return int(plain_f)
    return None


def _count(value) -> int | None:
    n = _exact_int(value)
    return n if n is not None and n >= 0 else None


#: Underscore that can open/close emphasis: one NOT flanked by
#: alphanumerics on both sides.  Intraword underscores
#: (``fvg_limit``, paths) cannot form CommonMark emphasis, and
#: escaping them (``fvg\\_limit``) broke grep/readability of
#: registry names in the report/recap and plain-text stdout.
_MD_UNDERSCORE_RE = re.compile(r"(?<![^\W_])_|_(?![^\W_])")


def _md(value) -> str:
    """One markdown cell/line fragment: pipes and newlines in a
    label must not break the table or inject headings."""
    text = _one_line(value)
    text = (text.replace("\\", "\\\\").replace("|", "\\|")
            .replace("[", "\\[").replace("]", "\\]")
            .replace("`", "'").replace("<", "‹")
            .replace(">", "›").replace("*", "\\*")
            .replace("~", "\\~"))
    text = _MD_UNDERSCORE_RE.sub(r"\\_", text)
    # A label opening =/+/-/@ is a spreadsheet formula when
    # the rendered table is pasted into a sheet, never a name.
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _side(direction) -> str:
    # Exact int only: 1.0 / True / "1" are not a journal side.
    if type(direction) is not int:
        return "FLAT?"
    return "LONG" if direction == 1 else \
        "SHORT" if direction == -1 else "FLAT?"


def _trading_day_of_ts(value) -> str | None:
    """NY trading-day iso date of a journal stamp, or None.

    Day surfaces key on the trading day (18:00 ET open), never
    the UTC calendar date: UTC midnight splits the evening
    session and Sunday evening is already Monday (dayroll
    lane 2026-12-13)."""
    ts = _parse_ts(value)
    if ts is None:
        return None
    from ..live.market_hours import trading_day
    day = trading_day(ts)
    return day.isoformat() if day is not None else None


def _ts_key(trade):
    """Chronological sort key: string order across timezone
    spellings is not time order (01:00+02:00 precedes
    00:30Z but sorts after it), so recent-trade windows
    picked the wrong tail.  Unparseable stamps sort last."""
    ts = trade.get("closed_ts") if isinstance(trade, dict) else None
    parsed = _parse_ts(ts)
    if parsed is None:
        return (1, 0.0, ts if isinstance(ts, str) else "")
    return (0, parsed.timestamp(), "")


def _flagged_value(value) -> bool:
    if value is None or value is False:
        return False
    try:
        return value != 0
    except (Exception, SystemExit):  # noqa: BLE001
        return True  # evil __eq__ (risk9c): flagged


def _r_of(row) -> float | None:
    return _finite(row.get("r_net")) if isinstance(row, dict) else None


def _use_index(journal) -> bool:
    """True when the journal's incremental index is ready to
    answer — the fast path.  Refreshes it first (incremental:
    only bytes appended since the last refresh).  A journal
    without an index, or one still building it, answers False
    and the caller runs the exact old full scan."""
    refresh = getattr(journal, "refresh_index", None)
    if not callable(refresh):
        return False
    try:
        refresh()
    except (Exception, SystemExit):  # noqa: BLE001
        # to the full scan
        return False
    return getattr(journal, "index_ready", False) is True


def _index_call(journal, name):
    """(ok, value) from an index method: a missing/raising/
    junk-returning index is NOT an empty book — the caller
    falls back to the exact scan instead of reporting air."""
    fn = getattr(journal, name, None)
    if not callable(fn):
        return False, None
    try:
        return True, fn()
    except (Exception, SystemExit):  # noqa: BLE001
        return False, None  # fall back to scan (risk9c)


def _idless_reemit_shape(t: dict) -> bool:
    if {"ticket", "score", "volume", "risk_money",
            "hold_bars", "opened_ts"} <= set(t):
        return False  # folded row: identity already decided
    stamp = t.get("closed_ts") or t.get("ts")
    if not stamp:
        return False
    return _finite(t.get("r_net")) is not None \
        or _finite(t.get("pnl_money")) is not None


def _dedupe_trades(trades: list[dict]) -> list[dict]:
    """One grade per duplicated row: an exact re-emit of a
    closed trade (same identity AND same economics/stamps)
    grades once.  A fresh open after a close reuses the id as
    a NEW trade (TradeBookFold's rule) — keying on
    alert_id + ticket + close stamp alone collapsed that
    second trade whenever both closes shared a stamp, so
    iter/index graded one trade the scan and PerformanceBook
    graded as two (battery34 id_reuse)."""
    seen, seen_ids, out = {}, set(), []
    seen_identity = {}
    for t in trades:
        if id(t) in seen_ids:   # same object listed twice: alias
            continue
        seen_ids.add(id(t))
        key = _trade_key(t)
        if key is None and _idless_reemit_shape(t):
            # Identityless exact re-emit (copy, not only
            # alias) is one trade, not a minted sample
            # (jrnl9b: idless/bool-id copies tripled wins).
            # Only a RAW row carrying a stamp and finite
            # economics can be a re-emit: bare unknown rows
            # are distinct trades (journal2), and folded
            # rows already passed the identity fold — two
            # identical anonymous journal closes are two
            # trades there (tradebook), never re-collapsed.
            try:
                key = ("idless", repr(sorted(
                    (str(k), repr(v)) for k, v in t.items())))
            except (Exception, SystemExit):  # noqa: BLE001
                key = None
        if key is not None:
            if key in seen:
                # Dressed duplicate (journal14b): the
                # second copy's dissent is not dropped
                # with its count — exactly once, unclean.
                if _flagged_value(t.get("needs_review")):
                    _idx = seen[key]
                    out[_idx] = dict(
                        out[_idx], needs_review=True)
                continue
            _identity = key[:2]
            if _identity in seen_identity:
                _idx = seen_identity[_identity]
                _kept = out[_idx]
                _standin = _flagged_value(
                    t.get("needs_review")) and \
                    t.get("r_net") is None and \
                    t.get("pnl_money") is None
                _kept_standin = _flagged_value(
                    _kept.get("needs_review")) and \
                    _kept.get("r_net") is None and \
                    _kept.get("pnl_money") is None
                if _standin and not _kept_standin:
                    out[_idx] = dict(
                        _kept, needs_review=True)
                    continue
                if _kept_standin and not _standin:
                    out[_idx] = dict(
                        t, needs_review=True)
                    seen[key] = _idx
                    continue
            _aid_seen = seen_identity.get(key[0])
            if _aid_seen is not None:
                _kept_key = _trade_key(out[_aid_seen])
                if _kept_key is not None and \
                        _kept_key[2:] == key[2:]:
                    # Same alert + economics, dressed
                    # ticket (journal14b): one trade.
                    out[_aid_seen] = dict(
                        out[_aid_seen],
                        needs_review=True)
                    continue
            seen[key] = len(out)
            seen_identity.setdefault(_identity, len(out))
            seen_identity.setdefault(key[0], len(out))
        out.append(t)
    return out


def _canon_num(value):
    v = _finite(value)
    if v is not None:
        return ("n", v + 0.0)       # 100 == 100.0, -0.0 == 0.0
    if value is None:
        return ("missing",)
    return ("junk", type(value).__name__, _one_line(value, 64))


def _canon_ts(value):
    if type(value) is str and len(value) <= 64:
        return _canon_ts_cached(value)
    return _canon_ts_uncached(value)


@functools.lru_cache(maxsize=8192)
def _canon_ts_cached(value: str):
    return _canon_ts_uncached(value)


def _canon_ts_uncached(value):
    parsed = _parse_ts(value)
    if parsed is not None:
        return ("ts", parsed.astimezone(timezone.utc).isoformat())
    if value is None:
        return ("missing",)
    return ("junk", type(value).__name__, _one_line(value, 64))


_AID_DIGITS_RE = re.compile(r"\+?(\d{1,19})(?:\.0+)?")


def _trade_key(t: dict):
    """Canonical identity+economics key, or None for a no-id
    row.  Respelled duplicates grade once: Z vs +02:00 stamps
    of one instant, 100 vs 100.0, ticket 1 vs "1", playbook
    whitespace.  Zero is not missing — ``value or ""``
    collapsed r_net=0/pnl=0 into absent and dropped the
    second, distinct trade."""
    aid = t.get("alert_id")
    if isinstance(aid, bool) or aid is None \
            or not isinstance(aid, (str, int, float)) \
            or (isinstance(aid, float)
                and not math.isfinite(aid)) or not str(aid):
        return None
    ticket = t.get("ticket")
    if type(ticket) is str and ticket.strip().isascii() \
            and ticket.strip().isdigit() \
            and len(ticket.strip()) <= 19:
        # perf21b: plain digit ticket — sci/hex/bin/oct
        # dress cannot match digits alone and the canon
        # label is the digits; float() is the same read.
        ticket = float(ticket.strip())
    elif isinstance(ticket, str) and ticket.strip():
        # Scientific/hex dress (jrnl10b): "9e0"/"0x9" is
        # ticket 9, never a second sample.
        _ttext = unicodedata.normalize(
            "NFKC", str.__str__(ticket)).strip()
        _sci = re.fullmatch(
            r"([0-9]{1,19})(?:\.0*)?[eE]\+?0+", _ttext)
        _hex = re.fullmatch(r"0[xX]([0-9a-fA-F]{1,16})",
                            _ttext)
        _bin = re.fullmatch(r"0[bB]([01]{1,60})", _ttext)
        _oct = re.fullmatch(r"0[oO]([0-7]{1,20})", _ttext)
        if _sci:
            ticket = int(_sci.group(1))
        elif _hex:
            ticket = int(_hex.group(1), 16)
        elif _bin:
            ticket = int(_bin.group(1), 2)
        elif _oct:
            ticket = int(_oct.group(1), 8)
        else:
            try:  # ticket 1 respelled "1"/"%31" is one ticket
                ticket = float(_canon_label(ticket))
            except ValueError:
                pass
    ticket_key = _canon_num(ticket) \
        if isinstance(ticket, (int, float)) \
        and not isinstance(ticket, bool) else (
            ("missing",) if ticket is None or ticket == ""
            else ("s", _one_line(ticket, 64)))
    direction = t.get("direction")
    # 1 / 1.0 / "+001" / "1.0" are one alert identity.
    if isinstance(aid, float) and math.isfinite(aid) \
            and float.__float__(aid).is_integer():
        aid_key = str(int(float.__float__(aid)))
    elif isinstance(aid, str) and (
            _aid_match := _AID_DIGITS_RE.fullmatch(
                str.__str__(aid).strip()
                if str.__str__(aid).isascii() else
                unicodedata.normalize(
                    "NFKC", str.__str__(aid)).strip())):
        # perf21b: one normalize + one fullmatch (was two
        # of each); ASCII strip is the NFKC identity here
        # only when the whole aid is ASCII.
        aid_key = str(int(_aid_match.group(1)))
    else:
        # Encoded id dress (journal14b): base85("a1") is
        # alert a1, never a minted second sample.
        _aid_variants = [
            v for v in _encoded14_variants(
                str.__str__(aid), _gate=False)
            if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v)]
        if _aid_variants:
            aid = min(_aid_variants)
        # Separator dress (jrnl10b): "a-1"/"a_1" is alert
        # a1 respelled, never a minted second sample.
        aid_key = re.sub(
            r"[^a-z0-9]+", "",
            "".join(_canon_label(aid).split()))
        aid_key = re.sub(r"([a-z])0+([0-9])", r"\1\2",
                         aid_key)
    return (
        aid_key, ticket_key,
        _canon_ts(t.get("closed_ts")),
        _canon_ts(t.get("opened_ts")),
        _canon_label(t.get("playbook") or "?"),
        direction if type(direction) is int
        else ("junk", type(direction).__name__,
              _one_line(direction, 32)),
        _canon_num(t.get("entry")), _canon_num(t.get("exit")),
        _canon_num(t.get("r_net")),
        _canon_num(t.get("pnl_money")),
        _canon_num(t.get("stop")), _canon_num(t.get("volume")),
        _canon_num(t.get("risk_money")),
        _canon_num(t.get("hold_bars")),
        _one_line(t.get("reason") or "", 64))


def iter_paper_trades(journal: TradeJournal) -> list[dict]:
    """Closed paper trades, each joined to its open record.

    Every record carries: alert_id, ticket, playbook, direction, score,
    entry, stop, volume, risk_money, exit, reason, pnl_money, r_net,
    hold_bars, opened_ts, closed_ts.  Sorted oldest-first.

    The journal's incremental index answers this in O(trades)
    when it is ready (the fold is the same one below, run once
    per record ever); otherwise one streaming pass over the
    journal (``iter_records``): the joined list is the only
    thing retained. Both paths fold through
    :class:`TradeBookFold` — a close with no open grades with
    playbook "?" (its money/R are real), duplicates grade
    once, first open wins — so index and scan agree on every
    stream, not only well-formed ones.
    """
    if _use_index(journal):
        ok_t, truncated = _index_call(
            journal, "index_closed_truncated")
        ok, rows = _index_call(journal, "index_closed_trades")
        if ok_t and truncated is False and ok \
                and isinstance(rows, (list, tuple)):
            trades = _dedupe_trades(_dict_rows(rows))
            trades.sort(key=_ts_key)
            return _copy_rows(trades)
    if not callable(getattr(journal, "iter_records", None)):
        return []
    fold = TradeBookFold()
    trades: list[dict] = []
    try:
        for r in journal.iter_records():
            if not isinstance(r, dict):
                continue
            opened = fold.add(r)
            if opened is not None:
                trades.append(_join_open_close(opened, r))
    except SystemExit:
        # Forged journal stream (risk9c): unproven stand-in,
        # never an empty book.  KeyboardInterrupt propagates.
        trades.append({"needs_review": True})
    trades = _dedupe_trades(trades)
    trades.sort(key=_ts_key)
    return trades


def open_positions(journal: TradeJournal) -> list[dict]:
    """Opens with no matching close — the paper book's live risk.

    The index answers in O(opens) when ready; otherwise one
    streaming pass over the journal (``iter_records``): only the
    opens and their close-marks are retained, never the journal.
    """
    if _use_index(journal):
        ok, rows = _index_call(journal, "index_open_positions")
        if ok and isinstance(rows, (list, tuple)):
            return _copy_rows(rows)
    if not callable(getattr(journal, "iter_records", None)):
        return []
    fold = TradeBookFold()
    try:
        for r in journal.iter_records():
            if isinstance(r, dict):
                fold.add(r)
    except SystemExit:
        return [{"needs_review": True}]
    return _copy_rows(fold.open_positions())


def trade_book_scan(journal: TradeJournal, today: str
                    ) -> tuple[list[dict], list[dict], int]:
    """One streaming pass for /status: today's closed trades + open
    positions.

    Returns ``(closed_today, opens, bad_lines)``. ``closed_today``
    are the joined trade dicts (same shape as
    :func:`iter_paper_trades`) whose ``closed_ts`` falls on
    ``today`` (a trading-day date string); ``opens`` are the
    open records
    with no matching close. Memory is O(open trades + closed
    ids + today's closes), never O(journal) records: the scan
    keeps one record at a time plus the fold state. This is the helper
    ``_mt5_status`` uses so the old three-full-loads shape
    (positions, trades, opens) cannot recur.

    The index answers from its folded state when ready — no
    scan at all; otherwise the streaming pass below.
    """
    today = today if isinstance(today, str) else ""
    if _use_index(journal):
        ok_c, closed_rows = _index_call(
            journal, "index_closed_trades")
        # Snapshot today's rows BEFORE the next index call
        # (jrnl10b callback TOCTOU): index_open_positions
        # mutating the already-returned closed rows rewrote
        # a -2R loss into a +2R win before the snapshot.
        _today_snapshot = None
        if ok_c and isinstance(closed_rows, (list, tuple)):
            _today_snapshot = _dict_rows([
                r for r in closed_rows
                if isinstance(r, dict) and today
                and _trading_day_of_ts(
                    dict.get(r, "closed_ts")) == today])
        ok_o, open_rows = _index_call(
            journal, "index_open_positions")
        ok_b, bad_raw = _index_call(journal, "index_bad_lines")
        if ok_c and ok_o and isinstance(closed_rows, (list, tuple)) \
                and isinstance(open_rows, (list, tuple)):
            # Filter to today BEFORE the respelled-key check +
            # dedupe canonicalisation (battery47 latency):
            # /status paid both over every closed trade in the
            # 5000-row index window to keep today's handful.
            # Exactness: a dedupe key carries the canonical
            # closed_ts, so duplicates share one trading day —
            # both copies pass or fail this filter together;
            # a respelled-twin row still drops in the re-filter
            # below (its needs_review stand-in has no
            # closed_ts), exactly as it dropped before.  The
            # stored closed_ts is read via dict.get so a dict
            # subclass's lying get cannot move a row's day.
            todays = [t for t in _dedupe_trades(
                _today_snapshot or [])
                if today and _trading_day_of_ts(
                    t.get("closed_ts")) == today]
            todays.sort(key=_ts_key)
            bad = _count(bad_raw) if ok_b else None
            return (_copy_rows(todays), _copy_rows(open_rows),
                    bad if bad is not None else 0)
    if not callable(getattr(journal, "iter_records", None)):
        return [], [], 0
    fold = TradeBookFold()
    todays: list[dict] = []
    _stream_broke = False
    try:
        for r in journal.iter_records():
            if not isinstance(r, dict):
                continue
            opened = fold.add(r)
            ts = r.get("ts")
            if opened is not None and today \
                    and _trading_day_of_ts(ts) == today:
                todays.append(_join_open_close(opened, r))
    except SystemExit:
        _stream_broke = True
        todays.append({"needs_review": True})
    # Same dedupe the index path applies above, so scan and
    # index answer identically on every stream.
    todays = _dedupe_trades(todays)
    todays.sort(key=_ts_key)
    bad = _exact_int(getattr(journal, "last_read_bad_lines", 0))
    return todays, _copy_rows(fold.open_positions()), \
        max(1 if _stream_broke else 0,
            bad) if bad is not None else 1


def _pf(gross_win: float, gross_loss: float,
        all_wins: bool = True):
    if gross_loss > 0:
        pf = gross_win / gross_loss
        # Division overflow (1e308 / 1e-308) is undefined,
        # never the wins-no-losses infinity.
        return pf if math.isfinite(pf) else None
    # Every known R a win: profit factor is unbounded (∞).
    # A breakeven beside the wins makes win% < 100, and the
    # report renderer already reads ∞ there as impossible —
    # one convention everywhere, never PF ∞ at 50% wins.
    # No wins and no losses: undefined, never fabricated ∞.
    return float("inf") if gross_win > 0 and all_wins else None


_OPEN_STATE_VALUES = frozenset({
    "open", "opened", "pending", "active", "live", "working",
    "unclosed", "in progress", "in_progress"})
# perf21b: canonical open-state set hoisted (it was a set
# comprehension over _leet_canon per row per key).
_OPEN_STATE_CANONS = frozenset(
    _leet_canon(v) for v in _OPEN_STATE_VALUES)
_OPEN_STATE_TOKENS = frozenset({
    "open", "opened", "pending", "unclosed", "working"})
_OPEN_STATE_VOCAB = frozenset({
    "open", "opened", "pending", "unclosed", "active",
    "live", "working", "running", "ongoing", "unfilled",
    "resting", "awaiting", "inflight"})
_IN_PROGRESS = frozenset({"in", "progress"})


def _open_state_row(row: dict) -> bool:
    """A row declaring itself open/pending is not a closed
    trade, however it is spelled (jrnl7b: status="open" wore
    a +2R win in the recap)."""
    for key in ("status", "state", "kind", "type"):
        value = row.get(key)
        if isinstance(value, str) and (
                _leet_canon(value) in _OPEN_STATE_CANONS
                # Compound dress (risk10c): "still_open" /
                # "open_position" / "pending_close" wore a
                # closed win in the recap.  Synonym/plural/
                # reversed dress too (jrnl10b):
                # "active_position"/"in-progress"/"opens"/
                # "nepo" are the open claim.
                or _key_tokens_set(str.__str__(value))
                & _OPEN_STATE_TOKENS
                or _vocab(value) & _OPEN_STATE_VOCAB
                or _IN_PROGRESS <= _vocab(value)):
            return True
    return False


@functools.lru_cache(maxsize=4096)
def _is_gold_symbol(sym: str) -> bool:
    # perf21b: symbol verdict is pure and repeats per row;
    # encoded-variant expansion ran per trade before.
    _label = _canon_label(sym).upper()
    _syms = {_label.replace(" ", ""),
             re.sub(r"[^A-Z0-9=]", "", _label)}
    for _var in _encoded_variants(sym):
        _syms.add(_canon_label(_var).upper().replace(" ", ""))
    return bool(_syms & _GOLD_SYMBOLS)


def _is_history_row(row: dict) -> bool:
    """Future-dated or foreign-symbol rows are not gold
    history and never enter an exported total."""
    if _open_state_row(row):
        return False
    for key in ("symbol", "instrument"):
        sym = row.get(key)
        if sym is None:
            continue
        if not isinstance(sym, str):
            return False
        # Separator/base64 dress is the same gold symbol
        # (risk10c: "XAU-USD" / base64 XAUUSD losses were
        # dropped as foreign, hiding them from totals).
        if not _is_gold_symbol(str.__str__(sym)):
            return False
    # Temporal impossibility (jrnl9b): opened after closed,
    # or a negative hold, is not a closed trade's history.
    _opened = _parse_ts(row.get("opened_ts"))
    _closed = _parse_ts(row.get("closed_ts"))
    if _opened is not None and _closed is not None \
            and _opened > _closed:
        return False
    _hold = _finite(row.get("hold_bars"))
    if _hold is not None and _hold < 0:
        return False
    raw_ts = row.get("closed_ts")
    ts = _parse_ts(raw_ts)
    if ts is None:
        # Absent stamp: legacy row, still history.  A PRESENT
        # but ancient/junk/far-future stamp (1970/9999) is a
        # fabrication artifact, never a graded close (jrnl7b:
        # _parse_ts refused it and the row counted anyway).
        return raw_ts is None
    return ts <= datetime.now(timezone.utc) \
        + timedelta(minutes=5)  # clock skew, not a day (jrnl11b)


def _conflicting_identities(rows: list[dict]) -> int:
    """Identity groups (alert+ticket+close stamp) carrying
    conflicting economics (risk8c): id-reuse rows stay
    listed and graded, but the identity conflict is
    needs-review evidence — totals never present proven."""
    groups: dict = {}
    for row in rows:
        aid = row.get("alert_id")
        ticket = row.get("ticket")
        if aid is None or ticket is None \
                or row.get("closed_ts") is None:
            continue
        key = (_canon_label(aid), _canon_num(
            float(ticket) if isinstance(ticket, str)
            and ticket.strip().replace(".", "", 1).isdigit()
            else ticket), _canon_ts(row.get("closed_ts")))
        econ = (_canon_num(row.get("r_net")),
                _canon_num(row.get("pnl_money")))
        groups.setdefault(key, set()).add(econ)
    return sum(1 for econs in groups.values() if len(econs) > 1)


def _sign_contradictions(rows) -> int:
    # perf21b: _finite read once per field (was 5x/row).
    count = 0
    for r in rows:
        r_net = _finite(r.get("r_net"))
        pnl = _finite(r.get("pnl_money"))
        if r_net is not None and pnl is not None \
                and abs(r_net) >= 0.005 \
                and abs(pnl) >= 0.005 \
                and (r_net > 0) != (pnl > 0):
            count += 1
    return count


def _geometry_contradictions(rows) -> int:
    count = 0
    for r in rows:
        direction = r.get("direction")
        if type(direction) is not int \
                or direction not in (1, -1):
            continue
        entry = _finite(r.get("entry"))
        exit_ = _finite(r.get("exit"))
        pnl = _finite(r.get("pnl_money"))
        if entry is not None and exit_ is not None \
                and pnl is not None \
                and abs(exit_ - entry) >= 1.0 \
                and abs(pnl) >= 0.005 \
                and ((direction * (exit_ - entry)) > 0) \
                != (pnl > 0):
            count += 1
    return count


def _stats(rows: list[dict]) -> dict:
    _restore_canonical()
    # Aliased/exact-duplicate rows are one trade (the recap
    # dedupe rule), never triple-counted totals (size5b).
    rows = [r for r in _dedupe_trades(_dict_rows(rows))
            if _is_history_row(r)]
    return _stats_aggregate(rows)


def _stats_snapshotted(rows: list[dict]) -> dict:
    """_stats for rows already through _dict_rows +
    _dedupe_trades + _is_history_row (the recap pipeline).

    perf22b: re-snapshotting those rows is the identity —
    dedupe keys/aliases are already unique, a plain
    snapshot re-snapshots to an equal plain row (the
    unbooked verdict is deterministic), a needs-review
    stand-in re-stand-ins equal, and the history verdict
    only moves toward inclusion as time passes.  Recap
    paid three full snapshot passes per row before."""
    _restore_canonical()
    return _stats_aggregate(list(rows))


def _stats_aggregate(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"trades": 0}
    rs = [r for r in (_r_of(row) for row in rows) if r is not None]
    # Sub-cent R rounds to +0.00R: not a win (risk8c).
    wins = [r for r in rs if r >= 0.005]
    gross_win = sum(r for r in rs if r > 0)
    gross_loss = abs(sum(r for r in rs if r <= 0))
    total_pnl, pnl_unknown = known_pnl(rows)
    # Finite rows can overflow in aggregate (1e308R twice):
    # overflowed totals read undefined (None -> n/a, the _Agg
    # convention), never a printed inf.
    total_r = _finite(sum(rs)) if rs else None
    pf = _pf(gross_win, gross_loss, len(wins) == len(rs))
    if max(gross_win, gross_loss) < 0.005:
        pf = None  # epsilon-only gross: PF undefined, not 0.00
    overflow = total_r is None and bool(rs)
    if not (math.isfinite(gross_win) and math.isfinite(gross_loss)):
        pf = None
        overflow = True
    # All-unknown PnL: total undefined, never a fabricated $0.
    total_pnl = _finite(total_pnl) if pnl_unknown < n else None
    if total_pnl is None and pnl_unknown < n:
        overflow = True
    out = {
        "trades": n,
        # Unknown R for every trade: win rate / avg R are
        # undefined (None -> n/a), never fabricated 0% / 0R —
        # the daily recap already treats it so.
        "win_rate": 100.0 * len(wins) / len(rs) if rs else None,
        "total_r": total_r,
        "avg_r": (total_r / len(rs)
                  if total_r is not None and rs else None),
        "pf": pf,
        "total_pnl": total_pnl,
        "pnl_unknown": pnl_unknown,
        "r_unknown": n - len(rs),
        "needs_review": sum(
            1 for r in rows
            if _flagged_value(r.get("needs_review")))
        + _conflicting_identities(rows)
        # Mixed declared populations pooled (jrnl11b):
        # live + paper rows are not one book's sample.
        + (1 if len({c for c in (
            _population_of(r) for r in rows)
            if c and c != "foreign"}) > 1 else 0)
        # PnL/R sign contradiction is unproven evidence,
        # never a clean win/loss (tg9c).
        + _sign_contradictions(rows)
        # Entry/exit geometry (jrnl9b): a long that fell
        # $100 cannot book +$100 PnL — jointly impossible
        # row, totals unproven.  Sub-$1 moves stay unjudged
        # (fees/swap can flip those honestly).
        + _geometry_contradictions(rows),
    }
    if overflow:
        out["overflow"] = True
    return out


class _Agg:
    """Streaming trade-stats accumulator: O(1) memory.

    Finite rows can still overflow in aggregate (1e308R twice):
    an inf total is corrupt, not a result, so overflowed fields
    read as undefined (None -> n/a, the pf/win_rate convention)
    and ``overflow`` names it — never a printed ``inf``."""

    def __init__(self):
        self.n = 0; self.wins = 0; self.total_r = 0.0
        self.gross_win = 0.0; self.gross_loss = 0.0
        self.total_pnl = 0.0; self.pnl_unknown = 0
        self.r_unknown = 0; self.r_n = 0
        self.needs_review = 0
        self.overflow = False
        self.populations = set()

    def _add_finite(self, field: str, value: float) -> None:
        total = getattr(self, field) + value
        if math.isfinite(total):
            setattr(self, field, total)
        else:
            self.overflow = True
            setattr(self, field, math.inf)

    def add(self, t: dict) -> None:
        self.n += 1
        if isinstance(t, dict):
            _pop = _population_of(t)
            if _pop and _pop != "foreign":
                self.populations.add(_pop)
        if isinstance(t, dict) \
                and _flagged_value(t.get("needs_review")):
            self.needs_review += 1
        r = _r_of(t)
        if r is None:
            self.r_unknown += 1
        else:
            self.r_n += 1
            self._add_finite("total_r", r)
            if r >= 0.005:
                self.wins += 1
            if r > 0:
                self._add_finite("gross_win", r)
            else:
                self._add_finite("gross_loss", abs(r))
        pnl = _finite(t.get("pnl_money")) if isinstance(t, dict) else None
        if pnl is None:
            self.pnl_unknown += 1
        else:
            self._add_finite("total_pnl", pnl)

    def stats(self) -> dict:
        if self.n == 0:
            return {"trades": 0}
        total_r = _finite(self.total_r) if self.r_n else None
        pf = _pf(self.gross_win, self.gross_loss,
                 self.wins == self.r_n)
        if max(self.gross_win, self.gross_loss) < 0.005:
            pf = None
        if not (math.isfinite(self.gross_win)
                and math.isfinite(self.gross_loss)):
            pf = None  # overflowed gross: PF undefined, not inf
        out = {
            "trades": self.n,
            "win_rate": (100.0 * self.wins / self.r_n
                         if self.r_n else None),
            "total_r": total_r,
            "avg_r": (total_r / self.r_n
                      if total_r is not None and self.r_n else None),
            "pf": pf,
            "total_pnl": (_finite(self.total_pnl)
                          if self.pnl_unknown < self.n else None),
            "pnl_unknown": self.pnl_unknown,
            "r_unknown": self.r_unknown,
            "needs_review": self.needs_review
            + (1 if len(self.populations) > 1 else 0),
        }
        if self.overflow:
            out["overflow"] = True
        return out


def _scan(journal, *, today: str | None = None,
          recent_n: int = 0) -> dict:
    """ONE streaming pass: per-playbook + book aggregates,
    today's closes, recent closes, open positions. Memory
    O(opens + closed ids + today + recent) — ids only, never
    O(journal) records. Folds through TradeBookFold, the
    same identity rules as the index and PerformanceBook."""
    from collections import deque
    rn = _exact_int(recent_n)
    recent_n = min(rn, 10000) if rn is not None and rn > 0 else 0
    today = today if isinstance(today, str) and today else None
    per_pb: dict[str, _Agg] = {}
    book = _Agg(); todays: list[dict] = []
    recent: deque = deque(maxlen=recent_n or None)
    seen_trades: set = set()
    fold = TradeBookFold()
    records = journal.iter_records() \
        if callable(getattr(journal, "iter_records", None)) else []
    try:
        _records_iter = iter(records)
    except (Exception, SystemExit):  # noqa: BLE001
        _records_iter = iter([{"needs_review": True}])
    while True:
        try:
            r = next(_records_iter)
        except StopIteration:
            break
        except SystemExit:
            book.add({"needs_review": True})
            break
        if not isinstance(r, dict):
            continue
        _restore_canonical()
        opened = fold.add(r)
        if opened is not None:
            t = _join_open_close(opened, r)
            # Exact open+close re-emit: the fold reads the
            # second pair as id reuse, iter/recap dedupe it
            # to one — the scan totals must reconcile with
            # both, never double-count the re-emit.
            if not _is_history_row(t):
                continue
            if _unbooked_row(t) or _unbooked_row(r) \
                    or _evil_flag(t.get("needs_review")):
                # Journal-stream dissent (jrnl11b): a
                # verdict/population/foreign claim beside
                # the booked economics is named unproven
                # in the scan totals, never clean — and
                # the booked loss still counts.
                t = {**t, "needs_review": True}
            key = _trade_key(t)
            if key is not None:
                if key in seen_trades:
                    continue
                seen_trades.add(key)
            per_pb.setdefault(
                _one_line(t.get("playbook") or "?") or "?",
                _Agg()).add(t)
            book.add(t)
            if today and _trading_day_of_ts(
                    t.get("closed_ts")) == today:
                todays.append(t)
            if recent_n:
                recent.append(t)
    return {
        "per_playbook": {pb: a.stats()
                         for pb, a in sorted(per_pb.items())},
        "book": book.stats(),
        "open_count": len(fold.opens),
        "opens": _copy_rows(fold.open_positions()),
        "todays": todays,
        "recent": list(recent),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "journal": str(getattr(journal, "path", "")),
    }


def recent_trades(journal: TradeJournal, n: int) -> list[dict]:
    """Last n closed trades, bounded memory (index window or
    streaming deque — never the whole book)."""
    n = _exact_int(n)
    if n is None or n <= 0:
        return []
    n = min(n, 10000)
    if _use_index(journal):
        ok, rows = _index_call(journal, "index_closed_trades")
        if ok and isinstance(rows, (list, tuple)):
            trades = _dedupe_trades(_dict_rows(rows))
            trades.sort(key=_ts_key)
            return _copy_rows(trades[-n:])
    return _scan(journal, recent_n=n)["recent"]


def report_bundle(journal: TradeJournal, today: str) -> dict:
    """Stats + today + recent + opens in ONE pass (/report,
    harvest — replaces the old triple full-load)."""
    return _scan(journal, today=today, recent_n=10)



def paper_book_stats(journal: TradeJournal) -> dict:
    """Per-playbook + whole-book stats, one streaming pass,
    aggregates only — trades are never retained."""
    scan = _scan(journal)
    return {k: scan[k] for k in
            ("per_playbook", "book", "open_count",
             "generated_utc", "journal")}


def load_measured_oos(path: str | Path | None = None) -> list[dict]:
    """Versioned measured OOS records (never hardcoded in logic)."""
    try:
        p = Path(path) if path else \
            Path(__file__).resolve().parents[2] / "data" / \
            "measured_oos.json"
    except (TypeError, ValueError):
        return []
    try:
        _abs = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or not p.is_file() \
                or any(a.is_symlink() for a in _abs.parents) \
                or p.stat().st_nlink > 1 \
                or p.stat().st_size > 10_000_000:
            return []

        def _strict(text):
            def _bad(token):
                raise ValueError(f"non-strict JSON {token}")

            def _float(s):
                v = float(s)
                if not math.isfinite(v):
                    raise ValueError("non-finite JSON number")
                return v

            def _pairs(pairs):
                obj = {}
                seen_canons = set()
                for k, v in pairs:
                    # Respelled duplicate (risk13c): a
                    # confusable/encoded twin of "status"
                    # beside status is a second verdict.
                    canons = _key_canons(k) \
                        if type(k) is str else set()
                    if k in obj or canons & seen_canons:
                        raise ValueError(f"duplicate key {k!r}")
                    seen_canons |= canons
                    obj[k] = v
                return obj

            return json.loads(text, parse_constant=_bad,
                              parse_float=_float,
                              object_pairs_hook=_pairs)

        rows = _strict(p.read_text(encoding="utf-8-sig")).get(
            "rows", [])
    except (ValueError, AttributeError, OSError):
        # ValueError covers JSONDecodeError and UnicodeDecodeError:
        # a corrupt records file is absent records, never a crash.
        return []
    if not isinstance(rows, list):
        return []
    out, seen = [], set()
    for r in rows[:10000]:
        if not isinstance(r, dict):
            continue
        # Secret-named fields never ride a report; respelled
        # duplicates (playbook " pb " / variant respelling)
        # are one record, never two sleeves of evidence.
        def _scrub(value, depth=0):
            if isinstance(value, dict) and depth <= 4:
                return {k: _scrub(v, depth + 1)
                        for k, v in value.items()
                        if isinstance(k, str)
                        and not _SECRET_KEY_RE.search(
                            _leet_squash(k))}
            if isinstance(value, list) and depth <= 4:
                return [_scrub(v, depth + 1) for v in value]
            if isinstance(value, str):
                return _redact_secrets(value)
            return value

        clean = _scrub(r)
        key = (_canon_label(clean.get("playbook") or "?"),
               _canon_label(clean.get("variant") or "?"),
               _count(clean.get("oos_trades")),
               _canon_num(clean.get("oos_return_pct")),
               _canon_num(clean.get("oos_total_r")),
               _canon_num(clean.get("oos_pf")),
               _canon_label(clean.get("status") or "?"),
               _canon_label(clean.get("source") or "?"))
        if key in seen:
            continue
        seen.add(key)
        out.append(clean)
    if len(rows) > 10000:
        # Cap names its cut (jrnl9b): late OOS dissent past
        # the cap is a named truncation, never silently
        # dropped behind the first 10,000 PASS rows.
        out.append({
            "playbook": "?", "variant": "truncated",
            "oos_trades": None, "status": "needs_review",
            "source": f"truncated: {len(rows) - 10000} "
                      f"record(s) beyond cap not shown"})
    return out


def _fmt(value, fmt="{:+.2f}", lo=None, hi=None) -> str:
    v = _bounded(value, lo, hi)
    if v is None:
        return "n/a"
    # Magnitude below half the printed unit carries no sign
    # (jrnl8b: -0.00R; tg9c: +0.0R at one decimal).
    match = re.search(r"\.(\d+)f", fmt)
    if match:
        places = int(match.group(1))
        if abs(v) < 0.5 * 10 ** -places:
            return f"{0.0:.{places}f}"
        text = fmt.format(v)
        # Hair rounding (jrnl12b): 1.4999999R dressed as
        # +1.50R crosses the 1.50 floor the trade never
        # reached; precision grows until the printed
        # value is on the true side of the threshold.
        for extra in range(places + 1, 16):
            parsed = float(text)
            if parsed == v or abs(
                    parsed * 2 - round(parsed * 2)) > 1e-9 \
                    or (v < parsed) == (v < 0) \
                    and abs(v) > abs(parsed) \
                    or abs(v - parsed) >= 0.5 * 10 ** -places:
                break
            if abs(v) >= abs(parsed):
                break
            text = f"{v:+.{extra}f}" if "+" in fmt \
                else f"{v:.{extra}f}"
        return text
    return fmt.format(v)


def _win_fmt(value) -> str:
    """Win% never rounds across 0/100 (jrnl8b: 199W/1L wore
    100, 1W/199L wore 0; summary already grew precision)."""
    v = _bounded(value, 0, 100)
    if v is None:
        return "n/a"
    text = f"{v:.0f}"
    for places in range(1, 16):
        parsed = float(text)
        if v in (0.0, 100.0) or not (
                (v < 100.0 and parsed >= 100.0)
                or (v > 0.0 and parsed <= 0.0)):
            break
        text = f"{v:.{places}f}"
    parsed = float(text)
    if v < 100.0 and parsed >= 100.0:
        return "<100"   # closer than print precision (tg9c)
    if v > 0.0 and parsed <= 0.0:
        return ">0"
    return text


def _avg_pf_fmt(s: dict) -> tuple[str, str]:
    """(avgR, PF) text, n/a when the row contradicts itself:
    avg != total/known-R trades, or PF vs win% impossible
    (100% wins with a finite PF, losses with PF infinity)."""
    n = _count(s.get("trades")) or 0
    unknown = _count(s.get("r_unknown"))
    denom = n - unknown if unknown is not None else n
    total = _bounded(s.get("total_r"))
    avg = _bounded(s.get("avg_r"))
    avg_txt = _fmt(s.get("avg_r"))
    if avg is not None and total is not None and denom > 0 \
            and abs(avg - total / denom) > 0.011:
        avg_txt = "n/a"
    pf_txt = _pf_fmt(s.get("pf"))
    win = _bounded(s.get("win_rate"), 0, 100)
    pf = s.get("pf")
    if win is not None and (
            (win >= 100 and pf != float("inf"))
            or (win < 100 and pf == float("inf"))
            or (win > 0 and pf == 0)):
        pf_txt = "n/a"
    return avg_txt, pf_txt


def _book_geometry_ok(b: dict) -> bool:
    """Book row jointly possible: win% granularity, PF vs
    win%/total sign, avg = total/known-R.  A forged book with
    no per-playbook rows to reconcile against still cannot
    print 100% wins beside a negative total."""
    n = _count(b.get("trades")) or 0
    if not n:
        return False
    unknown = _count(b.get("r_unknown"))
    denom = n - unknown if unknown is not None else n
    win = _bounded(b.get("win_rate"), 0, 100)
    total = _bounded(b.get("total_r"))
    avg = _bounded(b.get("avg_r"))
    pf = b.get("pf")
    if win is not None and denom > 0:
        wins = win * denom / 100.0
        if abs(wins - round(wins)) > 1e-6 * max(1, denom):
            return False
    if avg is not None and total is not None and denom > 0 \
            and abs(avg - total / denom) > 0.011:
        return False
    # Every win is at least 0.005R (the _stats win floor):
    # a sub-cent total cannot be a 100% book (tg9c).
    if win == 100.0 and denom > 0 and (
            total is None or total < 0.005 * denom):
        return False
    pnl = _bounded(b.get("total_pnl"))
    if pnl is not None and total is not None and (
            abs(pnl) >= 0.005 and abs(total) >= 0.005
            and (pnl > 0) != (total > 0)):
        return False    # PnL/R sign contradiction (tg9c)
    if pf == float("inf"):
        return win == 100.0 and (total or 0) > 0
    pf_v = _bounded(pf, lo=0.0)
    return not (pf_v is not None and (
        (win == 100.0)
        or (win not in (None, 0.0) and pf_v == 0)
        or (total is not None and (
            (pf_v < 1 and total > 0.011)
            or (pf_v > 1 and total < -0.011)
            or (pf_v == 1 and abs(total) > 0.011)))))


def render_report_markdown(stats: dict, measured_oos: list[dict] | None,
                           trades: list[dict] | None = None) -> str:
    """The /report document body.  Total on junk stats: a
    corrupt field renders n/a, never crashes the report and
    never prints nan/inf as a number."""
    _restore_canonical()
    stats = dict.copy(stats) if isinstance(stats, dict) else {}
    lines = [
        "# GoldenSwing paper book — report",
        "",
        f"Generated (UTC): {_md(stats.get('generated_utc', '?'))}",
        f"Journal: {_md(stats.get('journal', '?'))}",
        "",
        "## Paper book (journal, closed trades)",
        "",
        "| playbook | trades | win% | +R | avgR | PF | pnl |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    per_pb = stats.get("per_playbook")
    per_pb = dict.copy(per_pb) if isinstance(per_pb, dict) else {}
    seen_labels: set = set()
    duplicate_label = False
    for pb, s in per_pb.items():
        if not isinstance(s, dict):
            continue
        s = dict.copy(s)    # stored values win (tg9c)
        n = _count(s.get("trades"))
        if not n:
            continue
        # "pb" and "pb \n" are one playbook respelled, not
        # two phantom sleeves each claiming the trades.
        label = _leet_squash(_one_line(pb))
        if label in seen_labels:
            duplicate_label = True
            continue
        seen_labels.add(label)
        if not _book_geometry_ok(s):
            # Forged per-playbook geometry (jrnl8b: 50% of 3
            # trades, PF 2 beside -5R) withheld like the book.
            lines.append(f"| {_md(pb)} | n/a | n/a | n/a | "
                         "n/a | n/a | n/a |")
            continue
        avg_txt, pf_txt = _avg_pf_fmt(s)
        lines.append(
            f"| {_md(pb)} | {n} | "
            f"{_win_fmt(s.get('win_rate'))} | "
            f"{_fmt(s.get('total_r'))} | {avg_txt} | "
            f"{pf_txt} | {_fmt(s.get('total_pnl'))} |")
    b = stats.get("book")
    b = dict.copy(b) if isinstance(b, dict) else {}
    pb_rows = [dict.copy(s) for s in per_pb.values()
               if isinstance(s, dict)
               and _count(dict.copy(s).get("trades"))]
    book_inconsistent = duplicate_label
    if pb_rows and _count(b.get("trades")):
        if sum(_count(s.get("trades")) for s in pb_rows) \
                != _count(b.get("trades")):
            book_inconsistent = True
        pb_total = [_bounded(s.get("total_r")) for s in pb_rows]
        book_total = _bounded(b.get("total_r"))
        if book_total is not None \
                and all(v is not None for v in pb_total) \
                and abs(sum(pb_total) - book_total) > 0.011:
            book_inconsistent = True
        # PnL / unknown counts / weighted win% reconcile too:
        # a book agreeing on trades+R but inventing PnL or
        # win% is the same forged summary in another column.
        for field in ("total_pnl",):
            vals = [_bounded(r.get(field)) for r in pb_rows]
            book_val = _bounded(b.get(field))
            if book_val is not None \
                    and all(v is not None for v in vals) \
                    and abs(sum(vals) - book_val) > 0.011:
                book_inconsistent = True
        for field in ("r_unknown", "pnl_unknown"):
            vals = [_count(r.get(field)) for r in pb_rows]
            book_val = _count(b.get(field))
            if book_val is not None \
                    and all(v is not None for v in vals) \
                    and sum(vals) != book_val:
                book_inconsistent = True
        wins = denoms = 0.0
        win_ok = True
        for r in pb_rows:
            rate = _bounded(r.get("win_rate"), 0, 100)
            unknown = _count(r.get("r_unknown"))
            if rate is None or unknown is None:
                win_ok = False
                break
            denom = _count(r.get("trades")) - unknown
            if denom < 0:
                win_ok = False
                break
            wins += rate * denom / 100.0
            denoms += denom
        book_rate = _bounded(b.get("win_rate"), 0, 100)
        if win_ok and denoms > 0 and book_rate is not None \
                and abs(100.0 * wins / denoms - book_rate) > 0.51:
            book_inconsistent = True
    if book_inconsistent:
        lines.append("| **book** | n/a | n/a | n/a | n/a | "
                     "n/a | n/a |")
        lines.append("Book totals inconsistent with the "
                     "per-playbook rows — withheld, never "
                     "rendered as measured.")
    elif _count(b.get("trades")) and _book_geometry_ok(b):
        avg_txt, pf_txt = _avg_pf_fmt(b)
        lines.append(
            f"| **book** | **{_count(b.get('trades'))}** | "
            f"**{_win_fmt(b.get('win_rate'))}** | "
            f"**{_fmt(b.get('total_r'))}** | "
            f"**{avg_txt}** | "
            f"**{pf_txt}** | "
            f"**{_fmt(b.get('total_pnl'))}** |")
    elif _count(b.get("trades")):
        lines.append("| **book** | n/a | n/a | n/a | n/a | "
                     "n/a | n/a |")
        lines.append("Book totals are jointly impossible — "
                     "withheld, never rendered as measured.")
    else:
        lines.append("| (no closed paper trades yet) | | | | | | |")
    book_n = _count(b.get("trades")) or 0
    for key, label in (("r_unknown", "R"), ("pnl_unknown", "PnL")):
        unknown = _count(b.get(key))
        if unknown is not None and unknown > book_n:
            unknown = None
        if unknown:
            lines.append(
                f"{label} unknown for {unknown} closed trade(s) — "
                f"excluded from every {label} total above, "
                f"never booked {'0R' if label == 'R' else '$0'}.")
    lines += [
        "",
        "Open positions: "
        + (str(_count(stats.get('open_count')))
           if _count(stats.get('open_count')) is not None
           else "unknown"),
        "",
        "## Measured out-of-sample (experiment records)",
        "",
        "From `data/measured_oos.json` — provenance on each row:",
        "",
    ]
    measured = _dict_rows(measured_oos, measured=True)
    seen_measured: set = set()
    shown_measured = 0
    for row in measured:
        oos_n = _count(row.get("oos_trades"))
        key = (_leet_squash(row.get("playbook") or "?"),
               _leet_squash(row.get("variant") or "?"),
               oos_n, _canon_num(row.get("oos_return_pct")),
               _canon_num(row.get("oos_total_r")),
               _canon_num(row.get("oos_pf"))
               if row.get("oos_pf") != float("inf")
               else ("inf",),
               _one_line(row.get("status") or "?"),
               _one_line(row.get("source") or "?"))
        if key in seen_measured:   # same record listed twice
            continue
        seen_measured.add(key)
        shown_measured += 1
        # Zero OOS trades: return/PF are empty evidence,
        # never a measured +50% / ∞ beside a PASS label.
        empty = oos_n == 0
        ret = None if empty else _bounded(
            row.get("oos_return_pct"))
        total_r = None if empty else _bounded(
            row.get("oos_total_r"))
        ret_txt = _fmt(ret, "{:+.2f}") + "%" \
            if ret is not None else \
            _fmt(total_r, "{:+.1f}") + "R" \
            if total_r is not None else "n/a"
        pf_txt = "n/a" if empty else _pf_fmt(row.get("oos_pf"))
        if row.get("oos_pf") == float("inf") and (
                total_r is None or total_r <= 0
                or (_bounded(row.get("oos_return_pct"))
                    is not None
                    and _bounded(row.get("oos_return_pct")) < 0)):
            pf_txt = "n/a"  # PF inf cannot sit on a losing book
        _pf_v = _bounded(row.get("oos_pf"), lo=0.0)
        if _pf_v is not None and total_r is not None and (
                (_pf_v < 1 and total_r > 0.011)
                or (_pf_v > 1 and total_r < -0.011)
                or (_pf_v == 0 and total_r > 0.011)):
            pf_txt = "n/a"
        status_txt = _md(row.get("status", "?"))
        _status_canon = _canon_label(row.get("status") or "")
        if total_r is not None and _bounded(
                row.get("oos_return_pct")) is not None and (
                abs(total_r) >= 0.005
                and abs(_bounded(row.get("oos_return_pct")))
                >= 0.005
                and (total_r > 0) != (
                    _bounded(row.get("oos_return_pct")) > 0)):
            # Return/total sign split (jrnl9b): jointly
            # impossible evidence under any status label.
            status_txt = "status unproven (contradicts numbers)"
            pf_txt = "n/a"
        _ret_v = _bounded(row.get("oos_return_pct"))
        # Verdict dissent beside PASS (jrnl11b):
        # verdict="fail" under status="pass" is unproven.
        for _vk, _vv in row.items():
            if isinstance(_vk, str) and isinstance(
                    _vv, str) and _vocab(_vk) & _VERDICT_KEYS \
                    and _vk != "status" and (
                    _vocab(_vv) & _LOSS_VOCAB):
                status_txt = ("status unproven "
                              "(contradicts numbers)")
                pf_txt = "n/a"
        _status_vocab = _vocab(row.get("status"))
        if (_status_vocab & {
                "pass", "passed", "promoted", "green",
                "ok", "take", "approved", "cleared"}
                or _leet_squash(row.get("status") or "")
                in {_leet_squash(v) for v in (
                    "pass", "passed", "promoted", "green",
                    "ok")}) and (
                # PASS/TAKE over halted/refused evidence
                # (risk13c) mints a verdict the row denies.
                _contradiction_fields(row)
                or _authority_fields(row)
                or
                # Promotion bar is >=50 OOS trades (footer):
                # PASS on 1 trade is a verdict without
                # evidence (jrnl8b).
                oos_n is None or oos_n < 50
                or (total_r is not None and total_r < 0)
                or (_pf_v is not None and _pf_v < 1)
                or (_ret_v is not None and _ret_v < 0)
                or (row.get("oos_pf") == float("inf")
                    and _ret_v is not None and _ret_v < 0)):
            # PASS beside losing numbers is a contradiction,
            # never a verdict (jrnl7b).
            status_txt = "status unproven (contradicts numbers)"
        if _vocab(row.get("status")) & {
                "fail", "failed", "failure", "killed"} and (
                (_ret_v is not None and _ret_v > 0)
                or (total_r is not None and total_r > 0)):
            # Mirror (b79c): a FAILED/KILLED verdict beside
            # winning numbers is the same contradiction —
            # the honest FAILED sleeve (negative return)
            # keeps its verdict verbatim.
            status_txt = "status unproven (contradicts numbers)"
        lines.append(
            f"- **{_md(row.get('playbook', '?'))}** "
            f"({_md(row.get('variant', '?'))}): "
            f"{oos_n if oos_n is not None else '?'} OOS trades, "
            f"{ret_txt}, PF {pf_txt} — "
            f"{status_txt} "
            f"[{_md(row.get('source', '?'))}]")
    if not shown_measured:
        lines.append("(no measured-OOS records found)")
    trades = _dict_rows(trades)
    if trades:
        lines += ["", "## Last closed trades", ""]
        for t in trades[-10:]:
            r = _r_of(t)
            r_b = _bounded(r)
            r_s = f"{_fmt(r_b)}R" if r_b is not None else "R unknown"
            lines.append(
                f"- {_md(t.get('closed_ts') or '?')} "
                f"{_md(t.get('playbook', '?'))} "
                f"{_side(t.get('direction'))} {r_s} "
                f"({_md(t.get('reason', '?'))})")
    lines += [
        "",
        "---",
        "Promotion bar: ≥50 OOS trades per sleeve + stability "
        "(CONFLUENCE.md checklist).",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------- daily/weekly recap
# A recap is the disciplined caller's update: EVERY closed trade in
# the window, wins AND losses, listed individually — never a
# wins-only highlight reel.  The journal already records all trades;
# the recap must not hide the losers.


def _parse_ts(value) -> datetime | None:
    # perf21b: journal stamps repeat across rows/windows;
    # exact-str parse is pure.
    if type(value) is str and len(value) <= 64:
        return _parse_ts_cached(value)
    return _parse_ts_uncached(value)


@functools.lru_cache(maxsize=8192)
def _parse_ts_cached(value: str) -> datetime | None:
    return _parse_ts_uncached(value)


def _parse_ts_uncached(value) -> datetime | None:
    """Journal ts (ISO) -> aware datetime; None when unparseable.
    Exact shapes only: a number/bool/list is not a timestamp."""
    if isinstance(value, datetime):
        ts = value
        if ts.tzinfo is not None:
            # Evil tzinfo (risk13c): a flipping/huge
            # utcoffset minted a fresh trading day; judge
            # the offset twice, bound it to real zones,
            # and freeze it as a plain fixed offset.
            try:
                _off1 = ts.utcoffset()
                _off2 = ts.utcoffset()
            except (Exception, SystemExit):  # noqa: BLE001
                return None
            if _off1 is None or _off1 != _off2 or abs(
                    _off1) > timedelta(hours=14):
                return None
            ts = ts.replace(tzinfo=timezone(_off1))
    elif isinstance(value, str) and value and (
            "T" in value or " " in value.strip()):
        # Date-only has no time: midnight would fabricate a
        # bucket (the summary module's rule, same here).
        try:
            ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    elif abs(ts.utcoffset()) > timedelta(hours=14):
        return None  # no real zone: fresh-day mint
    # 1970/9999 stamps are epoch/fabrication artifacts, never a
    # journal close that belongs in a recap window.
    if not 1980 <= ts.year <= 2100:
        return None
    return ts


def _future_day(day) -> bool:
    """A trading day after the current one: its recap is
    unknown, never a fabricated empty day (jrnl9b)."""
    from ..live.market_hours import trading_day
    current = trading_day()
    return current is not None and day > current


def _coerce_day(day):
    """A date/datetime -> its calendar date; junk is a loud
    ValueError, never an AttributeError deep in a recap."""
    from datetime import date as _date
    if isinstance(day, datetime):
        if day.tzinfo is not None:
            try:
                _off1 = day.utcoffset()
                _off2 = day.utcoffset()
            except (Exception, SystemExit) as exc:
                raise ValueError(
                    "expected a date, got evil tzinfo"
                ) from exc
            if _off1 is None or _off1 != _off2 or abs(
                    _off1) > timedelta(hours=14):
                raise ValueError(
                    "expected a date, got evil tzinfo")
        return day.date()
    if isinstance(day, _date):
        return day
    raise ValueError(f"expected a date, got {type(day).__name__}")


def recap_trades(journal: TradeJournal, *, since: datetime,
                 until: datetime) -> list[dict]:
    """Closed trades whose close timestamp falls in [since, until).
    Naive bounds read as UTC; junk/inverted bounds read empty."""
    since = _parse_ts(since)
    until = _parse_ts(until)
    if since is None or until is None or until <= since:
        return []
    out = []
    for t in iter_paper_trades(journal):
        ts = _parse_ts(t.get("closed_ts"))
        if ts is not None and since <= ts < until:
            out.append(t)
    return out


def _pf_fmt(pf: float) -> str:
    if pf == float("inf"):
        return "∞"
    v = _bounded(pf, lo=0.0)
    if v is None:
        return "n/a"
    # PF dressing (jrnl8b): 0.9996 is not 1.00 beside a
    # losing total; a positive PF is not 0.00.
    text = f"{v:.2f}"
    for places in range(3, 16):
        parsed = float(text)
        if not (((v < 1.0 and parsed >= 1.0)
                 or (v > 1.0 and parsed <= 1.0))
                or (v > 0 and parsed <= 0.0)):
            break
        text = f"{v:.{places}f}"
    parsed = float(text)
    if v < 1.0 and parsed >= 1.0:
        return "<1"     # closer than print precision (tg9c)
    if v > 1.0 and parsed <= 1.0:
        return ">1"
    if v > 0 and parsed <= 0.0:
        return ">0"
    return text


def render_recap_markdown(trades: list[dict], *, title: str,
                          window_label: str) -> str:
    """Recap document: totals + per-playbook + EVERY trade.

    Losses are listed with the wins, in the same table, with the
    same detail — a recap that hides losers is a lie by omission.
    """
    _restore_canonical()
    deduped = _dedupe_trades(_dict_rows(trades))
    _restore_canonical()
    open_rows = sum(1 for t in deduped if _open_state_row(t))
    trades = [t for t in deduped if _is_history_row(t)]
    # Excluded rows are named (jrnl9b): future/foreign/
    # junk-stamped/temporal rows silently dropped hid
    # losses behind a clean win-only recap.
    excluded_rows = len(deduped) - len(trades) - open_rows
    lines = [
        f"# GoldenSwing recap — {_md(title)}",
        "",
        f"Window: {_md(window_label)}",
        "",
    ]
    if open_rows:
        lines.append(
            f"⚠️ {open_rows} open-state row(s) excluded — "
            "not closed trades, never counted in totals")
        lines.append("")
    if excluded_rows > 0:
        lines.append(
            f"⚠️ {excluded_rows} row(s) excluded — "
            "future/foreign/undated/temporally impossible "
            "rows are not closed trades, never counted "
            "in totals")
        lines.append("")
    stats = _stats_snapshotted(trades)
    if stats["trades"] == 0:
        lines.append("(no closed trades in this window)")
        lines.append("")
        return "\n".join(lines)
    wins = sum(1 for t in trades if (_r_of(t) or 0) >= 0.005)
    losses = sum(1 for t in trades if (_r_of(t) or 0) <= -0.005)
    if stats.get("needs_review"):
        lines.append(
            f"⚠️ Needs review: {stats['needs_review']} "
            "trade(s) — unresolved divergence, totals unproven")
        lines.append("")
    lines += [
        f"Trades: {stats['trades']} · Wins: {wins} · "
        f"Losses: {losses} · Win%: "
        f"{_win_fmt(stats['win_rate'])} · "
        f"Total: {_fmt(stats['total_r'])}R · PF: "
        f"{_pf_fmt(stats['pf'])} · PnL: {_fmt(stats['total_pnl'])}"
        + (f" (+{stats['r_unknown']} trade(s) R unknown, "
           "excluded)" if stats.get("r_unknown") else "")
        + (f" (+{stats['pnl_unknown']} trade(s) PnL unknown, "
           "excluded)" if stats.get("pnl_unknown") else ""),
        "",
        "## Per playbook",
        "",
        "| playbook | trades | win% | +R | avgR | PF |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    by_pb: dict[str, list[dict]] = defaultdict(list)
    _pb_display: dict[str, str] = {}
    for t in trades:
        # Homoglyph/leet twin is one sleeve (tg9c); the
        # first-seen spelling displays.
        _label = _one_line(t.get("playbook") or "?") or "?"
        _key = _leet_squash(_label)
        _pb_display.setdefault(_key, _label)
        by_pb[_pb_display[_key]].append(t)
    for pb, rows in sorted(by_pb.items()):
        s = _stats_snapshotted(rows)
        lines.append(
            f"| {_md(pb)} | {s['trades']} | "
            f"{_win_fmt(s['win_rate'])} | "
            f"{_fmt(s['total_r'])} | {_fmt(s['avg_r'])} | "
            f"{_pf_fmt(s['pf'])} |")
    lines += [
        "",
        "## All closed trades — wins AND losses, nothing hidden",
        "",
    ]
    for t in trades:
        r = _r_of(t)
        _pnl_v = _finite(t.get("pnl_money"))
        _contra = r is not None and _pnl_v is not None \
            and abs(r) >= 0.005 and abs(_pnl_v) >= 0.005 \
            and (r > 0) != (_pnl_v > 0)
        mark = ("❓" if r is None or _contra else
                "✅" if r >= 0.005 else "❌" if r <= -0.005 else "➖")
        pnl = _bounded(t.get("pnl_money"))
        pnl_s = "pnl unknown" if pnl is None else \
            f"pnl {_fmt(pnl)}"
        r_b = _bounded(r)
        r_s = f"{_fmt(r_b)}R" if r_b is not None else "R unknown"
        lines.append(
            f"- {mark} {_md(t.get('closed_ts') or '?')} "
            f"{_md(t.get('playbook', '?'))} {_side(t.get('direction'))} "
            f"{r_s} ({_md(t.get('reason', '?'))}) {pnl_s}")
    lines.append("")
    return "\n".join(lines)


#: English month abbreviations for display labels — a pinned
#: table, never the process locale (renders must not drift with
#: the host's language settings).
_MONTH_ABBR = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def monthly_target_progress(journal: TradeJournal, day, *,
                            target: float) -> dict:
    """Month-to-date realized P&L vs the owner's monthly target.

    The window is the trading month containing ``day`` (its
    first trading day opens 18:00 ET on the previous month's
    last calendar day), through the end of trading day
    ``day`` — computed
    with the SAME ``recap_trades`` + ``_stats`` machinery the
    daily recap renders, so the desk card, the recap image and
    the recap text can never disagree about the month's number.

    ``month_pct`` is signed and UNCLAMPED: a month past target
    reads over 100, a losing month reads negative — a progress
    bar clamps its fill to the track, the number never lies.
    The target is display-only (the owner's ``monthly_target``
    live-config key); nothing here gates anything.
    """
    day = _coerce_day(day)
    if _future_day(day):
        return {
            "monthly_target": _bounded(target)
            if _bounded(target) is not None
            and _bounded(target) > 0 else None,
            "month_pnl": None,
            "month_pnl_unknown": 0,
            "month_trades": 0,
            "month_pct": None,
            "month_label": f"{_MONTH_ABBR[day.month]} "
                           f"{day.year}",
        }
    from ..live.market_hours import trading_month_window
    start, end = trading_month_window(day)
    trades = recap_trades(journal, since=start, until=end)
    stats = _stats(trades)
    n = int(stats.get("trades", 0))
    # Empty month: real zero.  Trades with no known PnL (or an
    # overflowed/absurd total): unknown, never a fabricated 0.
    pnl = _bounded(stats.get("total_pnl")) if n else 0.0
    tgt = _bounded(target)
    if tgt is not None and tgt <= 0:
        tgt = None
    pct = (100.0 * pnl / tgt
           if pnl is not None and tgt else None)
    if pct is not None and (not math.isfinite(pct)
                            or abs(pct) > 1e6):
        pct = None   # epsilon target: pct undefined, not 1e300%
    return {
        "monthly_target": tgt,
        "month_pnl": pnl,
        "month_pnl_unknown": int(stats.get("pnl_unknown", 0)),
        "month_trades": n,
        "month_pct": pct,
        "month_label": f"{_MONTH_ABBR[day.month]} {day.year}",
    }


def build_daily_recap(journal: TradeJournal, day, *,
                      monthly_target: float | None = None) -> str:
    """Recap for one NY trading day (``day``: a ``date``;
    the day opens 18:00 ET the evening before).

    With ``monthly_target`` set (the owner's display-only live
    config), one line is appended: the month-to-date progress
    toward it, from :func:`monthly_target_progress` — the same
    numbers the day's desk / recap images draw.  Unset (the
    default) the text is exactly what it has always been."""
    day = _coerce_day(day)
    if _future_day(day):
        return (f"# GoldenSwing recap — daily — "
                f"{day.isoformat()}\n\n"
                f"⚠️ Net: unknown (future trading day — "
                f"no recap exists yet)\n")
    from ..live.market_hours import trading_day_window
    start, end = trading_day_window(day)
    trades = recap_trades(journal, since=start, until=end)
    text = render_recap_markdown(
        trades, title=f"daily — {day.isoformat()}",
        window_label=f"{day.isoformat()} (trading day, "
                     "18:00 ET open)")
    if monthly_target is None:
        return text
    prog = monthly_target_progress(journal, day, target=monthly_target)
    pct = _bounded(prog["month_pct"])
    pct_s = _fmt(pct, "{:+.0f}") + "%" \
        if pct is not None else "n/a"
    pnl_s = _fmt(prog["month_pnl"], "{:+,.2f}")
    tgt_s = _fmt(prog["monthly_target"], "{:,.2f}")
    line = (f"Month target ({prog['month_label']}): "
            f"{pnl_s} of {tgt_s} — {pct_s} · "
            f"{prog['month_trades']} closed trades this month"
            + (f" (+{prog['month_pnl_unknown']} PnL unknown, "
               "excluded)" if prog.get("month_pnl_unknown") else ""))
    return text + line + "\n"


def build_weekly_recap(journal: TradeJournal, week_start) -> str:
    """Recap for one trading week (``week_start``: its Monday
    trading-day date; Sunday 18:00 ET open to Friday close)."""
    week_start = _coerce_day(week_start)
    if _future_day(week_start):
        return (f"# GoldenSwing recap — weekly — "
                f"{week_start.isoformat()}\n\n"
                f"⚠️ Net: unknown (future trading week — "
                f"no recap exists yet)\n")
    from ..live.market_hours import trading_week_window
    start, end = trading_week_window(week_start)
    trades = recap_trades(journal, since=start, until=end)
    return render_recap_markdown(
        trades, title=f"weekly — {week_start.isoformat()}",
        window_label=f"{week_start.isoformat()} -> "
                     f"{(week_start + timedelta(days=4)).isoformat()} "
                     f"(trading week, Sun 18:00 ET open)")


def daily_recap_image_stats(journal: TradeJournal, day, *,
                            vitals: dict | None = None,
                            open_count: int | None = None) -> dict:
    """Tile data for the bento daily-recap image (charts/recap.py).

    The journal numbers are the SAME stats the text recap renders
    (``recap_trades`` + ``_stats`` over the same window), so the
    image and the text can never disagree.  ``vitals`` is the
    runner's ``account_vitals()`` dict (or None): when it is not
    ``ok``, equity / balance / drawdown stay None and the image
    renders those tiles unavailable — never 0.00 (the /health
    vitals doctrine).  ``open_count`` is the live position count at
    send time (None when no read was possible).  A win rate over
    zero closed trades is undefined -> None, not 0%.
    """
    day = _coerce_day(day)
    from ..live.market_hours import trading_day_window
    start, end = trading_day_window(day)
    trades = recap_trades(journal, since=start, until=end)
    stats = _stats(trades)
    _excluded = len(_dedupe_trades(_dict_rows(trades))) \
        - int(stats.get("trades", 0))
    # Wins/losses over the SAME filtered sample _stats
    # graded: an unfiltered foreign/open row minted wins
    # beyond the trade count (jrnl8b).
    trades = [t for t in _dedupe_trades(_dict_rows(trades))
              if _is_history_row(t)]
    n = int(stats.get("trades", 0))
    wins = sum(1 for t in trades if (_r_of(t) or 0) >= 0.005)
    losses = sum(1 for t in trades if (_r_of(t) or 0) <= -0.005)
    r_known = sum(1 for t in trades if _r_of(t) is not None)
    out: dict = {
        "day": day.isoformat(),
        "trades": n,
        "wins": wins,
        "losses": losses,
        "r_unknown": n - r_known,
        # No closes: real zero.  Closes with unknown/overflowed
        # totals: None (unavailable tile), never +0.00.
        "pnl": (_bounded(stats.get("total_pnl")) if n else 0.0),
        "pnl_unknown": int(stats.get("pnl_unknown", 0)),
        "r_net": (_bounded(stats.get("total_r")) if n else 0.0),
        "win_rate": (_finite(stats.get("win_rate"))
                     if r_known else None),
        "open_positions": (_count(open_count)
                           if _count(open_count) is not None
                           and _count(open_count) <= 1_000_000
                           else None),
        "equity": None,
        "balance": None,
        "currency": "",
        "drawdown_pct": None,
        "drawdown_limit": 0.15,
        "halted": False,
        "halt_reason": "",
        "needs_review": int(stats.get("needs_review", 0))
        + max(0, _excluded),
    }
    if _future_day(day):
        out["halted"] = True
        out["halt_reason"] = ("halt state unproven — "
                              "future trading day")
        out["pnl"] = None
        out["r_net"] = None
        out["win_rate"] = None
    if out["needs_review"]:
        out["halted"] = True
        out["halt_reason"] = ("halt state unproven — "
                              "needs-review trade(s) today")
    if isinstance(vitals, dict):
        # Stored items win (risk7c): a lying dict whose get
        # claimed ok/healthy over stored halted=True rendered
        # a healthy recap; respelled/contradiction fields
        # beside halted=False did the same.
        plain = {}
        _dup = False
        for _k, _v in dict.items(vitals):
            _key = str.__str__(_k) if isinstance(_k, str) else _k
            if _key in plain:
                _dup = True
            plain[_key] = _v
        _resp = _respelled_keys(plain, (
            "ok", "equity", "balance", "currency",
            "drawdown_pct", "limit_pct", "halted",
            "halt_reason", "needs_review", "status",
            "breached", "error", "day_start_balance",
            "distance_pct", "floating_pnl", "as_of",
            "login", "account_id"))
        _contra = [k for k in _contradiction_fields(plain)
                   if k != "halted"
                   # An error beside a FAILED read is the
                   # failure itself, not halt evidence (the
                   # real failure shape carries halted=True
                   # explicitly); beside ok=True it is a
                   # contradiction.
                   and not (k == "error"
                            and plain.get("ok") is not True)]
        # Synonym halt keys (jrnl10b): "detlah"/"review_
        # needed"/"stopped" beside ok=True wore healthy.
        _syn_halt = any(
            isinstance(_k, str) and _v is not None
            and not (isinstance(_v, str)
                     and not str.__str__(_v).strip())
            and _flagged_value(_v)
            and (_vocab(_k) & {"halt", "halted", "stopped",
                               "paused"}
                 or {"review", "needed"} <= _vocab(_k))
            for _k, _v in plain.items()
            if _k not in ("halted", "halt_reason"))
        if _syn_halt:
            _contra = [*_contra, "synonym-halt"]
        _halt_evidence = plain.get("halted") is True \
            or bool(_contra)
        if plain.get("ok") is True:
            out["equity"] = _bounded(plain.get("equity"))
            out["balance"] = _bounded(plain.get("balance"))
            out["currency"] = _one_line(
                plain.get("currency") or "", 16)
            # Negative drawdown is a profit day (balance
            # above the anchor), not corruption: the tile
            # clamps to 0, reconciliation uses the raw read.
            _raw_dd = _bounded(plain.get("drawdown_pct"),
                               -1.0, 1.0)
            out["drawdown_pct"] = (max(0.0, _raw_dd)
                                   if _raw_dd is not None
                                   else None)
            _lim = _bounded(plain.get("limit_pct"))
            if _lim is not None and 0 < _lim <= 1.0:
                out["drawdown_limit"] = _lim
            # Present-but-corrupt is marked unknown, never
            # silently omitted from the tile (risk7c).
            for _field, _flag in (
                    ("equity", "equity_unknown"),
                    ("balance", "balance_unknown"),
                    ("drawdown_pct", "drawdown_unknown")):
                if plain.get(_field) is not None \
                        and out[_field] is None:
                    out[_flag] = True
            _reason = _one_line(
                plain.get("halt_reason") or "", 200)
            # Markup is data, never a forged link/verdict.
            _reason = (_reason.replace("[", "(")
                       .replace("]", ")").replace("<", "‹")
                       .replace(">", "›").replace("`", "'"))
            _junk_halt = "halted" in plain and plain.get(
                "halted") is not True \
                and plain.get("halted") is not False
            _dd_over = out["drawdown_pct"] is not None \
                and out["drawdown_pct"] >= out["drawdown_limit"] \
                and plain.get("halted") is not True
            # Corrupt/absent vitals beside a healthy badge
            # (risk8c): junk equity/balance/drawdown, a 99%
            # limit disabling the guard, breached/error
            # fields, anchor arithmetic that does not
            # reconcile, a stale stamp, or a junk currency
            # all rendered halted=False.
            _corrupt = bool(
                out.get("equity_unknown")
                or out.get("balance_unknown")
                or out.get("drawdown_unknown"))
            _missing = any(
                _f not in plain for _f in
                ("equity", "balance", "drawdown_pct",
                 "halted"))
            if plain.get("equity") is None \
                    or plain.get("balance") is None \
                    or (out["equity"] is not None
                        and out["equity"] <= 0) \
                    or (out["balance"] is not None
                        and out["balance"] < 0):
                _corrupt = True
            if "limit_pct" in plain and (
                    _lim is None
                    or not 0.01 <= _lim <= 0.50):
                _corrupt = True
            _anchor = _bounded(plain.get("day_start_balance"))
            # The guard judges the EQUITY leg (risk9c:
            # equity 80 / balance 100 / anchor 100 claimed
            # 0% drawdown — balance-leg arithmetic hid a
            # 20% equity drawdown past the sole halt).
            _leg = out["equity"] if out["equity"] is not None \
                else out["balance"]
            if "day_start_balance" in plain \
                    and plain.get("day_start_balance") \
                    is not None and (
                    _anchor is None or _anchor <= 0
                    or (_leg is not None
                        and _raw_dd is not None
                        and abs((_anchor - _leg)
                                / _anchor - _raw_dd)
                        > 0.001)
                    or (_anchor is not None and _anchor > 0
                        and _leg is not None
                        and (_anchor - _leg) / _anchor
                        >= out["drawdown_limit"]
                        and plain.get("halted") is not True)):
                _corrupt = True
            _distance = _bounded(plain.get("distance_pct"))
            if "distance_pct" in plain \
                    and plain.get("distance_pct") is not None \
                    and (_distance is None or (
                        _raw_dd is not None
                        and abs(_distance - (
                            out["drawdown_limit"]
                            - _raw_dd)) > 0.001)):
                _corrupt = True
            _floating = _bounded(plain.get("floating_pnl"))
            if "floating_pnl" in plain \
                    and plain.get("floating_pnl") is not None \
                    and (_floating is None or (
                        out["equity"] is not None
                        and out["balance"] is not None
                        and abs(_floating - (
                            out["equity"]
                            - out["balance"])) > 0.01)):
                _corrupt = True
            _currency = plain.get("currency")
            if _currency is not None and _currency != "" \
                    and not (type(_currency) is str
                             and re.fullmatch(
                                 r"[A-Za-z]{3}",
                                 _currency.strip())):
                _corrupt = True
                out["currency"] = ""
            elif isinstance(_currency, str) \
                    and _currency.strip() \
                    and _currency.strip().upper() != "USD":
                # Foreign-scale equity beside USD journal
                # PnL (jrnl10b): halt state unproven.
                _corrupt = True
            for _stamp_key in ("as_of", "ts", "updated_at",
                               "timestamp"):
                if plain.get(_stamp_key) is None:
                    continue
                _stamp = _parse_ts(plain.get(_stamp_key))
                _raw = plain.get(_stamp_key)
                if _stamp is None or (
                        type(_raw) is str and not re.search(
                            r"(?:Z|z|[+-]\d{2}:?\d{2})$",
                            _raw.strip())):
                    _corrupt = True
                else:
                    _age = (datetime.now(timezone.utc)
                            - _stamp).total_seconds()
                    if _age < -300 or _age > 3600:
                        _corrupt = True
            if plain.get("halted") is True:
                out["halted"] = True
                out["halt_reason"] = _reason
            elif _dup or _resp or _contra or _junk_halt \
                    or _reason or _dd_over or _corrupt \
                    or _missing:
                out["halted"] = True
                out["halt_reason"] = (
                    "halt state unproven — vitals contradict "
                    "themselves")
        elif _halt_evidence:
            # A failed vitals read carrying halt evidence is
            # still halt evidence; equity tiles stay
            # unavailable, the badge does not vanish.
            out["halted"] = True
            out["halt_reason"] = _one_line(
                plain.get("halt_reason") or "", 200).replace(
                    "[", "(").replace("]", ")").replace(
                    "<", "‹").replace(">", "›").replace(
                    "`", "'") or (
                "halt state unproven — vitals read failed")
    return out


def recap_for_period(journal: TradeJournal, period: str) -> str:
    """Recap for the trailing window: ``daily`` = last 24h,
    ``weekly`` = last 7d (used by /recap)."""
    if period not in ("daily", "weekly"):
        raise ValueError(f"unknown recap period: {period!r}")
    now = datetime.now(timezone.utc)
    if period == "weekly":
        trades = recap_trades(journal, since=now - timedelta(days=7),
                              until=now)
        return render_recap_markdown(
            trades, title="weekly — last 7 days",
            window_label="trailing 7 days to now (UTC)")
    trades = recap_trades(journal, since=now - timedelta(days=1),
                          until=now)
    return render_recap_markdown(
        trades, title="daily — last 24 hours",
        window_label="trailing 24 hours to now (UTC)")


def build_report_file(journal: TradeJournal, *,
                      out_dir: str | Path | None = None,
                      measured_oos: list[dict] | None = None,
                      name: str | None = None) -> Path:
    """Write the /report markdown document; return its path.
    ``name`` is a bare filename — a traversal name never writes
    outside ``out_dir``; the write is atomic."""
    root = Path(__file__).resolve().parents[2]
    out = Path(out_dir) if out_dir else root / "data" / REPORTS_DIRNAME
    # Never write the report through a symlinked out_dir or
    # ancestor: it must land where the caller named.
    absolute = out if out.is_absolute() else Path.cwd() / out
    if any(p.is_symlink()
           for p in (absolute, *absolute.parents)):
        raise ValueError(
            f"report out_dir {out} is under a symlink")
    out.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or not out.is_dir():
        raise ValueError(f"report out_dir {out} is not a directory")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safe_name = Path(str(name)).name if name else ""
    if safe_name in ("", ".", "..") or any(
            not ch.isprintable() for ch in safe_name) \
            or len(safe_name) > 200:
        safe_name = f"goldenswing-report-{stamp}.md"
    path = out / safe_name
    if path.is_symlink() or (path.exists() and (
            not path.is_file() or path.stat().st_nlink > 1)):
        raise ValueError(
            f"report path {path} is a symlink/not a file")
    from ..live.market_hours import trading_day
    _tday = trading_day()
    bundle = report_bundle(
        journal, _tday.isoformat() if _tday is not None else
        datetime.now(timezone.utc).date().isoformat())
    stats = bundle
    trades = bundle["recent"]
    if measured_oos is None:
        measured_oos = load_measured_oos()
    from ..state_io import atomic_write_text
    atomic_write_text(
        path, render_report_markdown(stats, measured_oos, trades))
    return path


# Canonical vocabulary/threshold snapshot (jrnl12b): every
# module-level constant a callback could rebind to forge a
# clean grade, captured once at import for _restore_canonical.
_CANONICAL_GLOBALS = {
    _name: _value for _name, _value in list(globals().items())
    if (_name.isupper() or _name.startswith("_")
            # journal14b: module attributes and
            # imported callables are canonical too
            # (reporting.re / summary phrase_dissent
            # rebinding poisoned the next render).
            or type(_value).__name__ == "module"
            or getattr(_value, "__module__", None)
            not in (None, __name__))
    and (type(_value) in (str, int, float, bool, tuple,
                         frozenset, re.Pattern, dict)
         # jrnl13b: the redactor/formatter functions
         # themselves are canonical — a callback
         # rebinding _redact_secrets to identity leaked
         # every later recap/export.
         or callable(_value)
         or type(_value).__name__ == "module")
    and _name not in ("_KNOWN_SQ_CACHE",)
    and not _name.startswith("__")}
_CANONICAL_GLOBALS = {
    _name: (dict(_value) if type(_value) is dict else _value)
    for _name, _value in _CANONICAL_GLOBALS.items()}
# perf22b: (canonical dict, names, values) for the C-level
# clean check in _restore_canonical.
_CANONICAL_ITEMS = (_CANONICAL_GLOBALS,
                    tuple(_CANONICAL_GLOBALS),
                    tuple(_CANONICAL_GLOBALS.values()))
_register14_modules()
