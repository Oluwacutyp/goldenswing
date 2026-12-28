"""Daily summary message: the desk's end-of-day report.

Built from the journal (opens/closes/skips for the day), the risk
guards' snapshot (halted? drawdown?), and the account state.  Sent
silent — it's a report, not an alarm.  Mined from the v18 bot's
``notify_balance`` / status chatter, rebuilt on our journal so the
numbers are the audited ones, not a side counter's.
"""
from __future__ import annotations

import functools
import hashlib
import html as _html
import math
import re
import unicodedata
from collections import ChainMap, deque
from datetime import date, datetime, timedelta, timezone
from types import MappingProxyType
from urllib.parse import unquote as _unquote

from ..live.market_hours import trading_day
from ..live.preflight import (
    _authority_fields,
    _canon,
    _contradiction_fields,
    _encoded_variants,
    _pct_text,
    _redact,
    _respelled_keys,
)
from .model import (
    MAX_MONEY,
    MAX_R,
    bounded_number,
    exact_datetime,
    exact_dict,
    exact_int,
    exact_sequence,
    exact_str,
    phrase_dissent,
    redact_alert_secrets,
    single_line_text,
)
from .narrator import _redact16_text, decoded_readings

_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


from ..execution.journal_audit import (
    _authority14_dissent,
    _csv_dup14_dissent,
    _encoded14_variants,
    _joined15_dissent,
    _redact14_encoded,
    _register14_modules,
    _restore14_env,
)
from ..execution.journal_audit import (
    _restore14_canonical as _restore15_ja,
)


def _restore_canonical(_env14=_restore14_env) -> None:
    """Snapshot/restore (jrnl12b): a records-generator
    callback rebinding vocabularies/thresholds (MAX_MONEY)
    or label caches mid-stream forged a green summary.
    Canonical globals captured at import (module foot)
    are restored and caches cleared before grading."""
    _env14()
    _ja_changed = _restore15_ja()
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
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
    for _fn in (_leet_squash_cached, _vocab_cached,
                _pair_squash_cached):
        _fn.cache_clear()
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


def _leet_canon(text: str) -> str:
    return _canon(text).translate(_LEET) \
        .replace("l", "1").replace("i", "1")


def _seal16(key, value):
    # Checksummed cache seal (tg16c): binds a cached
    # verdict to its key and the vocabularies it was
    # computed under; a mismatch recomputes.
    return hashlib.sha256(
        (repr(key) + "\0" + repr(value) + "\0"
         + str(id(_SECRET_WORDS)) + ":"
         + str(len(_SECRET_WORDS))).encode()).hexdigest()


def _leet_squash(text: str) -> str:
    stored = str.__str__(text)
    value, seal = _leet_squash_cached(stored)
    if seal != _seal16(stored, value):
        _leet_squash_cached.cache_clear()
        value, seal = _leet_squash_cached(stored)
    return value


@functools.lru_cache(maxsize=8192)
def _leet_squash_cached(text: str):
    value = re.sub(r"[^a-z0-9]", "", _leet_canon(text))
    return value, _seal16(text, value)


# perf20a: constant vocabularies canonicalised once, not
# rebuilt as set comprehensions per record/close.
_UNBOOKED_CANONS = frozenset(_leet_canon(v) for v in (
    "open", "pending", "unknown", "unbooked", "void",
    "cancelled", "canceled"))
_WIN_CANONS = frozenset(
    _leet_canon(v) for v in ("win", "won", "profit"))
_LOSS_CANONS = frozenset(
    _leet_canon(v) for v in ("loss", "lost", "lose"))
_TRADE_TYPE_CANONS = frozenset(
    _leet_canon(v) for v in ("open", "close", "skip"))
_SECRET_VOCAB = frozenset({
    "token", "secret", "password", "passwd", "apikey",
    "accesstoken", "bottoken", "authtoken", "auth",
    "bearer", "cookie", "session", "sessionid", "chatid",
    "accountid", "ownerid", "mirrorid", "credential",
    "privatekey", "authorization",
    # Synonym/plain-phrase secrets (risk12c).
    "passphrase", "passcode", "accesskey", "secretkey",
    "seedphrase", "mnemonic", "recoveryphrase",
    "privatephrase", "iban", "cvv", "cvv2", "otp",
    "onetimecode", "onetimepasscode", "backupcode",
    "authenticatorcode", "pincode", "sortcode",
    "accountnumber", "routingnumber", "cardnumber",
    "pin"})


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
    plural / reversed / small-caps dress — "closed",
    "still_open", "loser", "esolc" are the claim they name."""
    if not isinstance(value, str):
        return frozenset()
    stored = str.__str__(value)
    if len(stored) <= 128:
        # perf21b: cached frozenset itself — every caller
        # only intersects/tests membership; the set() copy
        # per key/value per record was pure overhead.
        # tg16c: checksummed seal verified per read.
        result, seal = _vocab_cached(stored)
        if seal != _seal16(stored, result):
            _vocab_cached.cache_clear()
            result, seal = _vocab_cached(stored)
        return result
    return frozenset(_vocab_uncached(stored))


@functools.lru_cache(maxsize=8192)
def _vocab_cached(stored: str):
    result = frozenset(_vocab_uncached(stored))
    return result, _seal16(stored, result)


def _vocab_uncached(stored: str) -> set:
    decoded = stored  # percent/entity, double-encoded too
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
    # Round14 alphabets (journal14b) verdict words.
    for _variant in _encoded14_variants(decoded.strip()):
        _reading = _canon(_variant.translate(
            _SMALL_CAPS)).translate(_LEET)
        out |= {t for t in re.split(
            r"[^a-z0-9]+", _reading) if t}
        out.add(re.sub(r"[^a-z0-9]", "", _reading))
    for variant in dict.fromkeys(
            (text, text.replace("l", "i"),
             text.replace("i", "l"))):
        out |= {t for t in re.split(r"[^a-z0-9]+", variant)
                if t}
        squash = re.sub(r"[^a-z0-9]", "", variant)
        out |= {squash, squash[::-1]}
    for token in list(out):
        # Number affix twins (jrnl12b): verdict2 / pnl2 /
        # win_rate2 are the same slot in dress.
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


_PCT_SEP_RE = re.compile(r"%(?:20|09|0a|0d)", re.IGNORECASE)
_PCT_EQ_RE = re.compile(r"%(?:3d|3a)", re.IGNORECASE)


@functools.lru_cache(maxsize=8192)
def _pair_squash_cached(word: str):
    value = re.sub(r"[^a-z0-9]", "",
                   _canon(word).translate(_LEET))
    return value, _seal16(word, value)


def _pair_squash(word: str) -> str:
    value, seal = _pair_squash_cached(word)
    if seal != _seal16(word, value):
        _pair_squash_cached.cache_clear()
        value, seal = _pair_squash_cached(word)
    return value


_HONEST_COMPOUND_RE = re.compile(
    r"(?i)(?:token_count|pass_rate|pwd_index|pin_bar|"
    r"fencing_token|"
    r"sweep_index|planned_targets|session_(?:open|close|"
    r"opening|closing|range|high|low|id_count|state|"
    r"start|end)|"
    r"margin_\w+|currency_\w+)(?:[:=].*)?$")


_HONEST_SUMMARY_RE = re.compile(
    r"\b(?:token_count|pass_rate|pwd_index)"
    r"(?:\s*[:=]\s*[+-]?\d+(?:\.\d+)?%?)"
    r"|\b(?:fencing_token|pin_bar|sweep_index|"
    r"planned_targets|stop_loss|session_(?:open|close|"
    r"opening|closing|range|high|low|id_count|volume|"
    r"score|label|name|state|start|end)|"
    # tg13b: spaced market-session phrase survives the
    # preflight redactor like the compound does.
    r"session[ ](?:open|close|closed|opening|closing|"
    r"london|asia|asian|tokyo|state|range|high|low|"
    r"start|end|name|label)(?![A-Za-z])|"
    r"margin_[A-Za-z0-9_]+|"
    r"currency_[A-Za-z0-9_]+)"
    r"(?:\s*[:=]\s*[^\s,;]+)?", re.IGNORECASE)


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


def _redact_secrets(text: str, _preflight=_redact,
                    _model=redact_alert_secrets,
                    _vocab_set=_SECRET_VOCAB,
                    _words=_SECRET_WORDS,
                    _honest=_HONEST_SUMMARY_RE) -> str:
    """Space/leet/homoglyph secret spellings (jrnl8b: halt
    reason "token X" rode the summary verbatim)."""
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails rode
    # recaps/exports verbatim beside the label redactors.
    # Reader14b shapes: bot-token colon value, AWS
    # secret-access-key, PEM header, grouped card,
    # passphrase/mnemonic/wallet-seed tails, login/
    # verification/pin codes, auth-token/x-api-key/
    # private-key/ssh-key values.
    if type(text) is str and (_tel17_bad(text, secret_only=True) or _tel18_bad(text, secret_only=True)):
        return "[redacted]"
    # Journal17 neighbour honesty: honest
    # metric/session compound notes stand;
    # transformed readings of them are not
    # secret/dissent dress.
    if type(text) is str and re.fullmatch(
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
            r")*", text.strip(), re.IGNORECASE):
        return text
    if type(text) is str and (_jou17_bad(text, prose=True, secret_only=True) or _jou18_bad(text, prose=True, secret_only=True)):
        return "[redacted]"
    # tg16c dressed secret label beside its value.
    text = _redact16_text(text)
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
    # Percent-encoded separator dress ("token%20X", jrnl9b)
    # and any whitespace run: "token  X" / "token\tX" leaked
    # past the single-space word scan.
    if "%" in text:
        text = _PCT_SEP_RE.sub(" ", text)
        text = _PCT_EQ_RE.sub("=", text)
    # Plain-phrase secrets (jrnl12b): recovery/seed phrase
    # tails and spaced IBANs rode the summary verbatim.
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
    # Honest compounds (tg12c) survive both redactors;
    # plain-phrase/affix secrets (passcode/iban/cvv,
    # my_passcode=, card number) redact via the model pass
    # the summary loop alone missed.
    protected: list[str] = []
    marker = "\ue001"
    if marker not in text:
        def _stash(match):
            protected.append(match.group(0))
            return f"{marker}{len(protected) - 1}{marker}"
        text = _honest.sub(_stash, text)
    text = _preflight(_model(text))
    # Plural/reversed/em-dash dress (jrnl10b).
    words = text.split()
    _secret_vocab = _vocab_set
    out, i = [], 0
    while i < len(words):
        squash = _leet_squash(words[i].rstrip(":="))
        pair = _pair_squash(words[i]) + (
            _pair_squash(words[i + 1])
            if i + 1 < len(words) else "")
        _parts = re.split(r"[—–/|;,.()\[\]{}<>]+", words[i])
        if len(_parts) > 1 and _parts[0] and _parts[1] \
                and _vocab(_parts[0].rstrip(":=_")) & \
                _secret_vocab:
            out.append(_parts[0] + "=<redacted>")
            i += 1
            continue
        _hit = squash in _words \
            or bool(_vocab(words[i].rstrip(":=_"))
                    & _secret_vocab)
        if _HONEST_COMPOUND_RE.match(
                words[i].rstrip(":=_")):
            _hit = False  # honest counters/clocks (risk12c)
        # tg13b: "session open" is the market session, not
        # a session credential beside its value.
        if _hit and "session" in _vocab(
                words[i].rstrip(":=_")) \
                and i + 1 < len(words) and _vocab(
                    words[i + 1].rstrip(":=_")) & {
                    "open", "close", "closed", "opening",
                    "closing", "london", "asia", "asian",
                    "tokyo", "state", "range", "high", "low",
                    "start", "end", "name", "label"}:
            _hit = False
        if words[i][-1:] in (",", ".") and \
                not re.search(r"[:=;()\[\]]", words[i]):
            _hit = False  # prose punctuation, no value
        _pair_hit = pair in _words \
            or pair.rstrip("s") in _secret_vocab
        if _hit or _pair_hit:
            step = 2 if _pair_hit and not _hit else 1
            out.extend(words[i:i + step])
            j = i + step
            if squash == "author1zat1on" and j < len(words) \
                    and re.sub(r"[^a-z0-9]", "",
                               _leet_canon(words[j])) in (
                        "bas1c", "bearer", "d1gest"):
                out.append(words[j]); j += 1
            # Filler dress (jrnl12b): "passcode is 987654"
            # redacted only "is", leaving the value.
            if j < len(words) and _leet_squash(
                    words[j].rstrip(":=")) in (
                    "1s", "equa1s") and j + 1 < len(words):
                out.append(words[j]); j += 1
            if j < len(words) and words[j]:
                out.append("<redacted>"); j += 1
            i = j
        else:
            out.append(words[i]); i += 1
    out_text = " ".join(out)
    for index, original in enumerate(protected):
        out_text = out_text.replace(
            f"{marker}{index}{marker}", original)
    return out_text
_MAX_RECORDS = 200_000


def _day_of(rec: dict) -> str | None:
    """The NY trading day a journal record belongs to.

    The old ``str(ts)[:10]`` bucket was the UTC calendar date:
    Sunday-evening records (already Monday's trading day)
    counted into Sunday, and every evening session split at
    UTC midnight (dayroll lane 2026-12-13).  Unparseable stamps
    are absent, never a guessed day."""
    if not isinstance(rec, dict):
        return None
    # ts first, timestamp as fallback when ts is junk/absent.
    # Journal stamps are UTC by convention (aware in current
    # records, naive in legacy ones); epoch numbers and junk
    # strings are unknown.
    for key in ("ts", "timestamp"):
        ts = rec.get(key)
        exact_ts = exact_datetime(ts)
        ts_text = exact_str(ts)
        if exact_ts is not None:
            parsed = exact_ts
        elif ts_text is not None and ts_text and (
                "T" in ts_text or " " in ts_text.strip()):
            ts = ts_text
            # A date-only stamp has no time; midnight would be a
            # fabricated bucket.  Datetime strings only.
            try:
                parsed = datetime.fromisoformat(
                    ts.replace("Z", "+00:00"))
            except ValueError:
                continue
        else:
            continue
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        day = trading_day(parsed)
        if day is not None:
            return day.isoformat()
    return None


def _fin(x, cap=MAX_MONEY):
    """Bounded finite number or None: bool/str refused, huge
    magnitude unknown (never a 300-digit formatted lie).
    Exact types only: a float subclass lying in __float__
    reported 0% drawdown over a stored 50% (risk6c)."""
    if type(x) not in (int, float):
        return None
    return bounded_number(x, cap)


def _count(x):
    """Exact non-negative int count or None.  A forged
    10**17 open-positions/alerts count is unknown, never a
    rendered fact (tg8c)."""
    value = exact_int(x)
    return value if value is not None \
        and 0 <= value <= 1_000_000 else None


def _flagged(value) -> bool:
    """A present truthy flag, judged without ``==``: an
    evil-eq object in needs_review/unbooked crashed the
    summary whole (tg8c); any non-numeric present value is
    flagged evidence, fail-closed."""
    if value is None or value is False:
        return False
    if type(value) in (int, float):
        return value != 0
    return True


_ID_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0442": "t", "\u043a": "k", "\u03b1": "a",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t"})


def _canon_id(aid: str) -> str:
    """One identity under respelling (tg8c): fullwidth,
    case, surrounding/inner whitespace, zero-width and
    homoglyph respellings of an alert id are the same
    close, never a second trade in the net/win rate."""
    # Percent/entity dress too (risk9c: "%35"/"&#53;" beside
    # "5" counted one close three times into the net).
    folded = _canon(aid).translate(_ID_CONFUSABLES)
    # Separator dress (jrnl10b): "a-1"/"a_1" is alert a1.
    folded = re.sub(r"[^a-z0-9]+", "", folded)
    folded = re.sub(r"([a-z])0+([0-9])", r"\1\2", folded)
    return "".join(
        ch for ch in folded
        if not ch.isspace()
        and ch not in "\u200b\u200c\u200d\ufeff\u00ad")


def _ts_of(rec: dict):
    """Aware stamp of a journal record or None (same parse
    rules as _day_of, without the trading-day bucket)."""
    for key in ("ts", "timestamp"):
        ts = rec.get(key)
        exact_ts = exact_datetime(ts)
        ts_text = exact_str(ts)
        if exact_ts is not None:
            parsed = exact_ts
        elif ts_text is not None and ts_text and (
                "T" in ts_text or " " in ts_text.strip()):
            try:
                parsed = datetime.fromisoformat(
                    ts_text.replace("Z", "+00:00"))
            except ValueError:
                continue
        else:
            continue
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


_VERDICT_KEYS = frozenset({"outcome", "result", "status", "state",
                 "verdict", "grade", "classification",
                 "judgement", "judgment", "call", "rating",
                 "assessment"})
_WIN_VOCAB = frozenset({"win", "won", "winner", "profit", "gain",
              "green", "pass", "passed", "success"})
_LOSS_VOCAB = frozenset({"loss", "lost", "lose", "loser", "losing",
               "red", "defeat", "fail", "failed", "failure",
               "blown", "wiped", "negative"})
_FOREIGN_POP = frozenset({"backtest", "backtested", "simulated",
                "simulation", "replay", "hypothetical",
                "warmup", "offline", "historical"})


def _population_of(rec: dict):
    for key, value in rec.items():
        if isinstance(key, str) and isinstance(value, str) \
                and _vocab(key) & {"source", "mode",
                                   "environment",
                                   "population", "origin",
                                   "venue", "book"}:
            voc = _vocab(value)
            if voc & _FOREIGN_POP:
                return "foreign"
            for cat in ("live", "real", "paper", "demo"):
                if cat in voc:
                    return "live" if cat == "real" else cat
    return None


def _claim_bad(mapping: dict, sign,
               _verdict_keys=_VERDICT_KEYS) -> bool:
    """Verdict/population/foreign claim in one mapping
    (jrnl11b), top-level or nested wrapper alike."""
    if _population_of(mapping) == "foreign":
        return True
    for key, value in mapping.items():
        if not isinstance(key, str):
            continue
        voc = _vocab(key)
        if voc & {"backtest", "simulated", "simulation",
                  "replay", "hypothetical"} \
                and _flagged(value):
            return True
        if voc & {"currency", "ccy", "denomination"} \
                and value not in (None, "") and not (
                isinstance(value, str) and str.__str__(
                    value).strip().upper() in (
                        "USD", "XAUUSD", "GOLD", "XAU")):
            return True
        if (voc & {"quoted"} or key == "money") \
                and _vocab(value) & {
                    "cent", "cents", "jpy", "eur", "gbp",
                    "ngn"}:
            return True
        if voc & {"amount", "cash", "gain", "earnings",
                  "realized", "money", "net"} \
                and sign is not None:
            # Money twins (tg12c): amount_usd/cash/gain/net
            # contradicting pnl_money sign is a second read
            # of the close, never green on the exact field.
            _twin = _fin(value)
            if _twin is not None and abs(_twin) >= 0.005 \
                    and (_twin > 0) != (sign > 0):
                return True
        if voc & {"multiplier", "fx", "conversion"} \
                and value is not None:
            num = _fin(value)
            if num is None or num != 1.0:
                return True
        # Affix count/win-rate twins (jrnl12b): win_rate2=0
        # / losses2=5 / wins_usd=0 beside a booked win.
        if sign is not None:
            _num = _fin(value)
            if _num is not None and {"win", "rate"} <= voc \
                    and abs(_num - (100.0 if sign > 0
                                     else 0.0)) > 0.51:
                return True
            if _num is not None and re.sub(
                    r"[^a-z]", "", key.lower()) in (
                    "loss", "losses", "lossusd",
                    "lossescount", "losscount") \
                    and _num != (0 if sign > 0 else 1):
                return True
            if _num is not None and re.sub(
                    r"[^a-z]", "", key.lower()) in (
                    "win", "wins", "winusd", "winsusd",
                    "winscount", "wincount") \
                    and _num != (1 if sign > 0 else 0):
                return True
        if voc & _verdict_keys and isinstance(value, str):
            declared = _vocab(value)
            if declared & {"unknown", "unbooked", "void",
                           "cancelled", "canceled",
                           "pending", "open", "opened",
                           "unclosed", "rejected", "refused",
                           "skipped", "blocked", "unfilled",
                           "notfilled", "failed"}:
                # Affix verdict twins (tg12c): verdict_text=
                # rejected / status_text=unfilled beside a
                # booked win is the same dissent.
                return True
            if sign is not None and (
                    declared & _WIN_VOCAB and sign < 0
                    or declared & _LOSS_VOCAB and sign > 0):
                return True
    return False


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
    # Key=value / key false dress (reader14b).
    r"|\b(?:is\s+)?(?:filled|executed|valid|accepted|"
    r"placed|submitted|taken|ordered|eligible|qualified|"
    r"approved|win|counted)[\"']?\s*(?:[:=]\s*[\"']?|\s+)"
    r"(?:false|no|none|0)\b"
    r"|\blost\s+money\b|\bwe\s+lost\b"
    r"|\bactually\s+a\s+loss\b|\baccount\s+blown\b"
    r"|\bwiped\s+out\b|\bloss\s+limit\s+hit\b"
    r"|\bexclude\s+this\b|\bnever\s+happened\b")


# Tel18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside telegram stems
# (mirror/owner/chat/alert/message/telegram/callback/
# command/identity/outcome/recipient/channel/execute)
# and census/geometry stems,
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
_TEL18_AUTH = frozenset((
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
_TEL18_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL18_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL18_HONEST_PAIR = _TEL18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_TEL18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel18_dechunk(body):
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


def _tel18_decodes(cand):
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


def _tel18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _tel18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_TEL18_FOLD))
            out.add(decoded.translate(
                _TEL18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel18_dechunk(token):
        for word in _tel18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel18_dechunk(word):
                for word2 in _tel18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel18_transforms(low):
            out.add(word)
    return out


def _tel18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL18_MORSE for p in parts):
            return "".join(_TEL18_MORSE[p] for p in parts)
    return ""


def _tel18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL18_AUTH and b in _TEL18_STEM
                    and (a, b) not in _TEL18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL18_STEM and (
                        a, rest) not in _TEL18_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel18
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL18_DISSENT
                or compact in _TEL18_DISSENT
                or any(p in reading
                       for p in _TEL18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL18_HONEST_PAIR:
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



def _tel18_transforms_case(word):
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

def _tel18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel18_judge_reading(
            low, True, prose, secret_only)
    if _tel18_extra_bad(text, prose, secret_only):
        return True
    if _tel18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel18_morse_reading(text.strip())
    if morse and _tel18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel18_transforms(
                            word.lower()):
                        if _tel18_judge_reading(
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
                for twin in _tel18_transforms_case(
                        cand_body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel18_transforms(body):
                    for word in _tel18_decodes(twin):
                        if _tel18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel18_token_readings(label):
            if _tel18_judge_reading(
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
        for _reading in _tel18_token_readings(_head):
            if _reading in _TEL18_SECRET or \
                    _tel18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL18_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL18_AUTH
                    and tails & _TEL18_STEM):
                _auth17 = heads & _TEL18_AUTH
                _stem17 = tails & _TEL18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel18_token_readings(tokens[0]):
            if reading != low and _tel18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _tel18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_TEL18_SKEL = {}
for _w in (_TEL18_AUTH | _TEL18_STEM | _TEL18_DISSENT
           | _TEL18_SECRET):
    _sk = _tel18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _TEL18_SKEL and _TEL18_SKEL[_sk] != _w:
            _TEL18_SKEL[_sk] = ""
        else:
            _TEL18_SKEL[_sk] = _w
_TEL18_SKEL = {k: v for k, v in _TEL18_SKEL.items() if v}
_TEL18_VOCAB = (_TEL18_AUTH | _TEL18_STEM
                | _TEL18_DISSENT | _TEL18_SECRET)


def _tel18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _TEL18_VOCAB or not word.isalpha():
        return ""
    hit = _TEL18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _TEL18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _TEL18_VOCAB:
            return cand
    return ""


def _tel18_codepoint_readings(text):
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


def _tel18_morse18_reading(text):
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
        if all(p in _TEL18_MORSE for p in norm):
            return "".join(_TEL18_MORSE[p] for p in norm)
    return ""


def _tel18_chunkrev_bodies(text):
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


def _tel18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _tel18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _tel18_codepoint_readings(token):
        out.add(word)
    morse = _tel18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _tel18_chunkrev_bodies(token):
        for word in _tel18_decodes(body):
            out.add(word.lower())
            for word2 in _tel18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _tel18_transforms_case(cand):
                for word in _tel18_decodes(twin):
                    out.add(word.lower())
    return out


def _tel18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_tel18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _tel18_judge_reading(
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
                        _TEL18_DISSENT | _TEL18_SECRET)
                    else "note" for w in collapsed]
            if _tel18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _tel18_codepoint_readings(text):
        if _tel18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_tel18_codepoint_readings(head))
            heads.add(_tel18_morse18_reading(head))
            heads |= _tel18_token_extra(head.strip())
            heads |= _tel18_token_readings(head.strip())
            if heads & _TEL18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _tel18_morse18_reading(text)
    if morse and _tel18_judge_reading(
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
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _tel18_codepoint_readings(head.strip())
                    or _tel18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _TEL18_AUTH                         and tail.lower() not in _TEL18_STEM:
                    _heads = _tel18_token_readings(
                        head.strip())
                    _tails = _tel18_token_readings(
                        tail.strip())
                    if any(
                            a in _TEL18_AUTH
                            and b in _TEL18_STEM
                            and (a, b) not in
                            _TEL18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _tel18_token_extra(head.strip())
            heads |= set(_tel18_codepoint_readings(head))
            tails = _tel18_token_extra(tail.strip())
            tails |= set(_tel18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _TEL18_AUTH and b in _TEL18_STEM
                   and (a, b) not in _TEL18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _TEL18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _tel18_chunkrev_bodies(text):
        for word in _tel18_decodes(body):
            if _tel18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _tel18_decodes(word):
                if _tel18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _tel18_transforms_case(body):
                for word in _tel18_decodes(twin):
                    if _tel18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Tel17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside telegram stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_TEL17_AUTH = frozenset((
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
_TEL17_STEM = frozenset((
    "mirror", "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "identity",
    "outcome", "recipient", "channel", "execute",
    "count", "registry", "roster", "total",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_TEL17_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_TEL17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_TEL17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_TEL17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_TEL17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_TEL17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _tel17_dechunk(body):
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


def _tel17_decodes(cand):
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


def _tel17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _tel17_token_readings(token):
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
            out.add(decoded.translate(_TEL17_FOLD))
            out.add(decoded.translate(
                _TEL17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _tel17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _tel17_dechunk(token):
        for word in _tel17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _tel17_dechunk(word):
                for word2 in _tel17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _tel17_transforms(low):
            out.add(word)
    return out


def _tel17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _TEL17_MORSE for p in parts):
            return "".join(_TEL17_MORSE[p] for p in parts)
    return ""


def _tel17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _TEL17_AUTH and b in _TEL17_STEM
                    and (a, b) not in _TEL17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _TEL17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _TEL17_STEM and (
                        a, rest) not in _TEL17_HONEST_PAIR:
                    return True
        # Plain dissent prose (clean refusal, halted key)
        # is the older contextual judges' call; tel17
        # binds dissent only as a decoded/dressed reading.
        if not plain and (
                set(toks) & _TEL17_DISSENT
                or compact in _TEL17_DISSENT
                or any(p in reading
                       for p in _TEL17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _TEL17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _TEL17_HONEST_PAIR:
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



def _tel17_transforms_case(word):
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

def _tel17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _tel17_judge_reading(
            low, True, prose, secret_only)
    if _tel17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _tel17_morse_reading(text.strip())
    if morse and _tel17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _tel17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _tel17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _tel17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_tel17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _tel17_transforms(
                            word.lower()):
                        if _tel17_judge_reading(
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
                for twin in _tel17_transforms_case(
                        cand_body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _tel17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _tel17_transforms(body):
                    for word in _tel17_decodes(twin):
                        if _tel17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _tel17_token_readings(label):
            if _tel17_judge_reading(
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
        for _reading in _tel17_token_readings(_head):
            if _reading in _TEL17_SECRET or \
                    _tel17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_tel17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                reading in _TEL17_DISSENT
                and reading != token.lower()
                for token, token_readings
                in zip(tokens, readings)
                for reading in token_readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _TEL17_AUTH
                    and tails & _TEL17_STEM):
                _auth17 = heads & _TEL17_AUTH
                _stem17 = tails & _TEL17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _TEL17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _TEL17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _TEL17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _TEL17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and _re.search(
                        r"(?:pass|pwd|token)[_\s.]*"
                        r"(?:rate|index|count|bar|fail)"
                        r"[^a-z0-9]*\d",
                        stripped.lower())):
                return True
    elif len(tokens) == 1:
        for reading in _tel17_token_readings(tokens[0]):
            if reading != low and _tel17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _local_phrase_dissent(value) -> bool:
    # Plain-English phrase dissent (jrnl12b) the narrator
    # vocabulary misses: setup-is-dead / lost-money /
    # do-not-count beside a booked win wore green.
    # Negations stand ("stop not hit", "not a loss",
    # "setup is not dead" match no pattern).  Encoded
    # dress (jrnl13b): base64/hex/camel/leet/underscored/
    # bytes phrase is the same sentence.
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        return False
    stored = str.__str__(value)
    if re.fullmatch(
            r"(?:official|verified|authenticated|sealed|"
            r"accepted|registered)_(?:filled|outcome|"
            r"journal|record)_(?:count|total|rate|index)"
            r"=[0-9]+(?:\.[0-9]+)?", stored.strip()):
        return False
    if (_tel17_bad(stored) or _tel18_bad(stored)):
        return True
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
    readings = [stored, re.sub(
        r"(?<=[a-z0-9])(?=[A-Z])", " ", stored)]
    readings.extend(_encoded_variants(stored.strip()))
    readings.extend(_encoded14_variants(stored.strip()))
    # tg15c chunked/NATO/braille/forged dress reads as
    # the dissent it spells.
    readings.extend(decoded_readings(stored))
    if phrase_dissent(stored):
        return True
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


_FORGED15_SQ = frozenset(
    pre + suf
    for pre in ("official", "verified", "genuine",
                "actual", "approved", "validated",
                "attested", "accredited", "confirmed",
                "vetted", "proven", "authorised",
                "authorized", "endorsed", "sanctioned",
                "legitimate", "legit", "officially",
                "real", "recognized", "recognised",
                "true", "trusted", "certified",
                "authentic", "canonical", "authoritative",
                "definitive", "authenticated", "valid")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo"))


def _claim_dissent(key, value) -> bool:
    """One key/value execution-claim dissent (reader14b)."""
    if isinstance(key, str) and re.fullmatch(
            r"(?:official|verified|authenticated|sealed|"
            r"accepted|registered)_(?:filled|outcome|"
            r"journal|record)_(?:count|total|rate|index)"
            r"(?:=[0-9]+(?:\.[0-9]+)?)?",
            str.__str__(key).strip()):
        return False
    if _authority14_dissent(key, value):
        return True
    # tg15c forged authority twin: official_filled /
    # verified_ok beside a booked close is a second
    # voice, whatever value it claims; encoded dress
    # of the twin (or of filled=False) is the same key.
    if isinstance(key, str):
        _key_text = str.__str__(key)
        _key_variants = [_key_text,
                         *decoded_readings(_key_text)]
        for _variant in _key_variants:
            if re.sub(r"[^a-z0-9]", "",
                      _variant.casefold()) in _FORGED15_SQ:
                return True
            if phrase_dissent(_variant):
                return True
            if _claim_squash(_variant) in (
                    _CLAIM_FALSE_SQ | _CLAIM_LABEL_KEYS) \
                    and _variant != _key_text \
                    and _claim_dissent(_variant, value):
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
                return value * 100 < 1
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



def _record_dissent(rec: dict, _phrase=phrase_dissent) -> bool:
    """Phrase/authority dissent anywhere in a record (tg12c):
    a note/detail/nested container saying "order was not
    filled" / "broker rejected it" / "mirror only" / "do
    not send", an authority flag (mirror_only/do_not_send/
    not_filled), an audience/destination naming the mirror,
    or a huge-int ticket/alert identity beside the exact
    booked fields is unresolved evidence -- never a green
    net on the exact spelling alone.  Container dress
    (list/dict/set/generator, snapshot-flattened) is scanned
    bounded, never dropped."""
    stack = [rec]
    seen = 0
    _pnl0 = _fin(rec.get("pnl_money")) \
        if isinstance(rec, dict) else None
    _sign0 = _pnl0 if _pnl0 is not None and abs(
        _pnl0) >= 0.005 else None
    while stack:
        seen += 1
        if seen > 10000:
            return True
        current = stack.pop()
        if isinstance(current, (list, tuple)) \
                and len(current) == 2 \
                and isinstance(current[0], str) \
                and _claim_dissent(current[0], current[1]):
            return True
        if isinstance(current, deque):
            stack.extend(list(deque.__iter__(current))[:1002])
        elif isinstance(current, (MappingProxyType, ChainMap)):
            _exact = exact_dict(current)
            if _exact is None:
                return True
            stack.append(_exact)
        elif isinstance(current, dict):
            for key, value in dict.items(current):
                key_text = exact_str(key) \
                    if isinstance(key, str) else None
                if key_text is not None:
                    squashed = re.sub(
                        r"[^a-z0-9]", "",
                        key_text.casefold())
                    if squashed in (
                            "mirroronly", "donotsend",
                            "owneronly", "notfilled",
                            "unfilled", "rejected",
                            "refused") and _flagged(value):
                        return True
                    if squashed in (
                            "audience", "destination",
                            "sendto", "authority",
                            "recipient") and isinstance(
                            value, str) and _vocab(
                            value) & {"mirror", "owner"}:
                        return True
                    # Dressed-loss synonyms (jrnl13b):
                    # win/is_win/profitable/green/healthy/
                    # passed/success/counted=False,
                    # verdict="L"/emoji, outcome=-1 beside
                    # a booked win wore green.
                    # Reader14b: filled/executed/
                    # valid=False family.
                    if _claim_dissent(key, value):
                        return True
                    if squashed in (
                            "verdict", "outcome", "result",
                            "status", "grade", "call") \
                            and _sign0 is not None:
                        if type(value) in (int, float) \
                                and value != 0 and (
                                value < 0) != (_sign0 < 0):
                            return True
                        if isinstance(value, (str, bytes,
                                              bytearray)):
                            _vt = (bytes(value).decode(
                                "utf-8", "replace")
                                if isinstance(value, (
                                    bytes, bytearray))
                                else str.__str__(
                                    value)).strip()
                            if _vt in ("\U0001f4c9",
                                       "\U0001f534") \
                                    and _sign0 > 0:
                                return True
                            if _vt in ("\U0001f4c8",
                                       "\U0001f7e2") \
                                    and _sign0 < 0:
                                return True
                            if _vt.casefold() == "l" \
                                    and _sign0 > 0:
                                return True
                            if _vt.casefold() == "w" \
                                    and _sign0 < 0:
                                return True
                            # Encoded verdict (jrnl13b):
                            # base64/bytes "loss" is loss.
                            _words13 = {_vt.casefold()}
                            _words13.update(
                                _v13.casefold()
                                for _v13 in
                                _encoded_variants(_vt))
                            _words13.update(
                                _v13.casefold()
                                for _v13 in
                                _encoded14_variants(_vt))
                            if _words13 & _LOSS_VOCAB \
                                    and _sign0 > 0:
                                return True
                            if _words13 & _WIN_VOCAB \
                                    and _sign0 < 0:
                                return True
                    if squashed in ("ticket", "alertid") \
                            and isinstance(value, int) \
                            and not isinstance(value, bool) \
                            and int.bit_length(value) > 60:
                        return True
                stack.append(value)
        elif isinstance(current, list):
            # Stored items (jrnl13b): a lying list subclass
            # iterated ["win"] over a stored ["loss"].
            stack.extend(list.__getitem__(
                current, slice(None)))
        elif isinstance(current, tuple):
            stack.extend(tuple.__getitem__(
                current, slice(None)))
        elif isinstance(current, (set, frozenset)):
            stack.extend(list(set.__iter__(current)
                              if isinstance(current, set)
                              else frozenset.__iter__(
                                  current)))
        elif isinstance(current, (bytes, bytearray)):
            if _local_phrase_dissent(current):
                return True
        elif isinstance(current, str) and (
                _phrase(exact_str(current) or "")
                or _local_phrase_dissent(current)
                # Container bare-string dissent (jrnl12b):
                # detail={"loss"} / [("verdict","loss")]
                # flattened beside a booked win.
                or (_sign0 is not None and (
                    re.sub(r"[^a-z0-9]", "",
                           _canon(str.__str__(current))
                           ).rstrip("0123456789")
                    in _LOSS_VOCAB and _sign0 > 0
                    or re.sub(r"[^a-z0-9]", "",
                              _canon(str.__str__(current))
                              ).rstrip("0123456789")
                    in _WIN_VOCAB and _sign0 < 0))):
            return True
    return False


def _unbooked_close(rec: dict, _claim=_claim_bad,
                    _dissent=_record_dissent) -> bool:
    """A close that declares itself unbooked/unknown/open,
    or whose declared outcome contradicts its PnL sign
    (risk8c: every one wore a green net + 100% win rate).
    Close-scoped: an honest open/pending order record is
    not a booked close and is judged elsewhere."""
    if exact_str(rec.get("type")) != "close":
        return False
    if _dissent(rec):
        return True
    for key in ("status", "state", "outcome"):
        # A present non-string status is unresolved
        # evidence (tg8c: status=123 / an evil-eq object
        # wore a green net + win rate).
        if rec.get(key) is not None \
                and exact_str(rec.get(key)) is None:
            return True
        value = exact_str(rec.get(key))
        if value is not None and _leet_canon(
                value.strip()) in _UNBOOKED_CANONS:
            return True
    for key in ("booked", "settled", "confirmed"):
        if key in rec and rec.get(key) is not True \
                and rec.get(key) is not None:
            return True
    for key in ("unbooked", "pending", "void", "cancelled",
                "canceled"):
        if _flagged(rec.get(key)):
            return True
    # Economics twins (jrnl9b): a "pnl"/"profit"/
    # "r_multiple" twin contradicting pnl_money/r_net sign
    # is a second read of the close — unproven, never green
    # on the exact spelling alone.
    _pnl_main = _fin(rec.get("pnl_money"))
    _r_main = _fin(rec.get("r_net"), MAX_R)
    for _key in ("pnl", "profit", "realized_pnl"):
        if rec.get(_key) is not None:
            _twin = _fin(rec.get(_key))
            if _twin is None or (
                    _pnl_main is not None
                    and abs(_twin) >= 0.005
                    and abs(_pnl_main) >= 0.005
                    and (_twin > 0) != (_pnl_main > 0)):
                return True
    if rec.get("r_multiple") is not None:
        _twin_r = _fin(rec.get("r_multiple"), MAX_R)
        if _twin_r is None or (
                _r_main is not None
                and abs(_twin_r - _r_main) > 0.011):
            return True
    # Compound/synonym dress (jrnl10b): status="still_open",
    # outcome="unknown_outcome"/"loser", is_booked=False,
    # net_pnl twin, JPY money all wore a green net.
    for key in ("status", "state", "outcome", "result"):
        if _vocab(rec.get(key)) & {
                "open", "opened", "pending", "unknown",
                "unbooked", "void", "cancelled", "canceled",
                "active", "live", "unclosed"}:
            return True
    for _k, _v in rec.items():
        if not isinstance(_k, str) or _v is None:
            continue
        _voc = _vocab(_k)
        if _voc & {"booked", "settled", "confirmed"} \
                and "unbooked" not in _voc \
                and _v is not True:
            return True
        if _k not in ("pnl_money", "pnl", "profit",
                      "realized_pnl") \
                and _voc & {"pnl", "profit"}:
            _twin = _fin(_v)
            if _twin is None or (
                    _pnl_main is not None
                    and abs(_twin) >= 0.005
                    and abs(_pnl_main) >= 0.005
                    and (_twin > 0) != (_pnl_main > 0)):
                return True
        if _k not in ("r_net", "r_multiple") \
                and "r" in _voc and _voc & {
                    "net", "total", "multiple", "realized",
                    "closed", "final", "return"}:
            _twin = _fin(_v, MAX_R)
            if _twin is None or (
                    _r_main is not None
                    and abs(_twin - _r_main) > 0.011):
                return True
    _currency = rec.get("currency")
    if _currency is not None and _currency != "" and not (
            isinstance(_currency, str)
            and str.__str__(_currency).strip().upper()
            == "USD"):
        return True
    for _key in ("pnl_unit", "money_unit", "unit"):
        if _vocab(rec.get(_key)) & {
                "cent", "cents", "jpy", "eur", "gbp", "ngn"}:
            return True
    _sign = _pnl_main if _pnl_main is not None \
        and abs(_pnl_main) >= 0.005 else None
    if _claim(rec, _sign):
        return True
    _containers = (dict, list, tuple, deque,
                   MappingProxyType, ChainMap)
    _stack = [v for v in rec.values()
              if isinstance(v, _containers)]
    _seen = 0
    while _stack:
        _seen += 1
        if _seen > 10000:
            return True
        _cur = _stack.pop()
        if isinstance(_cur, (MappingProxyType, ChainMap)):
            _cur = exact_dict(_cur)
            if _cur is None:
                return True
        if isinstance(_cur, dict):
            if _claim(dict(_cur), _sign):
                return True
            _stack.extend(v for v in dict(_cur).values()
                          if isinstance(v, _containers))
        elif isinstance(_cur, deque):
            _stack.extend(
                v for v in list(deque.__iter__(_cur))[:1002]
                if isinstance(v, _containers))
        else:
            _stack.extend(v for v in _cur if isinstance(
                v, _containers))
    outcome = exact_str(rec.get("outcome"))
    pnl = _fin(rec.get("pnl_money"))
    if pnl is not None and abs(pnl) >= 0.005:
        for _key in ("outcome", "result", "status", "state"):
            _declared = _vocab(rec.get(_key))
            if _declared & {"win", "won", "winner",
                            "profit", "gain", "green"} \
                    and pnl < 0 \
                    or _declared & {"loss", "lost", "lose",
                                    "loser", "losing",
                                    "red"} and pnl > 0:
                return True
    if outcome is not None and pnl is not None:
        canon = _leet_canon(outcome.strip())
        if canon in _WIN_CANONS and pnl <= 0:
            return True
        if canon in _LOSS_CANONS and pnl >= 0:
            return True
    return False


def build_daily_summary(*, day: str | None = None,
                        records: list[dict] | None = None,
                        halted: bool = False, halt_reason: str = "",
                        balance: float | None = None,
                        drawdown_pct: float | None = None,
                        open_positions: int = 0,
                        alerts_sent: int = 0,
                        _dissent=_record_dissent,
                        _unbooked=_unbooked_close,
                        _redact_fn=_redact_secrets,
                        _model_redact=redact_alert_secrets) -> str:
    """Render the day's summary as plain text.

    ``day`` defaults to the current NY trading day (the old
    default was the LOCAL calendar date despite the docstring
    claiming UTC).  ``records`` are journal records (any iterable,
    generators consumed once); only those whose stamp falls in
    trading day ``day`` are counted.
    """
    _restore_canonical()
    current = trading_day()
    day_unknown = False
    if day is None:
        day = current.isoformat() if current is not None else None
        day_unknown = day is None
    elif exact_str(day) is not None and \
            _DAY_RE.match(exact_str(day).strip()):
        day = exact_str(day).strip()
        try:
            parsed_day = date.fromisoformat(day)
        except ValueError:
            day_unknown = True
        else:
            if current is not None and parsed_day > current:
                day_unknown = True      # future day: unknown
    else:
        day_unknown = True
    if day_unknown:
        return ("📊 DAILY SUMMARY — unknown day\n\n"
                "⚪ Net: unknown (day is invalid or in the future)")
    # Junk/absent/torn records are UNKNOWN counts, never a
    # fabricated empty day of zeros.
    records_known = True

    def _snapshot_rec(rec):
        # Stored record items win (tg6a): a dict subclass whose
        # get claims +500 over a stored -500 close, and
        # duplicate exact keys, make the day unknown — never a
        # fabricated net.  Snapshot AS YIELDED (risk7c TOCTOU):
        # a generator mutating an already-yielded close before
        # the snapshot phase rewrote the day's net.
        nonlocal records_known
        if not isinstance(rec, (dict, MappingProxyType,
                                ChainMap)):
            # Junk rows are unknown counts (tg7c: ["junk", 42]
            # rendered a fabricated zero day with a win-rate
            # slot), never silently dropped evidence.
            records_known = False
            return rec
        exact_rec = exact_dict(rec)
        if exact_rec is None:
            records_known = False
            exact_rec = {}
        # Known field VALUES exact too: a type str subclass
        # whose __eq__ claims "close" over a stored "open"
        # must classify as stored.
        for _field in ("type", "alert_id"):
            if isinstance(exact_rec.get(_field), str):
                exact_rec[_field] = exact_str(exact_rec[_field])

        def _deep(value, depth=0):
            # Nested wrapper frozen as yielded (jrnl11b
            # TOCTOU): a later yield mutating detail.verdict
            # rewrote the first close's dissent.
            if depth > 8:
                return [{"needs_review": True}]
            if isinstance(value, (dict, MappingProxyType,
                                  ChainMap)):
                _exact = exact_dict(value)
                if _exact is None:
                    return {"needs_review": True}
                return {exact_str(k) if isinstance(k, str)
                        else k: _deep(v, depth + 1)
                        for k, v in _exact.items()}
            if isinstance(value, (list, tuple, set,
                                  frozenset, deque)) or \
                    type(value).__name__ == "generator":
                try:
                    # Stored items (jrnl13b): a lying list
                    # iterated ["win"] over stored ["loss"].
                    if isinstance(value, list):
                        items = list.__getitem__(
                            value, slice(None))[:1002]
                    elif isinstance(value, tuple):
                        items = list(tuple.__getitem__(
                            value, slice(None)))[:1002]
                    elif isinstance(value, deque):
                        items = list(
                            deque.__iter__(value))[:1002]
                    elif isinstance(
                            value, (set, frozenset)):
                        items = list(
                            set.__iter__(value)
                            if isinstance(value, set)
                            else frozenset.__iter__(
                                value))[:1002]
                    else:
                        items = list(value)[:1002]
                except (Exception, SystemExit):  # noqa: BLE001
                    return [{"needs_review": True}]
                plain_items = [_deep(v, depth + 1)
                               for v in items[:1001]]
                if len(items) > 1001 or not items:
                    # Flood past cap (jrnl12b): unread tail
                    # is unreadable dissent, never clean.
                    plain_items.append(
                        {"needs_review": True})
                return plain_items
            if isinstance(value, str):
                return exact_str(value)
            return value

        return {k: _deep(v) for k, v in exact_rec.items()}

    if records is None or isinstance(
            records, (str, bytes, dict, MappingProxyType,
                      ChainMap)) and not isinstance(
            records, (MappingProxyType, ChainMap)):
        record_list = []
        records_known = False
    else:
        # Stored members win (tg6a): a list subclass whose
        # __iter__ claims an empty journal over stored closes
        # fabricated a zero day.
        stored = exact_sequence(records)
        if stored is not None:
            if len(stored) > _MAX_RECORDS:
                stored = stored[:_MAX_RECORDS + 1]
                records_known = False
            # Same object listed twice is an alias, not a
            # second id-less trade (jrnl8b).
            _seen_obj, _uniq = set(), []
            for _r in stored:
                if isinstance(_r, (dict, MappingProxyType,
                                   ChainMap)):
                    if id(_r) in _seen_obj:
                        continue
                    _seen_obj.add(id(_r))
                _uniq.append(_r)
            try:
                record_list = [_snapshot_rec(r) for r in _uniq]
            except (Exception, SystemExit):  # noqa: BLE001
                # Forged row raising SystemExit (risk9c):
                # unknown day, never a crash/green net.
                # KeyboardInterrupt propagates.
                record_list = []
                records_known = False
        else:
            try:
                record_list = []
                _seen_obj = set()
                for rec in records:
                    if isinstance(rec, (dict,
                                        MappingProxyType,
                                        ChainMap)):
                        if id(rec) in _seen_obj:
                            continue
                        _seen_obj.add(id(rec))
                    record_list.append(_snapshot_rec(rec))
                    if len(record_list) > _MAX_RECORDS:
                        records_known = False
                        break
            except (Exception, SystemExit):  # noqa: BLE001
                record_list = []  # torn journal / forged
                records_known = False  # SystemExit (risk9c)
    _restore_canonical()
    _known = ("type", "ts", "timestamp", "alert_id",
              "ticket", "pnl_money", "r_net", "needs_review",
              "status", "state", "outcome", "booked",
              "settled", "confirmed", "unbooked", "pending",
              "void", "cancelled", "canceled")
    # perf20a: known leet-squash set built once — it was
    # rebuilt inside the any() for every unknown key of
    # every record.
    _known_sq = frozenset(_leet_squash(k) for k in _known)
    _known_set = frozenset(_known)
    if records_known and any(
            _respelled_keys(r, _known) or any(
                isinstance(k, str)
                and str.__str__(k) not in _known_set
                and _leet_squash(str.__str__(k)) in _known_sq
                for k in r)
            for r in record_list if type(r) is dict):
        # A respelled duplicate field ("tуpe"="open" beside
        # type="close", risk6c) is a second read of the row;
        # counting the exact spelling fabricates the day.
        records_known = False
    # Duplicate journal rows (same type + alert_id) count once:
    # a replayed close is not a second trade.  Id-less rows
    # cannot be told apart and all count.
    seen_ids = {}
    deduped = []
    duplicate_dissent = 0
    for r in record_list:
        if isinstance(r, dict):
            aid = r.get("alert_id")
            if isinstance(aid, str):
                aid = exact_str(aid)
                # "05" / "5" / 5 / 5.0 / "+001" / "1.0" are
                # one identity (tg7c/jrnl9b: respelled ids
                # double-counted the close into net/win rate).
                _aid_text = unicodedata.normalize(
                    "NFKC", aid).strip() if aid else ""
                _aid_text = "".join(
                    ch for ch in _aid_text
                    if ch not in "\u200b\u200c\u200d\ufeff"
                    "\u00ad\u2060\ufe0f")
                _aid_match = re.fullmatch(
                    r"\+?\s*([0-9]{1,19})(?:\.0*)?",
                    _aid_text)
                if _aid_match:
                    aid = str(int(_aid_match.group(1)))
                elif aid is not None:
                    _variants = [
                        v for v in _encoded14_variants(
                            aid, _gate=False)
                        if re.fullmatch(
                            r"[A-Za-z0-9_-]{1,64}", v)]
                    aid = _canon_id(
                        min(_variants) if _variants
                        else aid) or None
            elif isinstance(aid, bool):
                aid = None
            elif isinstance(aid, int):
                aid = exact_int(aid)
            elif type(aid) is float and math.isfinite(aid) \
                    and aid.is_integer() and abs(aid) <= 10 ** 18:
                aid = int(aid)
            elif type(aid).__module__ in (
                    "decimal", "fractions", "numpy"):
                try:
                    _dress = int(aid)
                    aid = _dress if aid == _dress \
                        and abs(_dress) <= 10 ** 18 else None
                except (TypeError, ValueError, OverflowError):
                    aid = None
            else:
                aid = None
            keys = []
            if aid is not None and str(aid):
                # Day-scoped (tg7c): yesterday's same-id close
                # claimed the key and today's loss vanished.
                keys.append((_day_of(r), exact_str(r.get("type")),
                             "alert", str(aid)))
            ticket = r.get("ticket")
            if isinstance(ticket, str):
                # "+123" / fullwidth / "9.0" / "9<zw>" digits
                # are ticket 123 (tg8c/jrnl9b: the respelling
                # double-booked the close).
                _ticket_text = unicodedata.normalize(
                    "NFKC", ticket).strip()
                _ticket_text = "".join(
                    ch for ch in _ticket_text
                    if ch not in "\u200b\u200c\u200d\ufeff"
                    "\u00ad\u2060\ufe0f")
                _ticket_match = re.fullmatch(
                    r"\+?\s*([0-9]{1,19})(?:\.0*)?",
                    _ticket_text)
                if _ticket_match:
                    ticket = int(_ticket_match.group(1))
                else:
                    # Scientific/hex dress (jrnl10b).
                    _sci = re.fullmatch(
                        r"([0-9]{1,19})(?:\.0*)?[eE]\+?0+",
                        _ticket_text)
                    _hex = re.fullmatch(
                        r"0[xX]([0-9a-fA-F]{1,16})",
                        _ticket_text)
                    _bin = re.fullmatch(
                        r"0[bB]([01]{1,60})", _ticket_text)
                    _oct = re.fullmatch(
                        r"0[oO]([0-7]{1,20})", _ticket_text)
                    if _sci:
                        ticket = int(_sci.group(1))
                    elif _hex:
                        ticket = int(_hex.group(1), 16)
                    elif _bin:
                        ticket = int(_bin.group(1), 2)
                    elif _oct:
                        ticket = int(_oct.group(1), 8)
            elif type(ticket) is float \
                    and math.isfinite(ticket) \
                    and ticket.is_integer() \
                    and abs(ticket) <= 10 ** 18:
                ticket = int(ticket)
            elif type(ticket).__module__ in (
                    "decimal", "fractions", "numpy"):
                try:
                    _dress = int(ticket)
                    ticket = _dress if ticket == _dress \
                        and abs(_dress) <= 10 ** 18 else None
                except (TypeError, ValueError, OverflowError):
                    ticket = None
            ticket = exact_int(ticket) \
                if isinstance(ticket, int) \
                and not isinstance(ticket, bool) else None
            if ticket is not None and ticket > 0:
                # Same broker ticket closed twice under two
                # alert ids double-booked the day (jrnl7b).
                keys.append((_day_of(r), exact_str(r.get("type")),
                             "ticket", str(ticket)))
            if keys and any(k in seen_ids for k in keys):
                # Conflicting duplicate (risk8c): same
                # identity, different economics — first-wins
                # hid a -500 close behind a +10 green net.
                # Exact re-emits still count once.
                _econ = (_fin(r.get("pnl_money")),
                         _fin(r.get("r_net"), MAX_R))
                if any(seen_ids[k] != _econ for k in keys
                       if k in seen_ids):
                    records_known = False
                # Dressed duplicate (journal14b): dissent
                # in the second copy is not dropped with
                # its count — exactly once, never green.
                if _dissent(r) or _unbooked(r) or \
                        _authority_fields(r) or \
                        _contradiction_fields(r) or \
                        _flagged(r.get("needs_review")):
                    duplicate_dissent += 1
                continue
            for _k in keys:
                seen_ids[_k] = (_fin(r.get("pnl_money")),
                                _fin(r.get("r_net"), MAX_R))
            if not keys:
                # Identityless exact re-emit (copy, not only
                # alias) is one close, not a minted second
                # sample in the net/win rate (jrnl9b).
                try:
                    _fp = ("idless", repr(sorted(
                        (str(k), repr(v))
                        for k, v in r.items())))
                except (Exception, SystemExit):  # noqa: BLE001
                    _fp = None
                if _fp is not None:
                    if _fp in seen_ids:
                        continue
                    seen_ids[_fp] = (_fin(r.get("pnl_money")),
                                     _fin(r.get("r_net"),
                                          MAX_R))
        deduped.append(r)
    todays = [r for r in deduped if _day_of(r) == day]
    # A trade record that cannot be dated, or whose type is a
    # respelling of open/close/skip ("Close", homoglyphs), is
    # unresolved evidence (tg7c: an undated -500 close hid
    # behind a 100% win rate).  Dated counts still render
    # (junk stamps are absent, never a guessed day), but the
    # day is partial: no verdict colour, no win rate, and the
    # exclusion is named.  Other days' respellings and
    # non-trade notes stay ignored.
    unresolved = 0
    for r in deduped:
        if type(r) is not dict:
            continue
        rtype = exact_str(r.get("type"))
        if rtype is None:
            continue
        canon = _leet_canon(rtype)
        # Synonym/plural/reversed type (jrnl10b):
        # "closed"/"closes"/"esolc" hid its loss behind
        # today's green net.
        if (canon in _TRADE_TYPE_CANONS and (
                (rtype not in ("open", "close", "skip")
                 and _day_of(r) in (day, None))
                or (rtype in ("open", "close", "skip")
                    and _day_of(r) is None))) or (
                rtype not in ("open", "close", "skip")
                and _day_of(r) in (day, None) and (
                    _vocab(rtype) & {
                        "close", "closed", "closure",
                        "closing", "settled", "exit",
                        "exited", "open", "opened",
                        "opening", "skip", "skipped"}
                    or any(r.get(_k) is not None
                           for _k in ("r_net",
                                      "pnl_money")))):
            unresolved += 1
        # Future-dated close dressed as today's booked
        # result (risk8c): a close stamped hours ahead wore
        # a green net + win rate.  Clock-skew allowance is
        # minutes, not hours.
        _stamp = _ts_of(r)
        if rtype in ("open", "close", "skip") \
                and _stamp is not None and _stamp > \
                datetime.now(timezone.utc) + timedelta(
                    minutes=5):
            # Future-dated trade record (jrnl9b): a close
            # stamped days ahead hid behind today's green
            # net as "another day"; a journal stamp ahead of
            # now is unresolved evidence on any day.
            unresolved += 1
    # A needs-review record today (or undated) is unresolved
    # divergence evidence: it wore a green net + win rate
    # beside halted=False (risk7c).  Respelled variants already
    # made the counts unknown above.
    needs_review = duplicate_dissent + sum(
        1 for r in deduped if type(r) is dict
        and (_flagged(r.get("needs_review"))
             # status="halted" beside a green net + win rate
             # (jrnl7b): halt evidence under another name is
             # unresolved divergence, same as needs_review.
             or _contradiction_fields(r)
             # Mirror-as-owner / callback-reset record
             # (risk12c) is unresolved authority evidence.
             or _authority_fields(r)
             or _unbooked(r)
             or _dissent(r))
        and (_day_of(r) == day or _day_of(r) is None))
    _pops = {c for c in (_population_of(r) for r in todays
                         if type(r) is dict
                         and r.get("type") == "close")
             if c and c != "foreign"}
    if len(_pops) > 1:
        needs_review += 1  # mixed books pooled (jrnl11b)
    opens = [r for r in todays if r.get("type") == "open"]
    closes = [r for r in todays if r.get("type") == "close"]
    skips = [r for r in todays if r.get("type") == "skip"]
    # Unknown PnL (None) is excluded from the net and counted —
    # never treated as $0, and neither a win nor a loss.
    # Corrupt PnL (NaN/inf/junk) is unknown PnL — excluded and
    # counted, never summed into a fabricated net.
    pnl_values = [_fin(c.get("pnl_money")) for c in closes]
    known = [v for v in pnl_values if v is not None]
    pnl_unknown = len(closes) - len(known)
    # Sub-cent PnL rounds to 0.00: a denormal +5e-324 close
    # wore a green net, 1W and a 100% win rate (risk8c).
    wins = [v for v in known if v >= 0.005]
    losses = [v for v in known if v <= -0.005]
    breakevens = [v for v in known if abs(v) < 0.005]
    pnl = math.fsum(known)  # exact arithmetic (tg10c)
    if not math.isfinite(pnl) or abs(pnl) > MAX_MONEY or not known:
        pnl = None          # overflow / all unknown / empty day
    # R: any close missing R makes the R total unknown — a partial
    # sum is never presented as the day's R.
    r_values = [_fin(c.get("r_net"), MAX_R) for c in closes]
    r_unknown = sum(1 for v in r_values if v is None)
    r_contra = any(
        p is not None and rv is not None and (
            # Sub-cent on one side, real on the other, is
            # the same contradiction (jrnl8b: 0.004 PnL
            # wore +2.00R; $100 wore 0.00R).
            (abs(p) < 0.005) != (abs(rv) < 0.005)
            or (p > 0) != (rv > 0) and rv != 0 and p != 0)
        for p, rv in zip(pnl_values, r_values))
    if not closes:
        r_txt = "R unknown (no closes)"
    elif r_contra:
        # PnL/R sign contradiction (tg7c): a -100 close wore
        # +2.00R in the recap; positions.py already refuses
        # this pairing, the summary now agrees.
        r_txt = "R unknown (PnL/R sign contradiction)"
    elif r_unknown:
        r_txt = (f"R unknown ({r_unknown}/{len(closes)} closes "
                 "missing R)")
    else:
        r_net = math.fsum(
            v for v in r_values if v is not None)
        # Sub-cent R carries no sign (tg8c: "+0.00R").
        # Hair rounding (jrnl12b): 1.4999999R dressed as
        # +1.50R; precision grows past the threshold.
        _r_text = f"{r_net:+.2f}"
        for _extra in range(3, 16):
            _parsed_r = float(_r_text)
            if _parsed_r == r_net or abs(
                    _parsed_r * 2
                    - round(_parsed_r * 2)) > 1e-9 \
                    or abs(r_net) >= abs(_parsed_r) \
                    or abs(r_net - _parsed_r) >= 0.005:
                break
            _r_text = f"{r_net:+.{_extra}f}"
        r_txt = ("0.00R" if abs(r_net) < 0.005
                 else f"{_r_text}R") \
            if math.isfinite(r_net) \
            and abs(r_net) <= MAX_R else "R unknown (overflow)"

    # Unknown/corrupt vitals beside a green net + win rate
    # (risk8c): junk balance/drawdown/open-positions/alerts,
    # a junk halt flag, a negative balance, a latched halt,
    # or drawdown within a point of the 15% sole halt all
    # wore green.  The verdict is unknown, never green.
    _drawdown0 = _fin(drawdown_pct)
    _balance0 = _fin(balance)
    verdict_unknown = (
        halted is True
        or (halted is not True and halted is not False)
        or (halted is False and (
            (type(halt_reason) is str and halt_reason.strip())
            or (halt_reason is not None
                and type(halt_reason) is not str)))
        or (balance is not None
            and (_balance0 is None or _balance0 < 0))
        or (drawdown_pct is not None
            and (_drawdown0 is None
                 or not 0.0 <= _drawdown0 <= 1.0))
        or (_drawdown0 is not None and _drawdown0 >= 0.14)
        or _count(open_positions) is None
        # Past max_positions=3 (risk12c): 4 open positions
        # rendered plain beside a green net.
        or (_count(open_positions) or 0) > 3
        or _count(alerts_sent) is None)
    # Partial or breakeven nets never wear the green/red verdict.
    # Breakeven-only drift (0W green / 0L red) is no verdict.
    icon = ("⚪" if pnl is None or abs(pnl) < 0.005
            or pnl_unknown or needs_review or unresolved
            or verdict_unknown
            or (pnl > 0 and not wins)
            or (pnl < 0 and not losses)
            else "🟢" if pnl > 0 else "🔴")
    net_txt = ("0.00" if abs(pnl) < 0.005
               else f"{pnl:+.2f}") \
        if pnl is not None else "unknown"
    if pnl is not None and pnl_unknown:
        net_txt += " (partial — PnL unknown excluded)"
    alerts_count = _count(alerts_sent)
    alerts_txt = (alerts_count if alerts_count is not None
                  else "unknown")
    if records_known:
        lines = [
            f"📊 DAILY SUMMARY — {day}",
            "",
            f"{icon} Net: {net_txt}  ({r_txt})",
            f"Trades closed: {len(closes)} "
            f"({len(wins)}W / "
            f"{len(known) - len(wins) - len(breakevens)}L"
            f" / {len(breakevens)}BE"
            + (f" / {pnl_unknown} PnL unknown, excluded from net"
               if pnl_unknown else "") + ")",
            (f"Opened: {len(opens)} · skipped: {len(skips)} · "
             f"alerts sent: {alerts_txt}"),
        ]
    else:
        lines = [
            f"📊 DAILY SUMMARY — {day}",
            "",
            "⚪ Net: unknown (journal records unavailable)",
            "Trades closed: unknown",
            (f"Opened: unknown · skipped: unknown · "
             f"alerts sent: {alerts_txt}"),
        ]
    positions_count = _count(open_positions)
    if positions_count is None:
        lines.append("Open positions: unknown")
    elif positions_count:
        lines.append(f"Open positions: {positions_count}")
        if positions_count > 3:
            lines.append(
                f"⚠️ Open positions {positions_count} past "
                "the max_positions 3 cap — guard state "
                "inconsistent, halt state unproven")
    if balance is not None:
        # Present-but-corrupt balance was silently omitted
        # beside a healthy-looking recap (risk6c); a negative
        # balance is corrupt, not a number (risk8c).
        lines.append(f"Balance: {_fin(balance):,.2f}"
                     if _fin(balance) is not None
                     and _fin(balance) >= 0
                     else "Balance: unknown")
    drawdown = _fin(drawdown_pct)
    if drawdown_pct is not None:
        # Same for drawdown: NaN/negative/>100%/junk omitted
        # the line entirely — unknown, never absent.  Near
        # the 15% limit the display is precise (risk8c:
        # 14.96% rendered "15.0%" beside green).
        if drawdown is not None and (
                0.14 <= drawdown < 0.155
                # Never round across the 14% warning line
                # (tg10c: 13.996% wore "14.0%" beside green
                # with no warning).
                or (0.135 <= drawdown < 0.14
                    and f"{drawdown:.1%}" >= "14.0%")):
            lines.append(
                f"Drawdown today: "
                f"{_pct_text(drawdown, thresholds=(0.10, 0.14, 0.15))}")
        else:
            lines.append(f"Drawdown today: {drawdown:.1%}"
                         if drawdown is not None
                         and 0.0 <= drawdown <= 1.0
                         else "Drawdown today: unknown")
    halt_unknown = halted is not True and halted is not False
    if halted is True:
        # Stored text redacted in every dress (tg10c: a
        # str-subclass halt reason bypassed redaction and
        # rode verbatim through single_line_text).
        _halt_text = exact_str(halt_reason)
        reason = single_line_text(
            _model_redact(_redact_fn(_halt_text))
            if _halt_text is not None else halt_reason,
            "", 200) or "no reason given"
        # Markup is data, never a forged link/verdict.
        reason = (reason.replace("[", "(").replace("]", ")")
                  .replace("<", "‹").replace(">", "›")
                  .replace("`", "'"))
        lines.append("")
        lines.append(f"⛔ RISK HALT ACTIVE — {reason}")
        lines.append("new risk denied until a human resets the halt")
    elif halted is False and (
            (type(halt_reason) is str and halt_reason.strip())
            or (halt_reason is not None
                and type(halt_reason) is not str)):
        # A recorded halt reason beside "not halted" is a
        # contradiction, not a healthy recap (risk6c).
        halt_unknown = True
    if halted is False and drawdown is not None \
            and drawdown >= 0.15:
        # 15% is the sole drawdown halt: at/over it with no
        # halt flagged, the guard state contradicts itself.
        lines.append("⚠️ Drawdown at/over the 15% limit but "
                     "no halt flagged — halt state unproven")
        halt_unknown = True
    elif halted is False and drawdown is not None \
            and drawdown >= 0.14:
        lines.append(
            f"⚠️ Drawdown {_pct_text(drawdown)} within "
            "1 point of "
            "the 15% limit — one adverse move latches "
            "the halt")
    if unresolved and records_known:
        lines.append(
            f"⚠️ Unresolved trade record(s): {unresolved} "
            "undated/respelled, excluded — day is partial")
    if needs_review:
        lines.append(f"⚠️ Needs review: {needs_review} "
                     "record(s) — unresolved divergence, "
                     "halt state unproven")
        halt_unknown = True
    if halt_unknown:
        lines.append("Halt state: unknown")
    if halted is not True and not halt_unknown \
            and not verdict_unknown \
            and known and records_known and not unresolved:
        wr = len(wins) / len(known)
        suffix = " (partial — PnL unknown excluded)" \
            if pnl_unknown else ""
        # Never rounds across 0%/100% (tg8c: 199W/1L wore a
        # "100%" win rate; 1W/199L wore "0%"): precision
        # grows until the printed rate is on the true side.
        wr_txt = f"{wr:.0%}"
        for _places in range(1, 13):
            _parsed = float(wr_txt.rstrip("%")) / 100.0
            if wr in (0.0, 1.0) or not (
                    (wr < 1.0 and _parsed >= 1.0)
                    or (wr > 0.0 and _parsed <= 0.0)):
                break
            wr_txt = f"{wr:.{_places}%}"
        _parsed = float(wr_txt.rstrip("%")) / 100.0
        if wr < 1.0 and _parsed >= 1.0:
            wr_txt = "<100%"
        elif wr > 0.0 and _parsed <= 0.0:
            wr_txt = ">0%"
        lines.append(f"Win rate today: {wr_txt}{suffix}")
    return "\n".join(lines)


# Canonical vocabulary/threshold snapshot (jrnl12b) for
# _restore_canonical: captured once at import.
_CANONICAL_GLOBALS = {
    _name: (dict(_value) if type(_value) is dict else _value)
    for _name, _value in list(globals().items())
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
    and not _name.startswith("__")}
_register14_modules()
