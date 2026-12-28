"""Backtest result export for Telegram.

A backtest result is a file + a concise summary, never a silent
write and never an unbounded text dump.  :func:`summarize` computes
trades / win% / total R / PF / MaxDD / period from a list of trade
rows (each with ``r_net`` and ``pnl``).  :func:`write_report`
writes a markdown report file.  :func:`chunk_text` splits long
summaries into Telegram-sized chunks (4096 chars) so the bot can
send them without truncation — its implementation lives in
:func:`goldenswing.alerts.markup.split_text` (WS1-P7: markup is
the one splitting authority; this module keeps the public name).
The owner drops the exported file back to Muse for review — the
file is the contract, the chat summary is only a pointer.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import os
import re
import stat as _stat
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

TELEGRAM_MESSAGE_LIMIT = 4096
#: Rendered magnitudes past this are corrupt, not measurements
#: (the reporting module's bound): a 1e308 R/PnL formats as a
#: 309-digit lie and poisons every aggregate it touches.
_MAX_ABS = 1e15
_MAX_COUNT = 10 ** 12
#: A rendered report past this is a flood, not an export
#: (data10c): refuse whole, never truncate into a partial
#: record that still claims completeness.
_MAX_REPORT_CHARS = 16_000_000


# Separator/homoglyph respellings are the same secret name:
# api.key / pass_word / t o k e n / Cyrillic-аpi_key must not
# walk past a regex written for api_key (data8c).
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "χ": "x",
    # Small-caps / IPA homoglyphs (journal10c): a small-caps
    # symbol/r_net key is that field wearing a disguise.
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\ua731": "s",
    "\u029f": "l", "\u1d0d": "m", "\u0274": "n",
    "\u1d0f": "o", "\u1d18": "p", "\u0280": "r",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    "\u017f": "s", "\u0131": "i", "\u0251": "a",
})
_SECRET_COMPACT_RE = re.compile(
    r"token|secret|password|passwd|passphrase|apikey|privatekey|"
    r"credential|authorization|bearer|session|cookie|signingkey|"
    r"accesskey|sshkey|masterkey|encryptionkey|seedphrase|"
    r"mnemonic|hmac|passcode|accesscode|backupcode|"
    r"verificationcode|recoveryphrase|walletseed|masterseed|"
    r"keystore")
_SECRET_TEXT_RE = re.compile(
    r"(?i)([\"']?(?:api[._\- ]?key|private[._\- ]?key|"
    r"signing[._\- ]?key|access[._\- ]?key|ssh[._\- ]?key|"
    r"master[._\- ]?key|pass[._\- ]?word|passphrase|"
    r"access[._\- ]?token|auth[._\- ]?token|seed[._\- ]?phrase|"
    r"recovery[._\- ]?phrase|access[._\- ]?code|"
    r"backup[._\- ]?code|verification[._\- ]?code|"
    r"token|secret|password|passwd|pwd|otp|jwt|mnemonic|"
    r"hmac|passcode|private|signature|pin|session(?:[_\- ]?id)?|"
    r"set[_\- ]?cookie|cookie|auth|"
    r"login[._\- ]?code|one[._\- ]?time[._\- ]?code|"
    r"recovery[._\- ]?code|card[._\- ]?number|"
    r"account[._\- ]?number|authvalue|key[._\- ]?value|"
    r"csrf|cvv|iban|ssn|login|"
    r"authorization|bearer|credential)[\"']?"
    r"(?:\s*[:=]\s*|\s+is\s+)|\bbearer\s+)"
    r"\S+")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i"})
_SECRET_WORDS = {"token", "secret", "password", "passwd",
                 "passphrase", "credential", "authorization",
                 "bearer", "key", "pwd", "otp", "jwt", "mnemonic",
                 "hmac", "passcode", "private", "signature",
                 "pin"}
_SECRET_SHAPE_RE = re.compile(
    r"(?i:-----BEGIN [A-Z ]*PRIVATE KEY-----)\s*\S+"
    r"|(?:sk-live-|sk-proj-)[A-Za-z0-9_-]{6,}"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9_-]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?i:\bbasic\s+[A-Za-z0-9+/]{8,}={0,2})"
    r"|\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b")


def _decode_encoded(text: str) -> str:
    """Percent/entity-encoded spellings are the same text:
    %74oken / &#116;oken / token%3D... (data9c)."""
    # Literal escape spellings are the same text (data10c):
    # \u0074oken / \x74oken name the token field.
    text = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF
        else m.group(0), text)
    text = re.sub(r"\\x([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"%([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"&#x([0-9a-fA-F]+);",
                  lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"&#([0-9]+);",
                  lambda m: chr(int(m.group(1))), text)


def _fold_leet_tokens(text: str) -> str:
    """Leet/diacritic secret words fold to their plain name
    (t0ken/p@ssword/tökën); honest numbers/words untouched."""
    def _sub(m):
        token = m.group(0)
        folded = token.translate(_LEET).casefold()
        return folded if folded in _SECRET_WORDS else token
    return re.sub(r"[A-Za-z0-9@$!]+", _sub, text)



def _fold_secret_text(text: str) -> str:
    folded = unicodedata.normalize(
        "NFKD", _decode_encoded(text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Cs")
        and not unicodedata.category(ch).startswith("M"))
    return _fold_leet_tokens(folded.translate(_HOMOGLYPHS))


_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|passphrase|pwd|otp|"
    r"hmac|passcode|private|signature|session|cookie|auth)"
    r"\s+(\S+)")


_SECRET_SPLIT_RE = re.compile(
    r"(?i)\bsk[\s\-_.]*live[\s\-_.]*[A-Za-z0-9_-]{6,}")


def _encoded_secret_token(token: str) -> bool:
    """A base64/hex token decoding to a secret shape is that
    secret (journal9c), never an innocent note."""
    candidates = []
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 24:
        try:
            candidates.append(bytes.fromhex(token))
        except ValueError:
            pass
    padded = token.rstrip("=")
    padded += "=" * (-len(padded) % 4)
    try:
        candidates.append(base64.b64decode(
            padded, altchars=b"-_", validate=False))
    except (binascii.Error, ValueError):
        pass
    for raw in candidates:
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if decoded.isprintable() and (
                _SECRET_SHAPE_RE.search(decoded)
                or re.search(
                    r"(?i)(?:token|secret|password|api[_-]?key)"
                    r"\s*[:=]", decoded)):
            return True
    return False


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
    """Snapshot/restore (jrnl13b): a callback (lying
    trades list) rebinding _redact_secrets to identity
    mid-export leaked the period/rows.  Canonical
    globals captured at import (module foot) are
    restored before grading/rendering resumes."""
    _env14()
    _restore15_ja()
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
        return
    for name, value in canonical.items():
        if globals().get(name) is not value and \
                globals().get(name) != value:
            globals()[name] = dict(value) \
                if type(value) is dict else value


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


def _redact_secrets(text: str) -> str:
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails rode
    # exports verbatim beside the label redactors.
    # Reader14b shapes: bot-token colon value, AWS
    # secret-access-key, PEM header, grouped card,
    # passphrase/mnemonic/wallet-seed tails, login/
    # verification/pin codes, auth-token/x-api-key/
    # private-key/ssh-key values.
    # Journal17 neighbour honesty: honest
    # metric/session compound notes stand;
    # transformed readings of them are not
    # secret/dissent dress.
    if type(text) is str and re.fullmatch(
            r"(?:xn--[a-z0-9-]+|(?:authenticated_)?"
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
            r"(?:xn--[a-z0-9-]+|(?:authenticated_)?"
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
        r"(?i)\biban\b\s*[:=]?\s*[A-Z]{2}\d{2}"
        r"(?:[ ]?\d{4}){2,7}(?:[ ]?\d{1,3})?",
        "iban=<redacted>", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
        r"(?: \d{1,3})?\b", "<redacted>", text)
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
    # Phrase tails (jrnl13b): only the first word after a
    # recovery/seed phrase label was redacted in exports.
    text = re.sub(
        r"(?i)\b(recovery|seed|backup|private)[-_ ]phrase"
        r"\b[^\n]*", r"\1 phrase=<redacted>", text)
    text = _fold_secret_text(text)
    text = re.sub(
        r"[A-Za-z0-9+/=_-]{12,}",
        lambda m: "<redacted>"
        if _encoded_secret_token(m.group(0)) else m.group(0),
        text)
    text = _SECRET_SPLIT_RE.sub("<redacted>", text)
    text = _SECRET_SHAPE_RE.sub("<redacted>", text)
    text = _SECRET_SPACE_RE.sub(
        lambda m: f"{m.group(1)}=<redacted>"
        if len(m.group(2)) >= 8 and (
            any(c.isdigit() for c in m.group(2))
            or (any(c.islower() for c in m.group(2))
                and any(c.isupper() for c in m.group(2))))
        else m.group(0), text)
    return _SECRET_TEXT_RE.sub(
        lambda m: m.group(0).split("=")[0].split(":")[0]
        + "=<redacted>" if "=" in m.group(0) or ":" in m.group(0)
        else "Bearer <redacted>",
        _fold_secret_text(text))


def _decoded_alias(text: str) -> str | None:
    """Whole-key encoded alias (data10c): a base64/hex/
    quoted-printable key decoding to a printable word is that
    word (``dG9rZW4=`` / ``746f6b656e`` / ``=74oken`` = token,
    ``dGltZQ==`` = time), never an innocent extra field.
    Honest keys that merely look encoded decode to
    non-printable bytes and stay themselves."""
    token = text.strip()
    candidates = []
    if "=" in token and re.search(r"=[0-9A-Fa-f]{2}", token):
        try:
            candidates.append(re.sub(
                r"=([0-9A-Fa-f]{2})",
                lambda m: chr(int(m.group(1), 16)), token))
        except ValueError:
            pass
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 4:
        try:
            candidates.append(
                bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", token) \
            and len(token) >= 4:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False,
            ).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            pass
    for decoded in candidates:
        if decoded and decoded != token \
                and decoded.isprintable() \
                and re.fullmatch(
                r"[\w .\-:=,;{}'\"]+", decoded):
            return decoded
    return None


_HONEST_KEYS = {
    "token_count", "fencing_token", "pin_bar", "session_name",
    "session_index", "session_label", "session_date",
    "session_count", "sweep_index", "planned_targets",
}


def _is_secret_key(canon: str) -> bool:
    if canon in _HONEST_KEYS:
        # Honest counters/labels (data13c): a token COUNT or
        # fencing counter is not the token itself.
        return False
    alias = _decoded_alias(canon)
    if alias is not None and _is_secret_key(alias):
        return True
    folded = _fold_secret_text(canon).casefold()
    compact = re.sub(r"[^a-z0-9]", "", folded)
    parts = set(re.split(r"[^a-z0-9]+", folded))
    return bool(_SECRET_COMPACT_RE.search(compact)) \
        or bool(parts & {"pwd", "otp", "totp", "jwt",
                         "auth", "key", "hmac", "passcode",
                         "keystore", "mfa", "2fa"}) \
        or compact in ("auth", "key", "private", "seed",
                       "pin", "signature")
_GOLD_SYMBOLS = {"XAUUSD", "XAUUSDM", "GOLD", "GC=F", "XAU"}
_EPSILON = 1e-12


# Compound/synonym/plural/reversed twins (journal10c):
# r_nets/net_r, pnl_usd/profit, symbols/lobmys, timestamps,
# directions and record_type are second voices of the
# load-bearing fields beside their exact spellings.
_TWIN_CANON = {
    "rnets": "r_net", "netr": "r_net", "netrs": "r_net",
    "pnlusd": "pnl_money", "usdpnl": "pnl_money",
    "profit": "pnl_money", "profits": "pnl_money",
    "realizedpnl": "pnl_money", "netpnl": "pnl_money",
    "pnlnet": "pnl_money", "moneypnl": "pnl_money",
    "symbols": "symbol", "instruments": "instrument",
    "tickers": "ticker", "pairs": "pair", "lobmys": "symbol",
    "timestamps": "timestamp", "datetimes": "datetime",
    "directions": "direction", "noitcerid": "direction",
    "recordtype": "type", "eventtype": "type",
    "types": "type", "kinds": "kind",
    "totalrs": "total_r", "winrate": "win_rate_pct",
    "winratepct": "win_rate_pct", "tradescount": "trades",
    "totalpnls": "total_pnl", "maxdd": "max_drawdown_r",
    "alertids": "alert_id", "tradeids": "trade_id",
}


def _canon_key(key: str) -> str:
    """Canonical key identity (journal9c): encoded/combining/
    separator/leet respellings of a load-bearing field
    (``r%5fnet``, ``r-n3t``, ``closed-ts``, ``sym-bol``) are
    that field, never a second voice beside it.  Leet folds
    vocabulary-only, so honest ids keep their spelling."""
    alias = _decoded_alias(str.__str__(key))
    if alias is not None:
        return _canon_key(alias)
    text = " ".join(
        _fold_secret_text(str.__str__(key)).split()).casefold()
    compact = re.sub(r"[^a-z0-9]", "", text)
    if compact in _TWIN_CANON:
        return _TWIN_CANON[compact]
    leet_compact = re.sub(
        r"[^a-z0-9]", "", text.translate(_LEET))
    for known in _KNOWN_KEYS:
        folded = known.replace("_", "")
        if compact == folded or leet_compact == folded:
            return known
    return text.replace("-", "_").replace(".", "_") \
        .replace(" ", "_")


def _plain_number(v):
    """Stored numeric value of an exact int/float (or subclass):
    a lying subclass's __float__/__int__ never dresses a
    different measurement as the exported one."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float):
        return float.__float__(v)
    if isinstance(v, int):
        try:
            return float(int.__int__(v))
        except OverflowError:
            return None
    return None


def _finite(v, what: str) -> float:
    """Exact finite measurement or ValueError: bool/str/NaN/inf
    and epsilon magnitudes are corrupt, never coerced into a
    valid exported trade (5e-324 R is not a win)."""
    f = _plain_number(v)
    if f is None or not math.isfinite(f) or abs(f) > _MAX_ABS \
            or (f != 0.0 and abs(f) < _EPSILON):
        raise ValueError(f"{what} must be finite and bounded, "
                         f"got {v!r}")
    return f


def _one_line(v) -> str:
    """One printable line, capped and secret-redacted: control/
    escape chars and backticks (code-fence forgery) never ride
    a label into the report, a token-shaped label never leaks,
    and a 100k label never floods it.  Stored text only."""
    raw = str.__str__(v) if isinstance(v, str) else str(v)
    raw = _redact_secrets(raw)
    # Markdown/CSV injection (data8c): link/HTML/table syntax
    # never rides a label into the report, and a formula-shaped
    # label (=,+,-,@ leading) is quoted so a spreadsheet cell
    # can never execute it.
    text = "".join(
        ch if ch.isprintable()
        and ch not in "\u2028\u2029`|<>()[]"
        else " " for ch in raw)
    text = " ".join(text.split())[:200]
    if text[:1] in ("=", "+", "-", "@", "#"):
        text = "'" + text
    return text


def _refuse_symlinked_ancestors(path: Path) -> None:
    """Never write through a symlinked ancestor: the report must
    land where the caller named, not where a planted link points."""
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"report path {path} has symlinked ancestor "
                f"{ancestor}")


def _plain_snapshot(value, depth: int = 0, _seen=None):
    """Deep plain snapshot of a trade row's raw columns.

    Stored entries/values only (lying dict/list/str/number
    subclasses cannot validate one thing and export another),
    secret-named keys and respelled duplicate keys refuse, and
    the snapshot shares no mutable state with the caller, so
    nothing mutates between validation and write."""
    if depth > 8:
        raise ValueError("trade row nested too deep")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = str.__str__(value)
        if len(text) > 10000:
            raise ValueError("trade row string too long")
        return _redact_secrets(text)
    if isinstance(value, (int, float)):
        return _finite(value, "trade row value") \
            if isinstance(value, float) else _plain_int(value)
    if isinstance(value, dict):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("trade row is circular")
        if len(value) > 1024:
            raise ValueError("trade row dict too large")
        seen.add(id(value))
        try:
            out = {}
            canon_seen: set = set()
            # Stored items only: dict.copy rehashes evil keys.
            for k, sub in list(dict.items(value)):
                if not isinstance(k, str):
                    raise ValueError(  # noqa: TRY004
                        f"trade row keys must be str, got {k!r}")
                key = str.__str__(k)
                canon = _canon_key(key)
                if canon in canon_seen:
                    raise ValueError(
                        f"trade row key {key!r} respells another key")
                canon_seen.add(canon)
                if _is_secret_key(canon):
                    raise ValueError(
                        f"trade row carries secret-named key "
                        f"{key!r}; refusing to export it")
                out[key] = _plain_snapshot(sub, depth + 1, seen)
            return out
        finally:
            seen.discard(id(value))
    if isinstance(value, (list, tuple)):
        seen = set() if _seen is None else _seen
        if id(value) in seen:
            raise ValueError("trade row is circular")
        items = list.copy(value) if isinstance(value, list) \
            else tuple.__getitem__(value, slice(None))
        if len(items) > 10000:
            raise ValueError("trade row list too long")
        seen.add(id(value))
        try:
            return [_plain_snapshot(v, depth + 1, seen)
                    for v in items]
        finally:
            seen.discard(id(value))
    raise ValueError(
        f"trade row value is not exportable: {value!r}")


def _plain_int(v) -> int:
    plain = int.__int__(v)
    if abs(plain) > 10 ** 15:
        raise ValueError(f"trade row int out of band: {v!r}")
    return plain


_SYMBOL_KEYS = {"symbol", "instrument", "ticker", "pair",
                "asset", "symbol_name", "underlying",
                "instrument_id", "ticker_symbol", "contract",
                "market_symbol", "sym", "pair_name",
                "symbol_code", "instrument_name",
                "ticker_name", "asset_name", "pair_symbol",
                "base_symbol", "quote_symbol"}
#: Explicit price claims: a foreign-scale price (EURUSD 1.085,
#: BTC 65000) under any *_price key is not gold history
#: (data10c).  Bare entry/exit stay ambiguous (indices).
_PRICE_KEYS = {"price", "entry_ref", "invalidation",
               "fill_price", "avg_price", "mark_price",
               "entry", "exit", "fill", "stop", "px", "spot"}
_GOLD_PRICE_MIN, _GOLD_PRICE_MAX = 10.0, 20000.0
_DATE_KEYS = {"closed_ts", "opened_ts", "ts", "exit_ts",
              "close_time", "exit_time", "entry_time",
              "open_time", "timestamp", "date", "time",
              "closed_at", "opened_at", "entry_ts",
              "close_ts", "open_ts", "exit_date", "entry_date",
              "trade_date", "datetime", "close_dt", "open_dt",
              "bar_time", "candle_time", "epoch", "unix_time",
              "closed", "opened", "closed_on", "opened_on",
              "exit_at", "entry_at", "created_at",
              "updated_at", "trade_time", "close_date",
              "open_date", "timestamp_ms", "ts_ms",
              "epoch_ms", "unix_ts", "mtime", "file_mtime",
              "modified", "exported", "created", "harvested",
              "modified_at", "exported_at"}
_KNOWN_KEYS = _SYMBOL_KEYS | _DATE_KEYS | {
    "r_net", "pnl", "pnl_money", "direction", "playbook",
    "reason", "score", "alert_id", "trade_id", "ticket",
    "order_id", "position_id", "deal_id", "auth", "key",
    "token", "secret", "password", "api_key"}



def _canon14(text):
    return _fold_secret_text(str.__str__(text)).casefold()




def _canon14(text):
    return _fold_secret_text(str.__str__(text)).casefold()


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
            r"[^a-z0-9]", "", _canon14(key))
        canon_val = re.sub(
            r"[^a-z0-9.\-]", "", _canon14(value))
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
    base = _canon14(str.__str__(key))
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
        words = {re.sub(r"[^a-z0-9]", "", _canon14(stored))}
        _alias = _decoded_alias(stored)
        if _alias:
            words.add(re.sub(
                r"[^a-z0-9]", "", _canon14(_alias)))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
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
        words = {re.sub(r"[^a-z0-9]", "", _canon14(text))}
        _alias = _decoded_alias(text.strip())
        if _alias:
            words.add(re.sub(
                r"[^a-z0-9]", "", _canon14(_alias)))
        words.update(
            re.sub(r"[^a-z0-9]", "", _canon14(variant))
            for variant in _encoded14_variants(
                text.strip()))
        return bool(words & _CLAIM_LABEL_VALUES)
    return False

def _secret_only16(text) -> bool:
    """Pure secret dress (journal16b): the snapshot
    redacts it and the export stands; outcome dissent
    in encoded dress is not secret dress and raises."""
    if not isinstance(text, str):
        return False
    if (_jou17_bad(str.__str__(text), prose=True, secret_only=True) or _jou18_bad(str.__str__(text), prose=True, secret_only=True)):
        return True
    # Journal17: an authority-prefixed secret assignment
    # (authenticated_pass=<value>) is pure secret dress:
    # the export redacts it, it is not outcome dissent.
    if _redact_secrets(str.__str__(text)) != text \
            and re.search(
                r"(?i)(?:pass|pwd|token|secret|password|"
                r"credential)\s*[:=]", str.__str__(text)) \
            and not re.search(
                r"(?i)lost|refused|not[ _]filled",
                str.__str__(text)):
        return True
    # Transformed secret assignment readings (caesar/
    # reversed authenticated_pass=<value>) are the same
    # pure secret dress in every alphabet.
    if "=" in str.__str__(text) and (
            _jou17_bad(str.__str__(text), prose=True)
            or _jou18_bad(str.__str__(text),
                          prose=True)):
        _readings17 = set()
        for _tok17 in re.findall(
                r"[^\s_=]+", str.__str__(text)):
            _readings17 |= _jou17_token_readings(_tok17)
            _readings17 |= _jou18_token_readings(_tok17)
        if _readings17 & (_JOU17_SECRET | _JOU18_SECRET) \
                and not (
                _readings17 & {"lost", "refused",
                               "notfilled", "loss"}):
            return True
    redacted = _redact14_encoded(str.__str__(text))
    return redacted != text \
        and not _joined15_dissent(redacted)


def _check_row_truth(row: dict) -> None:
    """A future-dated or foreign-symbol row is not gold
    history — under any key spelling, nested included
    (data8c: close_time/pair/meta.symbol walked past the
    top-level closed_ts/symbol check, an unparseable
    2099-13-45 stamp and an epoch int were ignored)."""
    horizon = datetime.now(timezone.utc) + timedelta(days=1)
    # Dressed/encoded dissent (jrnl13b): win/is_win/
    # profitable/green/healthy/passed/success/counted=
    # False, verdict="L"/emoji/base64-loss, outcome=-1,
    # and an encoded/camel/leet/underscored phrase beside
    # a winning row exported as a clean win.  Agreeing
    # mirrors stand.
    _sign13 = None
    for _k13 in ("r_net", "pnl", "pnl_money"):
        _v13 = row.get(_k13)
        if type(_v13) in (int, float) and abs(_v13) >= 0.005:
            _sign13 = _v13
            break
    _phrase13 = re.compile(
        r"\b(?:not|never)\s+(?:filled|placed|taken|"
        r"executed|submitted|counted|valid)\b"
        r"|\b(?:did\s+not|do\s+not|dont|never)\s+"
        r"(?:take|place|fill|execute|count|trade|include)\b"
        r"|\b(?:broker|order)\s+rejected\b"
        r"|\b(?:setup|trade|order)\s+(?:is\s+)?(?:dead|invalid)\b"
        r"|\binvalid\s+(?:setup|trade|order)\b"
        r"|\b(?:execution|fill|order)\s+failed\b"
        r"|\bno\s+fill\b|\bunfilled\b"
        r"|\b(?:is\s+)?(?:filled|executed|valid|accepted|"
        r"placed|submitted|taken|ordered|eligible|qualified|"
        r"approved|win|counted)[\"']?\s*(?:[:=]\s*[\"']?|\s+)"
        r"(?:false|no|none|0)\b"
        r"|\blost\s+money\b|\bwe\s+lost\b"
        r"|\bexclude\s+this\b|\bnever\s+happened\b")
    _stack13 = [row]
    _seen13 = 0
    while _stack13:
        _seen13 += 1
        if _seen13 > 10000:
            raise ValueError("trade row dissent flood")
        _node13 = _stack13.pop()
        if isinstance(_node13, (list, tuple)) \
                and len(_node13) == 2 \
                and isinstance(_node13[0], str) \
                and _claim_dissent(_node13[0], _node13[1]):
            raise ValueError(
                "trade row pair dissent contradicts "
                "the exported win")
        if isinstance(_node13, list):
            _stack13.extend(list.__getitem__(
                _node13, slice(None)))
            continue
        if isinstance(_node13, tuple):
            _stack13.extend(tuple.__getitem__(
                _node13, slice(None)))
            continue
        if isinstance(_node13, str):
            # Bare-string container dissent (jrnl13b):
            # detail=["loss"] (lying-list stored items)
            # beside a winning row exported clean.
            _bare13 = re.sub(
                r"[^a-z0-9]", "",
                _canon_key(str.__str__(_node13)))
            _bare_words13 = {_bare13} | {
                re.sub(r"[^a-z0-9]", "", _v14.casefold())
                for _v14 in _encoded14_variants(
                    str.__str__(_node13))}
            if _sign13 is not None and (
                    _bare_words13 & {"loss", "lost",
                                     "lose", "red",
                                     "failed"}
                    and _sign13 > 0 or _bare_words13 & {
                        "win", "won", "green", "passed"}
                    and _sign13 < 0):
                raise ValueError(
                    "trade row container dissent "
                    "contradicts the exported result")
            if _sign13 is not None and (
                    _bare13 in ("loss", "lost", "lose",
                                "red", "failed")
                    and _sign13 > 0 or _bare13 in (
                        "win", "won", "green", "passed")
                    and _sign13 < 0):
                raise ValueError(
                    "trade row container dissent "
                    "contradicts the exported result")
            # Bare container phrase (journal14b):
            # detail=[<encoded "order was not filled">]
            # exported clean; only dict values were
            # phrase-scanned.
            _bare_text13 = str.__str__(_node13)
            for _reading13 in [_bare_text13] + list(
                    _encoded14_variants(
                        _bare_text13.strip())):
                if (_joined15_dissent(_reading13)
                        and not _secret_only16(
                            _reading13)) or \
                        _dup_key_dissent(_reading13) or \
                        _phrase13.search(
                            _fold_secret_text(
                                _reading13.replace(
                                    "_", " ").replace(
                                    "-", " ")).casefold()):
                    raise ValueError(
                        "trade row container phrase "
                        "dissent contradicts the "
                        "exported win")
            continue
        if not isinstance(_node13, dict):
            continue
        for _k13, _v13 in dict.items(_node13):
            if isinstance(_v13, (dict, list, tuple, set,
                                 frozenset)):
                _stack13.append(_v13)
            if not isinstance(_k13, str):
                continue
            _sq13 = re.sub(r"[^a-z0-9]", "",
                           _canon_key(_k13))
            # Reader14b: filled/executed/valid=False.
            if _claim_dissent(_k13, _v13):
                raise ValueError(
                    "trade row dressed-loss synonym "
                    "contradicts the exported win")
            if _sq13 in ("verdict", "outcome", "result",
                         "status", "grade", "call") \
                    and _sign13 is not None:
                if type(_v13) in (int, float) \
                        and _v13 != 0 and (
                        _v13 < 0) != (_sign13 < 0):
                    raise ValueError(
                        "trade row verdict sign contradicts "
                        "the exported result")
                if isinstance(_v13, str):
                    _vt13 = str.__str__(_v13).strip()
                    _alias13 = _decoded_alias(_vt13)
                    _words13 = {_vt13.casefold()}
                    if _alias13:
                        _words13.add(_alias13.casefold())
                    _words13.update(
                        _v14.casefold() for _v14 in
                        _encoded14_variants(_vt13))
                    if (_words13 & {"l", "loss", "lost",
                                    "lose", "red",
                                    "failed"}
                            and _sign13 > 0) or (
                            _words13 & {"w", "win", "won",
                                        "green", "passed"}
                            and _sign13 < 0) or (
                            _vt13 in ("\U0001f4c9",
                                      "\U0001f534")
                            and _sign13 > 0) or (
                            _vt13 in ("\U0001f4c8",
                                      "\U0001f7e2")
                            and _sign13 < 0):
                        raise ValueError(
                            "trade row verdict contradicts "
                            "the exported result")
            if isinstance(_v13, str) and _k13 not in (
                    "playbook", "symbol", "instrument"):
                _stored13 = str.__str__(_v13)
                _readings13 = [_stored13, re.sub(
                    r"(?<=[a-z0-9])(?=[A-Z])", " ",
                    _stored13)]
                _alias13 = _decoded_alias(
                    _stored13.strip())
                if _alias13:
                    _readings13.append(_alias13)
                _readings13.extend(
                    _encoded14_variants(_stored13.strip()))
                for _tok13 in _stored13.split():
                    _a13 = _decoded_alias(_tok13)
                    if _a13:
                        _readings13.append(_a13)
                _readings13.extend(re.sub(
                    r"(?<=[a-z0-9])(?=[A-Z])", " ", _r13)
                    for _r13 in list(_readings13))
                for _reading13 in _readings13:
                    if _joined15_dissent(_reading13) \
                            and not _secret_only16(
                                _reading13):
                        raise ValueError(
                            "trade row joined dissent "
                            "contradicts the exported win")
                    if _dup_key_dissent(_reading13):
                        raise ValueError(
                            "trade row duplicate-key dissent "
                            "contradicts the exported win")
                    _text13 = _fold_secret_text(
                        _reading13.replace("_", " ")
                        .replace("-", " ")).casefold()
                    _leet13 = _text13.translate(
                        str.maketrans({
                            "0": "o", "1": "i", "3": "e",
                            "4": "a", "5": "s", "7": "t"}))
                    if _phrase13.search(_text13) or \
                            _phrase13.search(_leet13):
                        raise ValueError(
                            "trade row phrase dissent "
                            "contradicts the exported win")
    stack = [row]
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        for key, raw in node.items():
            canon = _canon_key(key).replace(" ", "_")
            if isinstance(raw, (dict, list)):
                stack.append(raw)
            # Generalised claim shapes (data10c): pair_name /
            # *_symbol, closed_on / *_at / *_date / *_time,
            # and *_price are the same claims respelled.
            if canon in ("currency", "currencies") \
                    and raw is not None and (
                        not isinstance(raw, str)
                        or _canon_key(raw).upper() != "USD"):
                # PnL is dollars; a foreign-currency row
                # exported into the USD total is foreign
                # history relabelled (journal10c).
                raise ValueError(
                    f"trade row {key} is not USD; refusing "
                    "to export it as gold history")
            # Partial booked complete (data13c): a row (or
            # nested meta) declaring itself partial /
            # incomplete / truncated refuses the whole
            # export, never rides a complete-looking report.
            if canon in ("partial", "is_partial", "truncated",
                         "is_truncated") and raw is True:
                raise ValueError(
                    "trade row declares a partial export; "
                    "refusing to book it complete")
            if canon in ("complete", "is_complete",
                         "export_complete", "is_truncated") \
                    and raw is False and canon != "is_truncated":
                raise ValueError(
                    "trade row declares an incomplete export; "
                    "refusing to book it complete")
            if canon in ("completeness", "status",
                         "export_status", "state") \
                    and isinstance(raw, str) \
                    and _canon_key(raw) in (
                        "partial", "incomplete", "truncated"):
                raise ValueError(
                    "trade row declares a partial export; "
                    "refusing to book it complete")
            is_symbol = canon in _SYMBOL_KEYS or canon.endswith(
                ("_symbol", "_pair")) or canon.startswith(
                ("symbol_", "pair_", "instrument_", "ticker_",
                 "asset_"))
            if is_symbol and raw is not None and (
                    not isinstance(raw, str)
                    or _canon_key(raw).upper().replace(" ", "")
                    not in _GOLD_SYMBOLS):
                raise ValueError(
                    f"trade row {key} "
                    f"{_redact_secrets(str(raw))!r} is not gold; "
                    "refusing to export it as gold history")
            if canon == "type" and raw is not None and (
                    not isinstance(raw, str)
                    or _canon_key(raw) not in (
                        "close", "trade", "backtest", "result")):
                raise ValueError(
                    f"trade row {key} is not a trade record; "
                    "refusing to export it as one")
            if (canon in _PRICE_KEYS
                    or canon.endswith("_price")) \
                    and raw is not None:
                price = None
                if isinstance(raw, (int, float)) \
                        and not isinstance(raw, bool):
                    price = float(raw)
                elif isinstance(raw, str):
                    try:
                        price = float(raw.strip())
                    except ValueError:
                        price = None
                if price is not None and price == 0.0 and canon \
                        in ("entry", "exit", "stop", "fill"):
                    price = _GOLD_PRICE_MIN  # absent, not foreign
                if price is None or not math.isfinite(price) \
                        or not _GOLD_PRICE_MIN <= price \
                        <= _GOLD_PRICE_MAX:
                    raise ValueError(
                        f"trade row {key} "
                        f"{_redact_secrets(str(raw))!r} is not a "
                        "gold-scale price; refusing to export it")
            is_date = canon in _DATE_KEYS or canon.endswith(
                ("_at", "_on", "_date", "_time", "_ts",
                 "_timestamp", "_mtime", "_modified"))
            if not is_date or raw is None:
                continue
            ts = None
            if isinstance(raw, str) and raw.strip():
                text = raw.strip()
                if re.fullmatch(r"[0-9]{9,19}", text):
                    # Epoch s/ms/us/ns as a string is still an
                    # instant claim (data9c/data10c): scale by
                    # magnitude, never ignore the long forms.
                    epoch = float(text)
                    if epoch > 1e17:
                        epoch /= 1e9
                    elif epoch > 1e14:
                        epoch /= 1e6
                    elif epoch > 1e11:
                        epoch /= 1000.0
                    ts = datetime.fromtimestamp(
                        epoch, tz=timezone.utc)
                else:
                    try:
                        ts = datetime.fromisoformat(
                            text.replace("Z", "+00:00"))
                    except ValueError:
                        years = [int(y) for y in re.findall(
                            r"(?<![0-9])(?:19|20)[0-9]{2}"
                            r"(?![0-9])", text)]
                        if years and (max(years) > horizon.year
                                      or min(years) < 1980):
                            raise ValueError(
                                f"trade row {key} "
                                f"{_redact_secrets(str(raw))!r} "
                                "is not history") from None
                        if re.match(r"^[0-9]{4}[-/]", text):
                            raise ValueError(
                                f"trade row {key} "
                                f"{_redact_secrets(str(raw))!r} "
                                "is not a real instant") from None
                        continue
            elif isinstance(raw, (int, float)) \
                    and not isinstance(raw, bool):
                epoch = float(raw)
                if epoch > 1e17:  # nanoseconds
                    epoch /= 1e9
                elif epoch > 1e14:  # microseconds
                    epoch /= 1e6
                elif epoch > 1e11:  # milliseconds
                    epoch /= 1000.0
                try:
                    ts = datetime.fromtimestamp(
                        epoch, tz=timezone.utc)
                except (OverflowError, OSError, ValueError):
                    raise ValueError(
                        f"trade row {key} "
                        f"{_redact_secrets(str(raw))!r} is not "
                        "history") from None
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts > horizon or ts.year < 1980:
                raise ValueError(
                    f"trade row {key} "
                    f"{_redact_secrets(str(raw))!r} is not "
                    "history")


def _rows(trades) -> list[dict]:
    if not isinstance(trades, (list, tuple)):
        raise ValueError("trades must be a list of trade rows")  # noqa: TRY004
    items = list.copy(trades) if isinstance(trades, list) \
        else tuple.__getitem__(trades, slice(None))
    if len(items) > 100_000:
        raise ValueError("too many trade rows to export")
    rows = []
    seen_ids: set = set()
    seen_objects: set = set()
    id_kinds = {"alert_id", "trade_id", "ticket", "order_id",
                "position_id", "deal_id"}
    for t in items:
        if not isinstance(t, dict):
            raise ValueError(f"trade row must be a dict, got {t!r}")  # noqa: TRY004
        if id(t) in seen_objects:
            # One aliased row object counted twice is one
            # trade forged into two (data9c).
            raise ValueError("duplicate trade row object in export")
        seen_objects.add(id(t))
        # Raw dress first (journal16b): the snapshot's
        # percent/entity folding corrupts a base85 token
        # carrying %XX data into a different string, and
        # the folded row then exported the dissent clean.
        _check_row_truth(t)
        row = _plain_snapshot(t)
        _check_row_truth(row)
        # A secret split across fields ("sk-live-" beside the
        # bare tail) is still the secret (journal9c): the
        # joined string values must not form a secret shape.
        _strings = []
        _stack = [row]
        while _stack:
            _node = _stack.pop()
            if isinstance(_node, str):
                _strings.append(_node)
            elif isinstance(_node, dict):
                _stack.extend(_node.values())
            elif isinstance(_node, list):
                _stack.extend(_node)
        for _sep in ("", " ", "-"):
            _joined = _sep.join(_strings)
            if _SECRET_SHAPE_RE.search(_joined) \
                    or _SECRET_SPLIT_RE.search(_joined):
                raise ValueError(
                    "trade row carries a split secret shape; "
                    "refusing to export it")
        # Halves split around a filler field (data10c): the
        # ordered pair concatenation is the secret even when
        # the whole-row join dresses it with other text.
        if len(_strings) <= 64:
            for _i, _a in enumerate(_strings):
                for _j, _b in enumerate(_strings):
                    if _i == _j:
                        continue
                    _pair = _a + _b
                    if _SECRET_SHAPE_RE.search(_pair) \
                            or _SECRET_SPLIT_RE.search(_pair):
                        raise ValueError(
                            "trade row carries a split secret "
                            "shape; refusing to export it")
        direction = next(
            (v for k, v in row.items()
             if _canon_key(k) == "direction"), None)
        if direction is not None and not (
                (isinstance(direction, int)
                 and not isinstance(direction, bool)
                 and direction in (1, -1))
                or (isinstance(direction, str)
                    and _canon_key(direction) in (
                        "long", "short", "buy", "sell"))):
            raise ValueError(
                f"trade direction {direction!r} is not a side")
        for raw_key, aid in row.items():
            kind = _canon_key(raw_key).replace(" ", "_") \
                .replace("-", "_")
            if kind not in id_kinds or aid is None:
                continue
            if isinstance(aid, bool) \
                    or not isinstance(aid, (str, int, float)):
                raise ValueError(  # noqa: TRY004
                    f"trade {kind} {aid!r} is not a scalar id")
            key = _canon_key(str(aid))
            try:
                # Hex/octal respellings are the same id
                # (data10c): 0x7 beside 7 is one trade twice.
                key = str(int(key, 0)) if re.fullmatch(
                    r"[+-]?0[xXoObB][0-9a-fA-F_]+", key) else key
                num = float(key)
                if num.is_integer() and abs(num) <= 10 ** 15:
                    key = str(int(num))
            except ValueError:
                pass
            # Encoded id dress (journal14b): base85("a1")
            # beside a1 is one trade twice, never two.
            _id_keys = {key} | {
                _canon_key(v) for v in
                _encoded14_variants(str(aid), _gate=False)
                if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v)}
            if any((kind, k) in seen_ids
                   for k in _id_keys):
                raise ValueError(
                    f"duplicate trade {kind} {aid!r} in export")
            for _k in _id_keys:
                seen_ids.add((kind, _k))
        rows.append(row)
    return rows


def summarize(trades: list[dict], *, period: str = "",
              d1_bars: int | None = None,
              d1_stale: bool = False) -> dict:
    """Summarise trade rows.  Honest about D1 coverage: if D1 bars
    are insufficient/stale, ``d1_coverage_ok`` is False and the
    summary says so — never claim a clean backtest on stale data.
    Corrupt rows (missing/bool/string/NaN/inf r_net or pnl) raise:
    an export must never present them as valid trades, and a
    missing r_net is never fabricated as 0R."""
    _restore_canonical()
    rows = _rows(trades)
    _restore_canonical()
    # Count claims (data13c): a row/manifest claiming a
    # different trade/file/member count than the export
    # actually carries is a lying manifest field.
    for _row in rows:
        _stack = [_row]
        while _stack:
            _node = _stack.pop()
            if isinstance(_node, list):
                _stack.extend(_node)
                continue
            if not isinstance(_node, dict):
                continue
            for _k, _v in _node.items():
                if isinstance(_v, (dict, list)):
                    _stack.append(_v)
                _canon = re.sub(r"[^a-z0-9]", "",
                                str.__str__(_k).casefold())
                if (_canon in ("tradescount", "tradecount",
                               "filecount", "membercount",
                               "filescount", "memberscount")
                        or (_canon == "count"
                            and _node is not _row)) and (
                        isinstance(_v, bool)
                        or not isinstance(_v, int)
                        or int.__int__(_v) != len(rows)):
                    raise ValueError(
                        "export count claim contradicts "
                        "the rows actually exported")
    if not isinstance(period, str):
        raise ValueError("period must be a string")  # noqa: TRY004 - domain validation
    period = str.__str__(period)
    if len(period) > 1000:
        raise ValueError("period too long")
    # The summary (and the report's raw JSON) carries the
    # period verbatim: a token-shaped period leaked there
    # while the rendered line was redacted (data8c).
    period = _redact_secrets(period)
    if d1_bars is not None:
        if isinstance(d1_bars, bool) \
                or not isinstance(d1_bars, int):
            raise ValueError(f"d1_bars must be a count or None, "
                             f"got {d1_bars!r}")
        d1_bars = int.__int__(d1_bars)
        if not 0 <= d1_bars <= _MAX_COUNT:
            raise ValueError(f"d1_bars must be a count or None, "
                             f"got {d1_bars!r}")
    if type(d1_stale) is not bool:
        raise ValueError("d1_stale must be a bool")
    rs = [_finite(t.get("r_net"), "r_net") for t in rows]
    pnls = []
    for t in rows:
        # pnl_money is the journal's spelling of pnl
        # (journal9c): ignoring it counted a contradictory
        # loss as PnL-unknown beside a winning R.
        pnl = None if t.get("pnl") is None \
            else _finite(t["pnl"], "pnl")
        # Every pnl_money-canon voice (pnl_usd/profit twins,
        # journal10c) must agree with pnl and each other.
        alias = None
        for _k, _v in t.items():
            if _canon_key(_k) != "pnl_money" or _v is None:
                continue
            _voice = _finite(_v, "pnl_money")
            if alias is not None and _voice != alias:
                raise ValueError(
                    "trade pnl voices contradict")
            alias = _voice
        if pnl is not None and alias is not None \
                and pnl != alias:
            raise ValueError(
                "trade pnl and pnl_money contradict")
        pnls.append(pnl if pnl is not None else alias)
    for r, pnl in zip(rs, pnls):
        if pnl is not None and r * pnl < 0:
            raise ValueError(
                "trade r_net and pnl signs contradict")
        # Zero geometry (data10c): a win/loss in R with $0
        # PnL, or breakeven R with money made, is a forged
        # row — PnL is R times a positive risk amount.
        if pnl is not None and (r == 0.0) != (pnl == 0.0):
            raise ValueError(
                "trade r_net and pnl zero geometry contradicts")
    wins = [r for r in rs if r > 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(r for r in rs if r <= 0))
    # MaxDD in R: worst peak-to-trough of the cumulative R curve.
    peak = 0.0
    maxdd = 0.0
    running = 0.0
    for r in rs:
        running += r
        peak = max(peak, running)
        maxdd = max(maxdd, peak - running)
    out = {
        "trades": len(rs),
        "win_rate_pct": (100.0 * len(wins) / len(rs)) if rs else 0.0,
        "total_r": sum(rs),
        "avg_r": (sum(rs) / len(rs)) if rs else 0.0,
        "profit_factor": (gross_win / gross_loss) if gross_loss > 0
        else (float("inf") if gross_win > 0 else 0.0),
        "max_drawdown_r": maxdd,
        "total_pnl": sum(p for p in pnls if p is not None),
        "pnl_unknown": sum(1 for p in pnls if p is None),
        "period": period,
        "d1_bars": d1_bars,
        "d1_stale": d1_stale,
        "d1_coverage_ok": (not d1_stale)
        and (d1_bars is None or d1_bars >= 2),
    }
    # Finite inputs can still overflow in aggregate (1e308 + 1e308):
    # an inf total is corrupt, not a result.  PF inf alone is the
    # documented no-losses convention.
    for k, v in out.items():
        if k != "profit_factor" and isinstance(v, float) \
                and not math.isfinite(v):
            raise ValueError(f"summary {k} overflowed: {v!r}")
    if out["profit_factor"] != float("inf") \
            and not math.isfinite(out["profit_factor"]):
        raise ValueError("summary profit_factor is not finite")
    # PF inf is ONLY the no-losses convention: a division that
    # overflowed (huge win / microscopic loss) or a finite PF
    # past the render bound is corrupt, not a result.
    if gross_loss > 0 and (out["profit_factor"] == float("inf")
                           or out["profit_factor"] > _MAX_ABS):
        raise ValueError("summary profit_factor overflowed")
    _restore_canonical()
    return out


def format_summary(summary: dict) -> str:
    """Render a summary, refusing an inconsistent one: a forged or
    corrupt dict (win% 999, avg R that is not total/trades, PF on
    the wrong side of 1 for the total, negative drawdown, counts
    that are not counts) is corrupt, never rendered as fact."""
    if not isinstance(summary, dict):
        raise ValueError("summary must be a dict")  # noqa: TRY004 - domain validation
    _items = list(dict.items(summary))
    if any(not isinstance(k, str) for k, _v in _items):
        raise ValueError("summary keys must be str")
    summary = {str.__str__(k): v for k, v in _items}
    # A respelled duplicate key is a second voice beside the
    # rendered one (data10c), never silently dropped.
    _canon = [_canon_key(k) for k in summary]
    if len(_canon) != len(set(_canon)):
        raise ValueError("summary carries a respelled duplicate "
                         "key")
    _known_summary = {
        "trades", "win_rate_pct", "total_r", "avg_r",
        "profit_factor", "max_drawdown_r", "total_pnl",
        "pnl_unknown", "period", "d1_bars", "d1_stale",
        "d1_coverage_ok"}
    if set(_canon) - _known_summary:
        # Restore shape (journal10c): summarize() cannot
        # produce extra voices beside the rendered numbers.
        raise ValueError("summary carries unknown keys")
    values = {k: _finite(summary.get(k), k) for k in
              ("win_rate_pct", "total_r", "avg_r",
               "max_drawdown_r", "total_pnl")}
    pf = _plain_number(summary.get("profit_factor"))
    if pf != float("inf"):
        pf = _finite(pf, "profit_factor")
    if pf != float("inf") and pf > _MAX_ABS:
        raise ValueError("summary profit_factor out of band")
    trades = summary.get("trades")
    if isinstance(trades, bool) or not isinstance(trades, int):
        raise ValueError(  # noqa: TRY004 - domain validation
            "summary trades must be a count")
    trades = int.__int__(trades)
    if not 0 <= trades <= _MAX_COUNT:
        raise ValueError("summary trades must be a count")
    pnl_unknown = summary.get("pnl_unknown", 0)
    if isinstance(pnl_unknown, bool) \
            or not isinstance(pnl_unknown, int):
        raise ValueError(  # noqa: TRY004 - domain validation
            "summary pnl_unknown must be a count "
            "no larger than trades")
    pnl_unknown = int.__int__(pnl_unknown)
    if not 0 <= pnl_unknown <= trades:
        raise ValueError("summary pnl_unknown must be a count "
                         "no larger than trades")
    period = summary.get("period") or ""
    if isinstance(period, str):
        period = str.__str__(period)
        if len(period) > 1000:
            raise ValueError("period too long")
        period = _redact_secrets(period)
    if not isinstance(period, str):
        raise ValueError("summary period must be a string")  # noqa: TRY004 - domain validation
    d1_bars = summary.get("d1_bars")
    if d1_bars is not None:
        if isinstance(d1_bars, bool) \
                or not isinstance(d1_bars, int):
            raise ValueError("summary d1_bars must be a count or None")
        d1_bars = int.__int__(d1_bars)
        if not 0 <= d1_bars <= _MAX_COUNT:
            raise ValueError("summary d1_bars must be a count or None")
    for flag in ("d1_stale", "d1_coverage_ok"):
        if flag in summary and type(summary[flag]) is not bool:
            raise ValueError(f"summary {flag} must be a bool")
    win_pct, total_r = values["win_rate_pct"], values["total_r"]
    tol = 1e-6 * max(1.0, abs(total_r))
    if not 0.0 <= win_pct <= 100.0:
        raise ValueError("summary win_rate_pct out of range")
    if values["max_drawdown_r"] < 0:
        raise ValueError("summary max_drawdown_r must be >= 0")
    if pf < 0:
        raise ValueError("summary profit_factor must be >= 0")
    if trades == 0:
        if any(values[k] != 0 for k in values) or pf != 0:
            raise ValueError("zero-trade summary must be all zero")
    else:
        if abs(values["avg_r"] - total_r / trades) > tol:
            raise ValueError("summary avg_r is not total_r/trades")
        wins = win_pct * trades / 100.0
        if abs(wins - round(wins)) > 1e-6 * max(1, trades):
            raise ValueError("summary win_rate_pct names no "
                             "whole number of wins")
        # PF vs total sign: PF<1 <=> gross loss > gross win
        # <=> total R negative (and the mirror images).
        if (pf < 1 and total_r > tol) or (pf > 1 and total_r < -tol) \
                or (pf == 1 and abs(total_r) > tol) \
                or (pf == 0 and total_r > tol):
            raise ValueError("summary profit_factor contradicts "
                             "total_r")
        if values["max_drawdown_r"] + tol < max(0.0, -total_r):
            raise ValueError("summary max_drawdown_r is smaller "
                             "than the loss it must contain")
        # Wins/total/PF must be jointly possible: all-win is
        # total>0 with PF inf and zero drawdown; no-win is
        # total<=0 with PF 0; PF inf means no losing trade, so
        # the equity curve never fell.
        n_wins = round(wins)
        if n_wins == trades and (total_r <= tol
                                 or pf != float("inf")
                                 or values["max_drawdown_r"] > tol):
            raise ValueError("all-win summary must have total R "
                             "> 0, PF inf, zero drawdown")
        if n_wins == 0 and (total_r > tol or pf != 0):
            raise ValueError("no-win summary must have total R "
                             "<= 0 and PF 0")
        if pf == float("inf") and (
                total_r <= tol or n_wins == 0
                or values["max_drawdown_r"] > tol):
            raise ValueError("PF inf summary must have wins, "
                             "total R > 0, zero drawdown")
        if pf == 0 and n_wins != 0:
            raise ValueError("PF 0 summary cannot have wins")
        if pf != float("inf") and values["max_drawdown_r"] == 0 \
                and not (pf == 0 and total_r == 0):
            # A finite PF means a losing trade existed; the
            # equity curve necessarily drew down from its peak.
            # PF 0 / total 0 / drawdown 0 is honest breakeven.
            raise ValueError(
                "finite-PF summary cannot have zero drawdown")
        if pnl_unknown == trades and values["total_pnl"] != 0:
            raise ValueError(
                "summary total_pnl claimed with every PnL unknown")
        if pnl_unknown == 0 and total_r * values["total_pnl"] < 0:
            raise ValueError(
                "summary total_pnl sign contradicts total_r")
        if pnl_unknown == 0 and values["total_pnl"] == 0 \
                and (n_wins == trades or n_wins == 0) \
                and total_r != 0:
            raise ValueError(
                "summary total_pnl zero beside a one-sided "
                "total_r")
        # Drawdown cannot exceed gross loss, which PF + total
        # determine: GL = total/(PF-1) for PF != 1.
        if pf != float("inf") and pf != 1:
            gross_loss = total_r / (pf - 1) if pf > 1 \
                else -total_r / (1 - pf)
            if gross_loss >= 0 and values["max_drawdown_r"] \
                    > gross_loss + tol:
                raise ValueError(
                    "summary max_drawdown_r exceeds gross loss")
    _restore_canonical()

    def _hair(v, signed=True):
        # R hair (jrnl13b): 1.4999999R rendered +1.50R and
        # -1e-07R rendered -0.00R — rounding across a
        # half/whole/zero threshold dresses the result.
        # Precision grows until the printed value is on
        # the true side; exact values render exact.
        text = f"{v:+.2f}" if signed else f"{v:.2f}"
        parsed = float(text)
        if parsed != v and (
                parsed == 0.0
                or abs(parsed * 2 - round(parsed * 2)) < 1e-9
                and abs(v * 2 - round(v * 2)) > 1e-9):
            return format(v, "+.10g" if signed else ".10g")
        return text

    lines = [
        "GoldenSwing backtest",
        f"period: {_one_line(period) or '(unspecified)'}",
        f"trades: {trades}",
        f"win%: {_hair(win_pct, signed=False)}%",
        f"total R: {_hair(total_r)}R",
        f"avg R: {_hair(values['avg_r'])}R",
        f"profit factor: {_hair(pf, signed=False)}"
        if pf != float("inf") else "profit factor: inf",
        f"max drawdown: {_hair(values['max_drawdown_r'], signed=False)}R",
        f"total PnL: {_hair(values['total_pnl'])}"
        + (f" (+{pnl_unknown} PnL unknown, excluded)"
           if pnl_unknown else ""),
    ]
    if d1_bars is not None:
        lines.append(f"D1 bars: {d1_bars}")
    coverage_ok = summary.get("d1_coverage_ok", True) \
        and not summary.get("d1_stale", False) \
        and (d1_bars is None or d1_bars >= 2)
    if not coverage_ok:
        lines.append("WARNING: D1 coverage insufficient/stale — "
                     "backtest is NOT clean, do not promote on it.")
    return "\n".join(lines)


def _hair15(v, signed=True):
    """Exact hair (journal15b): 1.4999R never displays
    1.50R on a trade line; precision grows until the
    printed value is on the true side, exact stays."""
    text = f"{v:+.2f}" if signed else f"{v:.2f}"
    parsed = float(text)
    if parsed != v and (
            parsed == 0.0
            or abs(parsed * 2 - round(parsed * 2)) < 1e-9
            and abs(v * 2 - round(v * 2)) > 1e-9):
        return format(v, "+.10g" if signed else ".10g")
    return text


def write_report(trades: list[dict], path: str | Path, *,
                 period: str = "", d1_bars: int | None = None,
                 d1_stale: bool = False) -> tuple[Path, dict]:
    """Write a markdown backtest report.  Returns (path, summary).

    Empty export raises (never a success file with zero trades), a
    symlink target is refused (never write through it), and the
    write is atomic (temp + replace): a partial write never
    replaces a complete report or claims completeness."""
    _restore_canonical()
    rows = _rows(trades)
    _restore_canonical()
    if not rows:
        raise ValueError("no trades to export — empty report refused")
    if type(path) not in (str, Path, type(Path())) \
            or (isinstance(path, str) and not path.strip()):
        raise ValueError(f"report path must be a path, got {path!r}")
    path = Path(str.__str__(path)) if isinstance(path, str) \
        else Path(path)
    # Every component, not just the leaf (data10c): a
    # token-<secret> parent directory is part of the export
    # path the owner is handed back.
    for _component in path.parts:
        if _redact_secrets(_component) != _component or (
                _is_secret_key(_component) and (
                "=" in _component or ":" in _component
                or re.search(
                    r"(?i)(token|secret|password|session|"
                    r"cookie|auth|api[._-]?key|"
                    r"hmac|passcode|private|signature)"
                    r"[-_.][A-Za-z0-9]{8,}",
                    _fold_secret_text(_component)))):
            raise ValueError("report filename carries a secret")
    # Filename secret/archive dress (data13c): a markdown
    # report named .env/x.pem/token.txt/report.zip is a
    # secret-store or archive claim in every listing.
    _leaf = path.name.casefold()
    if _leaf.startswith(".") or _leaf in (
            "id_rsa", "id_ed25519", "credentials.json",
            "known_hosts", "authorized_keys") or _leaf.endswith(
            (".env", ".pem", ".key", ".p12", ".pfx", ".zip",
             ".tar", ".gz", ".7z", ".rar", ".exe", ".dll",
             ".sh", ".bat", ".com", ".scr", ".jar")) or any(
            word in _leaf for word in (
                "token", "secret", "password", "credential")):
        raise ValueError("report filename is secret/archive-named")
    _refuse_symlinked_ancestors(path)
    if path.is_symlink() or path.is_dir() or (
            path.exists() and (not path.is_file()
                               or path.stat().st_nlink > 1)):
        raise ValueError(
            f"report path {path} is a symlink/hardlink/not a "
            "regular file")
    summary = summarize(rows, period=period, d1_bars=d1_bars,
                        d1_stale=d1_stale)
    lines = ["# GoldenSwing backtest report", "",
             f"period: {_one_line(period) or '(unspecified)'}", "",
             "## Summary", "", format_summary(summary), "",
             "## Trades", ""]
    for i, trade in enumerate(rows, 1):
        pnl = trade.get("pnl")
        if pnl is None:
            pnl = next(
                (v for k, v in trade.items()
                 if _canon_key(k) == "pnl_money"), None)
        pnl_text = ("unknown" if pnl is None
                    else _hair15(_finite(pnl, 'pnl')))
        lines.append(
            f"{i}. {_one_line(trade.get('playbook', '?'))} "
            f"{_one_line(trade.get('direction', ''))} "
            f"r={_hair15(_finite(trade.get('r_net'), 'r_net'))}R "
            f"pnl={pnl_text} "
            f"({_one_line(trade.get('reason', ''))})")
    # Strict JSON: PF inf is the string "inf", never the invalid
    # Infinity literal; allow_nan=False refuses anything else.
    raw_summary = dict(summary)
    if raw_summary["profit_factor"] == float("inf"):
        raw_summary["profit_factor"] = "inf"
    lines += ["", "## Raw", "", "```json",
              json.dumps({"summary": raw_summary, "trades": rows},
                         indent=2, default=str, allow_nan=False),
              "```", ""]
    text = "\n".join(lines)
    if len(text) > _MAX_REPORT_CHARS:
        raise ValueError(
            "report too large to export whole; refusing a "
            "truncated/flood export")
    # Pin the parent directory by fd (data8c TOCTOU): an
    # ancestor swapped for a symlink after the checks above
    # cannot redirect the temp write or the replace.
    # Walk every ancestor by dir fd (journal9c): opening the
    # parent by path followed an intermediate ancestor swapped
    # for a symlink after the checks above.
    _abs_parent = path.parent if path.parent.is_absolute() \
        else Path.cwd() / path.parent
    try:
        dir_fd = os.open("/", os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0))
        for _part in _abs_parent.parts[1:]:
            try:
                _next = os.open(
                    _part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=dir_fd)
            except FileNotFoundError:
                # Create missing parents by dir fd only
                # (data10c): path mkdir(parents=True) followed
                # an ancestor swapped for a symlink after the
                # checks above and created directories where
                # the link pointed.
                os.mkdir(_part, 0o700, dir_fd=dir_fd)
                _next = os.open(
                    _part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = _next
    except OSError as exc:
        raise ValueError(
            f"report path {path} ancestor unusable/"
            f"symlinked: {exc}") from exc
    tmp = None
    tmp_id = None
    try:
        for _attempt in range(100):
            tmp = f".{path.name}.{os.urandom(8).hex()}.tmp"
            try:
                fd = os.open(
                    tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    | getattr(os, "O_NOFOLLOW", 0), 0o600,
                    dir_fd=dir_fd)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError("cannot create report temp file")
        _tmp_st = os.fstat(fd)
        tmp_id = (_tmp_st.st_dev, _tmp_st.st_ino)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            st = os.stat(path.name, dir_fd=dir_fd,
                         follow_symlinks=False)
        except FileNotFoundError:
            st = None
        if st is not None and (
                not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1):
            raise ValueError(f"report path {path} is a symlink")
        _now = os.stat(tmp, dir_fd=dir_fd,
                       follow_symlinks=False)
        if not _stat.S_ISREG(_now.st_mode) \
                or _now.st_nlink != 1 \
                or (_now.st_dev, _now.st_ino) != tmp_id:
            raise ValueError(
                "report temp was swapped; refusing to "
                "publish through it")
        os.replace(tmp, path.name, src_dir_fd=dir_fd,
                   dst_dir_fd=dir_fd)
        tmp = None
    finally:
        if tmp is not None:
            try:
                _now = os.stat(tmp, dir_fd=dir_fd,
                               follow_symlinks=False)
                if (_now.st_dev, _now.st_ino) == tmp_id:
                    os.unlink(tmp, dir_fd=dir_fd)
            except OSError:
                pass
        os.close(dir_fd)
    return path, summary


def chunk_text(text: str, limit: int = TELEGRAM_MESSAGE_LIMIT) -> list[str]:
    """Split ``text`` into Telegram-sized chunks on line boundaries.

    Delegates to :func:`goldenswing.alerts.markup.split_text` —
    one splitting authority for Telegram-bound output
    (``render_messages`` for HTML surfaces, ``split_text`` for
    plain text).  Behavior is unchanged: lossless chunks of at
    most ``limit`` chars, split on line boundaries, with a single
    over-long line hard-split into limit-sized pieces.
    """
    from goldenswing.alerts.markup import split_text
    return split_text(text, limit)


# Canonical snapshot (jrnl13b) for _restore_canonical:
# vocabularies/thresholds and the redactor/formatter
# functions themselves, captured once at import.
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
                          frozenset, re.Pattern, dict, set)
         or callable(_value)
         or type(_value).__name__ == "module")
    and not _name.startswith("__")}
_register14_modules()
