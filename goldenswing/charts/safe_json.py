"""The one JSON seam every chart surface embeds through.

Python's ``json.dumps`` default emits bare ``NaN`` / ``Infinity``
tokens — invalid JSON. Every page here hands its model to the
browser's ``JSON.parse`` (role pages, signal view, study/bento,
signal web) or to a JS literal (reader), so ONE non-finite value
anywhere — a NaN bar, a NaN entry, an inf profit factor — made
the parse throw and the whole chart rendered blank. The corrupt
value is absent data, not a reason to lose the surface:
non-finite floats sanitize to ``null`` here, and bar series are
cleaned at construction (:func:`clean_bar_dicts`,
:func:`clean_bar_rows`) because Lightweight Charts' ``setData``
also requires finite OHLC at ascending unique times.

``dumps_for_html`` additionally escapes ``<``, ``>``, ``&`` so a
payload string can never break out of its ``<script>`` block.
"""
from __future__ import annotations

import functools
import json
import math
import numbers
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from itertools import islice

from ..finite import sanitize_finite as sanitize
from ._seam16 import forged_key16 as _seam16_forged_key
from ._seam16 import scan16 as _seam16_scan
from ._seam16 import scrub16 as _seam16_scrub
from ._seam16 import taint16 as _seam16_taint

#: Plausible bar epoch window (1970..2100): a huge/negative time
#: is corrupt data, and LWC throws on it, blanking the chart.
_EPOCH_MIN, _EPOCH_MAX = 0, 4_102_444_800
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


#: JS numbers are IEEE doubles: an int beyond 2**53 parses back
#: as a different number, and 10**400 parses as Infinity — the
#: exact poison this seam exists to keep out. Absurd ints (and
#: the 4300-digit int->str crash) are absent data, like NaN.
_MAX_SAFE_INT = 2 ** 53

#: Secret-bearing key vocabulary (chart5b): a token/password/
#: api-key field smuggled into a model must never ride the page
#: JSON, however respelled — fullwidth, Cyrillic/Greek
#: homoglyphs, zero-width joiners, snake/kebab/camel case all
#: fold to one spelling before the check. A count/usage/limit
#: OF tokens is a measurement, not a secret, and stays.
_SECRET_WORDS = frozenset({
    "token", "secret", "password", "passwd", "pwd", "apikey",
    "privatekey", "authorization", "cookie", "credential",
    "credentials", "sessionid", "sessionkey", "sessiontoken",
    "accesstoken", "refreshtoken", "clientsecret", "auth",
    "authkey", "accesskey", "signingkey", "jwt", "bearer",
    "otp", "totp", "otpcode", "mnemonic", "seedphrase",
    "passcode", "passphrase", "privkey", "private", "csrf",
    "xsrf", "seed", "walletseed", "encryptionkey", "masterkey",
    "sshkey", "deploykey", "licensekey", "activationkey",
    "verificationcode", "sessionhash", "passkey",
    "accesscode", "securitycode", "recoverykey", "backupcode",
    "onetimecode", "loginkey", "webhookkey",
    "connectionstring", "drowssap", "nekot", "terces",
    "authheader", "sessionvalue", "sid", "clientid",
    "yekipa", "eikooc", "redearb", "pin", "pincode",
    "recovery", "recoveryphrase", "backupphrase",
    "dees", "nip", "pto", "cinomenm", "esarhpssap",
    "cvv", "cvc", "iban"})
_SECRET_SUFFIXES = ("token", "secret", "password", "passwd",
                    "apikey", "privatekey", "credential",
                    "passcode", "passphrase", "privkey", "csrf",
                    "walletseed", "encryptionkey", "masterkey",
                    "sshkey", "deploykey", "licensekey",
                    "activationkey", "verificationcode",
                    "sessionhash", "passkey", "accesscode",
                    "securitycode", "recoverykey", "backupcode",
                    "onetimecode", "loginkey", "webhookkey",
                    "connectionstring", "signingkey")
_MEASURE_SUFFIXES = ("count", "total", "usage", "limit",
                     "used", "remaining", "budget")
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u200b": "", "\u200c": "",
    "\u200d": "", "\ufeff": "", "\u00ad": ""})


_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s"})

# Letters NFKD does not decompose to ASCII (chart8a: a diacritic
# or small-cap respelling -- token with an umlaut o, small-cap
# t -- folded to a different word and rode whole).
_EXTRA_FOLD = str.maketrans({
    "\u00f8": "o", "\u0111": "d", "\u0142": "l",
    "\u0131": "i", "\u00e6": "ae", "\u0153": "oe",
    "\u00fe": "th", "\u00f0": "d",
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u0455": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z"})


def _strip_marks(text: str) -> str:
    """NFKD with combining marks dropped: an accented or
    combining-mark respelling is the same word."""
    folded = unicodedata.normalize("NFKD", text)
    # Distinct-char delete table (perf20c): same chars drop,
    # one C translate instead of a per-char category genexpr.
    marks = {ord(ch): None for ch in set(folded)
             if unicodedata.category(ch) == "Mn"}
    return folded.translate(marks) if marks else folded


def _fold_key(key) -> str:
    """One spelling for a key: NFKC, homoglyphs, leetspeak and
    separators all fold away (chart6c: t0ken / passw0rd /
    token2 / access_token_value rode the page whole)."""
    if type(key) is str:
        return _fold_key_str(key)
    if not isinstance(key, str):
        return ""
    return _fold_key_str(str.__str__(key))


@functools.lru_cache(maxsize=2048)
def _fold_key_str(key: str) -> str:
    # Cached (perf17c): bar/model keys repeat per bar dict;
    # the fold is pure.  ASCII fast path: NFKC/casefold/
    # homoglyphs are identity-or-lower, leet still applies.
    if key.isascii():
        folded = key.lower().translate(_LEET)
    else:
        folded = _strip_marks(unicodedata.normalize(
            "NFKC", key).casefold().translate(
                _HOMOGLYPHS).translate(_EXTRA_FOLD)).translate(
                    _LEET)
    return "".join(ch for ch in folded if ch.isalnum())


#: Legitimate words whose spelling merely contains a secret
#: word as a morpheme (web6a: "tokenizer" is a model component,
#: not a token; the chart6c substring fold dropped it). Exact
#: word forms only — "tokenizer_value" still names a value and
#: stays secret below.
_LEGIT_WORDS = frozenset({
    "tokenize", "tokenizer", "tokenizers", "tokenized",
    "tokenizing", "tokenization", "tokenise", "tokeniser",
    "tokenisers", "tokenised", "tokenising", "tokenisation",
    "secretary", "secretaries", "secretarial"})


# perf17c: substring vocabularies as one C regex scan each.
_SECRET_SUBSTR_RE = re.compile(
    "token|secret|password|passwd|apikey|privatekey|"
    "authorization|cookie|bearer|credential|mnemonic|"
    "seedphrase|passcode|passphrase|privkey|jwt|passkey|"
    "accesscode|securitycode|recoverykey|backupcode|"
    "connectionstring|drowssap|nekot|terces|authheader|"
    "sessionvalue|clientid|yekipa|eikooc|redearb")
_MEASURE_SECRET_RE = re.compile(
    "token|secret|password|credential|apikey")
# Every _SECRET_VALUE_RE alternative needs one of these
# triggers in the FOLDED text (chart8a: leet/diacritic/
# homoglyph respellings fold to the plain trigger first).
_REDACT_TRIGGERS = (
    "pin", "recovery", "backup", "dees", "nip", "pto",
    "cinomenm", "esarhpssap", "s e e", "p i n", "o t p",
    "se-ed", "mnem-", "- ---",
    "bearer", "authorization", "token", "secret", "password",
    "passwd", "credential", "passcode", "passphrase",
    "privkey", "private", "session", "api", "auth", "begin",
    "eyj", "cookie", "otp", "mnemonic", "seed", "akia",
    "ghp_", "gho_", "sk-", "xox", "aiza", ":", "csrf", "pwd",
    "verification", "://", "response", "key", "code",
    "passkey", "drowssap", "nekot", "terces", "connection",
    "t o", "p a s", "s e c", "b e a", "basic", "header",
    "sid", "yekipa", "eikooc", "redearb", "client",
    "to-", "se-", "pass.", "tok.", "cvv", "cvc", "iban",
    "c v v", "i b a n", "covery")


def is_secret_key(key, _restore=None) -> bool:
    """True when a mapping key names a secret, any spelling."""
    if _restore is not None:
        _restore()
    if type(key) is str:
        return _is_secret_key_str(key)
    folded = _fold_key(key)
    return _is_secret_folded(folded)


@functools.lru_cache(maxsize=2048)
def _is_secret_key_str(key: str) -> bool:
    # Cached (perf17c): model/bar keys repeat per dict.
    return _is_secret_folded(_fold_key_str(key))


#: Pinned honest identifiers (chart12c): fencing_token /
#: pin_bar / sweep_index / planned_targets / stop_loss and
#: session_*/margin_*/currency_* measurements are names,
#: not secrets — fencing_token was redacted as a token.
_HONEST_KEYS = frozenset({
    "fencingtoken", "pinbar", "sweepindex",
    "plannedtargets", "stoploss", "tokencount"})


def _is_secret_folded(folded: str) -> bool:
    if not folded or folded.endswith(_MEASURE_SUFFIXES):
        return False
    if folded in _HONEST_KEYS:
        return False
    if folded in _SECRET14_KEYS or folded.rstrip(
            "0123456789") in _SECRET14_KEYS:
        return True
    if folded.startswith(("session", "margin", "currency")) \
            and not folded.endswith(
                ("id", "key", "token", "secret", "cookie",
                 "hash", "value")):
        return False
    # Trailing digits are a respelling (token2, bearer2), never
    # a different field.
    core = folded.rstrip("0123456789")
    if core in _SECRET_WORDS:
        return True  # dees: plural strip must not unname it
    if core.endswith("s") and len(core) > 3:
        core = core[:-1]  # plural respelling (web10c)
    if core in _LEGIT_WORDS:
        return False
    if core in _SECRET_WORDS or core.endswith(_SECRET_SUFFIXES):
        return True
    # Synonym heads (chart11c): seedValue / recoveryPhrase /
    # pinCode named the secret beside the value and rode whole.
    if core.startswith(("seed", "recovery", "backupphrase",
                        "mnemonic", "passphrase")) or (
            core.startswith("pin") and core[3:] in (
                "code", "value", "hash", "id", "key")):
        return True
    if _SECRET_SUBSTR_RE.search(core):
        return True
    return (core.startswith("auth") and core[4:] in (
        "key", "token", "value", "id", "hash")) or (
        core.startswith("otp") and core[3:] in (
            "key", "token", "value", "id", "hash", "code"))


@functools.lru_cache(maxsize=2048)
def _key_info(key: str):
    """(is_secret, clean_key, folded, measure_secret) for an
    exact str key (perf20c): bar/model keys repeat per dict
    and each paid secret-check + sanitize + fold + measure
    scans.  Pure function of the key."""
    folded = _fold_key_str(sanitize(key[:512])[:512])
    return (_is_secret_key_str(key),
            sanitize(key[:512])[:512], folded,
            bool(folded.endswith(_MEASURE_SUFFIXES)
                 and _MEASURE_SECRET_RE.search(folded)))


#: Credential-shaped text inside a VALUE, matched on a FOLDED
#: copy (chart8a): homoglyph/leet/diacritic respellings, an
#: underscored prefix (client_secret= / my_token= -- the old
#: word-boundary anchor missed every prefixed assignment), a
#: bare Authorization/Cookie value, and URL/HTML-encoded
#: separators (token%3D / token&#61; / Bearer%20) all rode the
#: page whole. A count OF tokens (token_count=42) and a session
#: NAME (session=london) are measurements, not secrets.
# (separators in FOLDED spelling: leet folds 3->e, 0->o,
# 1->i, 5->s, so %3D arrives as %ed, &#61; as &#6i;)
_SEP = (r"(?:\s*(?::=|=>|[:=])\s*|%e[da]|%2se[da]|&#o*6i;"
        r"|&#o*s8;|&#xo*e[da];|&equals;|&colon;)")
_SECRET_WORD = (
    r"(?:api[ _.-]*key|access[ _.-]*token|refresh[ _.-]*token|"
    r"auth[ _.-]*token|session[ _.-]*(?:id|key|token|hash)|"
    r"private[ _.-]*key|seed[ _.-]*phrase|wallet[ _.-]*seed|"
    r"secret[ _.-]*key|verification[ _.-]*code|"
    r"(?:encryption|master|ssh|deploy|license|activation|"
    r"signing|client|app|consumer)[ _.-]*key|"
    r"pass[ _.-]*word|pass[ _.-]*code|pass[ _.-]*phrase|"
    r"pass[ _.-]*keys?|(?:access|security|backup|"
    r"one[ _.-]*time)[ _.-]*codes?|(?:recovery|login|"
    r"webhook)[ _.-]*keys?|connection[ _.-]*string|"
    r"drowssap|nekot|terces|yekipa|eikooc|redearb|"
    r"to[ _.-]ken|se[ _.-]cret|"
    r"(?:auth|authorization)[ _.-]*header|"
    r"session[ _.-]*cookie|client[ _.-]*id|sid|"
    r"token|secret|passwd|credential|privkey|mnemonic|"
    r"cookie|csrf|xsrf|pwd|seed|otp|auth|pin|recovery|"
    r"dees|nip|pto|cinomenm|esarhpssap|"
    r"(?:recovery|backup)[ _.-]*phrase|"
    r"se[ _.-]ed|mnem[ _.-]onic)")
_SECRET_VALUE_RE = re.compile(
    r"\b(bearer(?:\s*[:=]\s*|\s+|%2o|\+))\S{4,}"
    r"|\b(authorization" + _SEP
    + r"(?:(?:basic|bearer|token)\s+)?)\S+"
    r"|\b((?:set-)?cookie" + _SEP
    + r")(?:\S+(?:\s*;\s*\S+)+|\S+)"
    # header/cookie named in words, bare Basic credentials,
    # and the is-form for every secret word (chart10c):
    # only "password is" was covered, so "api key is <v>",
    # "auth header <v>" and "Basic <b64>" rode whole.
    r"|\b((?:(?:auth|authorization)[ _.-]*header|"
    r"session[ _.-]*cookie|client[ _.-]*id|redearb)"
    r"\s+)\S{4,}"
    r"|\b(basic\s+)(?=\S*\d)\S{4,}"
    r"|\b((?:token|secret|cookie|api[ _.-]*key|"
    r"private[ _.-]*key|seed(?:[ _.-]*phrase)?|"
    r"mnemonic(?:[ _.-]*phrase)?|"
    r"(?:pin|otp)(?:[ _.-]*code)?|"
    r"recovery(?:[ _.-]*(?:code|phrase))?|"
    r"backup[ _.-]*phrase|private[ _.-]*seed|"
    r"session[ _.-]*(?:id|cookie)|credential|passphrase|"
    r"passcode|authorization|sid)\s+(?:is|was)\s+)"
    r"(?!(?:required|strict|policy|reset|changed|expired|"
    r"invalid|incorrect|missing|empty|weak|strong)\b)\S{4,}"
    r"|\b((?:password|passwd|pwd|token|secret)[-_]"
    r"(?:is|was)[-_: ]*)\S+"
    # spaced-letter respelling (t o k e n = ...): the same
    # assignment to every reader (chart9a)
    # compound spaced heads first, and bare spaced heads
    # never eat phrase/code/level/rally/bar as the value:
    # "seed phrase <v>" / "pin code <v>" leaked the real
    # value, "seed level" was eaten (chart11 merge)
    r"|\b((?:s\s*e\s*e\s*d\s+(?:phrase|words|tail)|"
    r"(?:p\s*i\s*n|o\s*t\s*p)\s+code)"
    r"(?:\s+(?:is|was|are))?\s+"
    r"(?:(?:tail|words)\s+)?)\S{4,}"
    r"|\b((?:t\s*o\s*k\s*e\s*n|p\s*a\s*s\s*s\s*w\s*o"
    r"\s*r\s*d|p\s*a\s*s\s*s\s*c\s*o\s*d\s*e|"
    r"s\s*e\s*c\s*r\s*e\s*t|a\s*p\s*i\s*k"
    r"\s*e\s*y|b\s*e\s*a\s*r\s*e\s*r|"
    r"s\s*e\s*e\s*d|p\s*i\s*n|o\s*t\s*p|"
    r"c\s*v\s*v|i\s*b\s*a\s*n)"
    r"\s*[:= ]\s*)"
    r"(?!(?:phrase|code|level|rally|bar|tail|words)\b)"
    r"\S{4,}"
    # morse secret word (chart11c): "- --- -.- . -. =<v>"
    r"|((?:-\s+---\s+-\.-\s+\.\s+-\.)\s*[:=]\s*)\S+"
    # space-separated header value (X-Api-Key <value>): no
    # separator glyph at all (chart9a)
    r"|\b((?:x[ _.-]*)?(?:api[ _.-]*key|access[ _.-]*token|"
    r"refresh[ _.-]*token|auth[ _.-]*token|csrf[ _.-]*token)"
    r"\s+)\S{4,}"
    r"|\b((?:otp|verification)[ _.-]*code\s*[:=]?\s*)\S+"
    # "pin code is <v>": the code/phrase tail is part of the
    # secret name, never the value -- consuming it as the
    # value left the real value standing (chart11 merge).
    # Compound names first: an optional tail would match the
    # bare head and eat the tail as the value.
    r"|\b((?:seed[ _.-]*(?:phrase|words|tail)|"
    r"(?:pin|otp)[ _.-]*code|"
    r"mnemonic[ _.-]*phrase|"
    r"(?:re\s+covery|recovery)[ _.-]*"
    r"(?:code|phrase|tail)|"
    r"backup[ _.-]*(?:phrase|codes?)|private[ _.-]*seed)"
    r"(?:\s+(?:is|was|are))?\s+"
    r"(?:(?:tail|words)\s+)?)"
    r"(?!(?:required|strict|policy|reset|changed|expired|"
    r"invalid|incorrect|missing|empty|weak|strong|"
    r"range|count|total|usage|limit)\b)\S{4,}"
    r"|\b((?:seed|pin|otp|passphrase|mnemonic|recovery)"
    r"(?:\s+(?:is|was|are))?\s+)"
    r"(?!(?:required|strict|policy|reset|changed|expired|"
    r"invalid|incorrect|missing|empty|weak|strong|"
    r"range|count|total|usage|limit|level|rally|bar|"
    r"phrase|code)\b)\S{4,}"
    # Plain-phrase labels (chart12c): "passcode <v>",
    # "pass code <v>", "cvv <v>", "one time code <v>"
    # rode whole — only the is-form was covered.
    r"|\b((?:pass[ _.-]*code|cvv|cvc|iban|otp|"
    r"backup[ _.-]*codes?|"
    r"one[ _.-]*time[ _.-]*code)"
    r"(?:\s+(?:is|was|are))?\s*[:= ]\s*)"
    r"(?!(?:required|strict|policy|reset|changed|expired|"
    r"invalid|incorrect|missing|empty|weak|strong|range|"
    r"count|total|usage|limit|level|rally|bar)\b)\S{4,}"
    r"|\b((?:password|passwd|pwd|passcode)\s+is\s+)"
    r"(?!(?:required|strict|policy|reset|changed|expired|"
    r"invalid|incorrect|missing|empty|weak|strong)\b)\S{4,}"
    # URL userinfo password (scheme://user:pass@host) and the
    # Digest response hash: credentials with no secret word
    # naming them (chart9a)
    r"|([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^/\s@]+(?=@)"
    r"|\b(response\s*=\s*\"?)"
    r"[a-z0-9]{16,}"
    # glued/prefixed assignment (mysecret=, token123= in folded
    # spelling tokeni2e, token_value=): the prefix, the
    # leet-folded digit suffix and the _value/_hash tail are
    # respellings, never a different field (chart9a)
    r"|\b((?:[a-z0-9]+[_-])*[a-z0-9]*?" + _SECRET_WORD
    + r"[0-9ieasto]{0,4}(?:[_-](?:value|hash|code))?"
    r"(?![_-]?(?:count|total|usage|limit|used|"
    r"remaining|budget)\b)" + _SEP + r")\S+"
    r"|(-----begin [a-z ]*private key-----\s*)\S+"
    r"|\beyj[a-z0-9_-]{8,}\.[a-z0-9_-]{4,}\.[a-z0-9_-]{4,}\b"
    # telegram bot id in folded spelling (digits leet-fold)
    r"|\b[0-9ieasto]{6,}:[a-z0-9_-]{30,}\b"
    r"|\bakia[a-z0-9]{16,}\b"
    r"|\bgh[pousr]_[a-z0-9]{20,}\b"
    r"|\bsk-(?:ant-|proj-)?[a-z0-9_-]{16,}\b"
    r"|\bxox[baprs]-[a-z0-9-]{10,}\b"
    r"|\baiza[a-z0-9_-]{20,}\b")


@functools.lru_cache(maxsize=4096)
def _fold_piece(ch: str) -> str:
    return _strip_marks(unicodedata.normalize(
        "NFKC", ch).casefold().translate(
            _HOMOGLYPHS).translate(_EXTRA_FOLD)).translate(_LEET)


def _fold_for_redact(text: str):
    """(folded, index_map): each original char folded to its
    plain spelling (NFKC, casefold, homoglyphs, diacritic
    strip, leet), remembering which original index each folded
    char came from so a match redacts the ORIGINAL span and
    honest text around it is byte-identical."""
    # perf20c: exact ASCII folds in two C passes — NFKC/NFKD
    # identity, no Mn marks, homoglyph/extra keys all
    # non-ASCII, casefold is lower; only leet still applies,
    # and every char maps to itself.  This ran per char per
    # string in every chart payload (2000 bar labels).
    if text.isascii():
        return text.lower().translate(_LEET), \
            list(range(len(text)))
    folded_chars = []
    index_map = []
    for i, ch in enumerate(text):
        piece = _fold_piece(ch)
        for folded_ch in piece:
            folded_chars.append(folded_ch)
            index_map.append(i)
    return "".join(folded_chars), index_map


_URL_USERINFO_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:)[^/\s@]+(?=@)")


def _redact_once(text: str) -> str:
    # URL userinfo first, on the ORIGINAL text: the leet fold
    # turns "@" into "a", erasing the userinfo boundary the
    # folded pattern would need (chart9a).
    if "://" in text:
        text = _URL_USERINFO_RE.sub(r"\1[redacted]", text)
    # IBAN shapes (chart12c): spaced groups and the bare
    # compact form are account numbers with no keyword
    # needed; the leet fold mangles the groups, so this
    # runs on the original text.  A plain/split IBAN label
    # with a digit-bearing value takes the WHOLE tail
    # (merge12): group-only redaction left the last token
    # standing and destroyed the label downstream scrubs
    # needed to see it.
    text = re.sub(
        r"(?i)\b(?:iban|i\s+b\s+a\s+n)\b"
        r"(?:\s+(?:is|was|are))?\s*[:=]?\s*"
        r"(?=\S*\d).*$",
        "iban [redacted]", text)
    text = re.sub(
        r"(?i)\biban\s+[A-Z]{2}\d{2}"
        r"(?:\s+[A-Z0-9]{2,4}){2,}\b",
        "iban [redacted]", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?:\s+[A-Z0-9]{4}){2,}"
        r"(?:\s+[A-Z0-9]{1,4})?\b", "[redacted]", text)
    text = re.sub(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b",
                  "[redacted]", text)
    # perf20c: index map only when a trigger actually hits.
    if text.isascii():
        folded = text.lower().translate(_LEET)
        index_map = None
    else:
        folded, index_map = _fold_for_redact(text)
    if not any(trigger in folded
               for trigger in _REDACT_TRIGGERS):
        return text
    if index_map is None:
        index_map = list(range(len(text)))
    out = []
    pos = 0
    for m in _SECRET_VALUE_RE.finditer(folded):
        prefix = next((g for g in m.groups() if g), "")
        keep_end = m.start() + len(prefix)
        start = index_map[m.start()] if m.start() < len(
            index_map) else len(text)
        keep = index_map[keep_end] if keep_end < len(
            index_map) else len(text)
        end = index_map[m.end() - 1] + 1 if m.end() > m.start() \
            else keep
        if start < pos:
            continue
        out.append(text[pos:keep])
        out.append("[redacted]")
        pos = end
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


_REDACT_CACHE: dict = {}


def _cache_hit_ok(text: str, hit) -> bool:
    """A poisoned label-cache entry (chart12c) must not
    forge clean text or a claim: a real hit is the text
    itself with no secret value standing, or a redaction
    with no secret value left in it."""
    if not isinstance(hit, str):
        return False
    if hit == text:
        # Fast path: no secret trigger, nothing to forge.
        if text.isascii() and not any(
                trigger in text.lower().translate(_LEET)
                for trigger in _REDACT_TRIGGERS) and \
                not _secret16(text) and \
                _auth16_pair(text) is None and \
                not _transformed16_dissent(text) and \
                "xn--" not in text.casefold() and not any(
                    _births16(_tok16)
                    for _tok16 in text.split()
                    if len(_tok16) >= 4 and (any(
                        not _c16.isalnum()
                        for _c16 in _tok16) or (
                        len(_tok16) >= 8 and any(
                            _c16.isupper()
                            for _c16 in _tok16) and any(
                            _c16.islower()
                            for _c16 in _tok16)))):
            return True
        return _redact_secret_text_uncached(text) == text
    if "[redacted]" not in hit and "<redacted>" not in hit:
        return False
    return _redact_secret_text_uncached(hit) == hit


def redact_secret_text(text: str, _restore=None) -> str:
    if _restore is not None:
        _restore()
    # perf20c memo: bar/model string values repeat per bar
    # (labels, notes, statuses); short exact strings cache
    # in a bounded dict, longer/non-str go straight through.
    if type(text) is str and len(text) <= 128:
        hit = _REDACT_CACHE.get(text)
        if hit is not None and _cache_hit_ok(text, hit):
            return hit
        result = _redact_secret_text_uncached(text)
        if len(_REDACT_CACHE) >= 8192:
            _REDACT_CACHE.clear()
        _REDACT_CACHE[text] = result
        return result
    return _redact_secret_text_uncached(text)


_redact_secret_text_base16 = redact_secret_text


# Charts18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# charts stems (chart/desk/signal/reader/study/page/
# terminal/evidence/artifact/screenshot/recap/tile/
# structure/candle/timeframe/indicator/level/zone/
# trend/session/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/identity/sender/status/filled/fresh) and
# config/journal/geometry stems,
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
_CHA18_AUTH = frozenset((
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
_CHA18_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_CHA18_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA18_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA18_HONEST_PAIR = frozenset((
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
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA18_HONEST_PAIR = _CHA18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CHA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cha18_dechunk(body):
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


def _cha18_decodes(cand):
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


def _cha18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cha18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cha18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA18_FOLD))
            out.add(decoded.translate(
                _CHA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha18_dechunk(token):
        for word in _cha18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha18_dechunk(word):
                for word2 in _cha18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha18_transforms(low):
            out.add(word)
    return out


def _cha18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA18_MORSE for p in parts):
            return "".join(_CHA18_MORSE[p] for p in parts)
    return ""


def _cha18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA18_AUTH and b in _CHA18_STEM
                    and (a, b) not in _CHA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA18_STEM and (
                        a, rest) not in _CHA18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _CHA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _CHA18_DISSENT
                or compact in _CHA18_DISSENT
                or any(p in reading
                       for p in _CHA18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA18_HONEST_PAIR:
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



def _cha18_transforms_case(word):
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

def _cha18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha18_judge_reading(
            low, True, prose, secret_only)
    if _cha18_extra_bad(text, prose, secret_only):
        return True
    if _cha18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha18_morse_reading(text.strip())
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha18_transforms(
                            word.lower()):
                        if _cha18_judge_reading(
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
                for twin in _cha18_transforms_case(
                        cand_body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha18_transforms(body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha18_token_readings(label):
            if _cha18_judge_reading(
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
        for _reading in _cha18_token_readings(_head):
            if _reading in _CHA18_SECRET or \
                    _cha18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA18_AUTH
                    and tails & _CHA18_STEM):
                _auth17 = heads & _CHA18_AUTH
                _stem17 = tails & _CHA18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha18_token_readings(tokens[0]):
            if reading != low and _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cha18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CHA18_SKEL = {}
for _w in (_CHA18_AUTH | _CHA18_STEM | _CHA18_DISSENT
           | _CHA18_SECRET):
    _sk = _cha18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CHA18_SKEL and _CHA18_SKEL[_sk] != _w:
            _CHA18_SKEL[_sk] = ""
        else:
            _CHA18_SKEL[_sk] = _w
_CHA18_SKEL = {k: v for k, v in _CHA18_SKEL.items() if v}
_CHA18_VOCAB = (_CHA18_AUTH | _CHA18_STEM
                | _CHA18_DISSENT | _CHA18_SECRET)


def _cha18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CHA18_VOCAB or not word.isalpha():
        return ""
    hit = _CHA18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CHA18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CHA18_VOCAB:
            return cand
    return ""


def _cha18_codepoint_readings(text):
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


def _cha18_morse18_reading(text):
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
        if all(p in _CHA18_MORSE for p in norm):
            return "".join(_CHA18_MORSE[p] for p in norm)
    return ""


def _cha18_chunkrev_bodies(text):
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
            for joined in _cha18_dechunk(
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


def _cha18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cha18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cha18_codepoint_readings(token):
        out.add(word)
    morse = _cha18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cha18_chunkrev_bodies(token):
        for word in _cha18_decodes(body):
            out.add(word.lower())
            for word2 in _cha18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cha18_dechunk(token):
        for word in _cha18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cha18_transforms_case(cand):
                for word in _cha18_decodes(twin):
                    out.add(word.lower())
    return out


def _cha18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cha18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cha18_judge_reading(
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
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note" for w in collapsed]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cha18_codepoint_readings(text):
        if _cha18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cha18_codepoint_readings(head))
            heads.add(_cha18_morse18_reading(head))
            heads |= _cha18_token_extra(head.strip())
            heads |= _cha18_token_readings(head.strip())
            if heads & _CHA18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cha18_morse18_reading(text)
    if morse and _cha18_judge_reading(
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
                    _cha18_codepoint_readings(head.strip())
                    or _cha18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CHA18_AUTH                         and tail.lower() not in _CHA18_STEM:
                    _heads = _cha18_token_readings(
                        head.strip())
                    _tails = _cha18_token_readings(
                        tail.strip())
                    if any(
                            a in _CHA18_AUTH
                            and b in _CHA18_STEM
                            and (a, b) not in
                            _CHA18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cha18_token_extra(head.strip())
            heads |= set(_cha18_codepoint_readings(head))
            tails = _cha18_token_extra(tail.strip())
            tails |= set(_cha18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CHA18_AUTH and b in _CHA18_STEM
                   and (a, b) not in _CHA18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CHA18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cha18_chunkrev_bodies(text):
        for word in _cha18_decodes(body):
            if _cha18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cha18_decodes(word):
                if _cha18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cha18_transforms_case(body):
                for word in _cha18_decodes(twin):
                    if _cha18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Charts17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside charts stems
# (chart/desk/signal/reader/study/page/terminal/
# evidence/artifact/screenshot/recap/tile/structure/
# candle/timeframe/indicator/level/zone/trend/
# session/live/demo/connected/healthy/ok/confirmed/
# open/clearance/qualified/eligible/owner/mirror/
# identity/sender/status/filled/fresh)
# and config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CHA17_AUTH = frozenset((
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
_CHA17_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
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
_CHA17_DISSENT = frozenset((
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
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA17_PHRASE = (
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
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA17_HONEST_PAIR = frozenset((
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
    ("true", "volume"), ("valid", "volume")))
_CHA17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cha17_dechunk(body):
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



def _cha17_decodes(cand):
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



def _cha17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cha17_token_readings(token):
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
            out.add(decoded.translate(_CHA17_FOLD))
            out.add(decoded.translate(
                _CHA17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha17_dechunk(token):
        for word in _cha17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha17_dechunk(word):
                for word2 in _cha17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha17_transforms(low):
            out.add(word)
    return out



def _cha17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA17_MORSE for p in parts):
            return "".join(_CHA17_MORSE[p] for p in parts)
    return ""



def _cha17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA17_AUTH and b in _CHA17_STEM
                    and (a, b) not in _CHA17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA17_STEM and (
                        a, rest) not in _CHA17_HONEST_PAIR:
                    return True
        # Negated dissent stands (charts16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _CHA17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _CHA17_DISSENT
                or compact in _CHA17_DISSENT
                or any(p in reading
                       for p in _CHA17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA17_HONEST_PAIR:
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




def _cha17_transforms_case(word):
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


def _cha17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha17_judge_reading(
            low, True, prose, secret_only)
    if _cha17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha17_morse_reading(text.strip())
    if morse and _cha17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha17_transforms(
                            word.lower()):
                        if _cha17_judge_reading(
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
                for twin in _cha17_transforms_case(
                        cand_body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha17_transforms(body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha17_token_readings(label):
            if _cha17_judge_reading(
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
        for _reading in _cha17_token_readings(_head):
            if _reading in _CHA17_SECRET or \
                    _cha17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA17_AUTH
                    and tails & _CHA17_STEM):
                _auth17 = heads & _CHA17_AUTH
                _stem17 = tails & _CHA17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha17_token_readings(tokens[0]):
            if reading != low and _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def redact_secret_text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_web17_bad(args[0], prose=True, secret_only=True) or _web18_bad(args[0], prose=True, secret_only=True)):
        return "[redacted]"
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True, secret_only=True) or _cha18_bad(args[0], prose=True, secret_only=True)):
        return "[redacted]"
    _out16 = _redact_secret_text_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def _redact_secret_text_uncached(text: str) -> str:
    """Redact, including double-encoded keys/separators
    (web10c: p%2540ssword / api%255Fkey / password&#38;#61;
    decode to the plain assignment one layer down and rode
    whole). Only when the plain pass left a decoded secret
    assignment standing does the decoded spelling replace
    the text — honest encoded text stays byte-identical."""
    # Round14 dress first and last (charts14c); honest
    # phrases protected from the plain redactor too
    # (token count / pin bar were eaten as values).
    _held14 = []
    def _hold14(m):
        _held14.append(m.group(0))
        return f"\ue000{len(_held14) - 1}\ue001"
    text = _HONEST14_RE.sub(_hold14, scrub15_text(text))
    out = _redact_once(text)
    if "%25" not in out and "&#" not in out \
            and "&amp;#" not in out:
        out = scrub15_text(out)
        for _i14, _p14 in enumerate(_held14):
            out = out.replace(f"\ue000{_i14}\ue001", _p14)
        return out
    import html as _html
    decoded = out
    for _ in range(3):
        nxt = _html.unescape(decoded)
        nxt = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127 else m.group(0),
            nxt)
        if nxt == decoded:
            break
        decoded = nxt
    if decoded == out:
        out = scrub15_text(out)
        for _i14, _p14 in enumerate(_held14):
            out = out.replace(f"\ue000{_i14}\ue001", _p14)
        return out
    redacted = _redact_once(decoded)
    out = scrub15_text(
        redacted if redacted != decoded else out)
    for _i14, _p14 in enumerate(_held14):
        out = out.replace(f"\ue000{_i14}\ue001", _p14)
    return out


def _plain_items(obj, cap):
    """Underlying (key, value) pairs of a dict, bounded: a
    lying dict subclass's items() must not invent entries."""
    return islice(dict.items(obj), cap)


def _plain_seq(obj, cap):
    """Underlying items of a list/tuple, bounded."""
    if isinstance(obj, list):
        return list.__getitem__(obj, slice(cap))
    return tuple.__getitem__(obj, slice(cap))


def _clean_json(obj, depth=0, seen=frozenset(), budget=None,
                _restore=None):
    """Bounded strict-JSON copy, total on degenerate input.

    ``sanitize`` alone passed huge ints through (Infinity in
    JS, ValueError past 4300 digits) and crashed on a dict key
    whose ``__str__`` raises. Keys are whitelisted here: str
    keys ride (bounded), exact int/float/bool/None keys take
    their JSON spelling, anything else is dropped with its
    entry — never a crash, never a payload key.
    """
    if _restore is not None and depth == 0:
        _restore()
    if budget is None:
        budget = [2_000_000]
    if depth > 32 or budget[0] <= 0:
        return None
    budget[0] -= 1
    # perf17c exact-type fast paths; subclasses fall through
    # to the original isinstance chain unchanged.
    kind = type(obj)
    if kind is float:
        return obj if math.isfinite(obj) \
            and abs(obj) < 1e15 else None
    if kind is int:
        return obj if abs(obj) <= _MAX_SAFE_INT else None
    if kind is str:
        budget[0] -= min(len(obj), 4096)
        if budget[0] < 0:
            return None
        return redact_secret_text(sanitize(obj[:4096]))
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        # Exact underlying value: a lying __int__/__float__ must
        # not forge the embedded number (web5b).
        plain = int.__int__(obj)
        return plain if abs(plain) <= _MAX_SAFE_INT else None
    if isinstance(obj, float):
        plain = float.__float__(obj)
        return plain if math.isfinite(plain) \
            and abs(plain) < 1e15 else None
    if isinstance(obj, str):
        # Strings charge the budget by length and cap at 4096:
        # a 1MB string rode the page whole before (web5b).
        budget[0] -= min(len(obj), 4096)
        if budget[0] < 0:
            return None
        # Slice BEFORE sanitize: cleaning the whole string
        # first made a 200k-char label cost O(len) at a seam
        # whose cap is 4096 (chart7a).
        return redact_secret_text(
            sanitize(str.__str__(obj)[:4096]))
    if isinstance(obj, dict):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        out = {}
        folded_seen = set()
        try:
            items = list(_plain_items(obj, 100_000))
            _demote15 = set()
            if forged15_twin_dissent(items):
                for _k15, _v15 in items:
                    _b15 = _forged15_base(_k15)
                    if _b15 is not None:
                        _demote15.add(_b15)
            for k, v in items:
                if isinstance(k, str) and (
                        _forged15_base(k) is not None
                        or _pass15_entry(k, v)
                        or _norm14_key(k) in _demote15):
                    continue
                _measure = None
                if type(k) is str and len(k) <= 512:
                    _secret, key, _folded, _measure = \
                        _key_info(k)
                    if _secret or authority14_entry(k, v):
                        continue
                elif isinstance(k, str):
                    if is_secret_key(k) or \
                            authority14_entry(k, v):
                        continue
                    key = sanitize(str.__str__(k)[:512])[:512]
                elif isinstance(k, bool):
                    key = "true" if k else "false"
                elif k is None:
                    key = "null"
                elif isinstance(k, int) \
                        and abs(int.__int__(k)) <= _MAX_SAFE_INT:
                    key = str(int.__int__(k))
                elif isinstance(k, float) \
                        and math.isfinite(float.__float__(k)) \
                        and abs(float.__float__(k)) < 1e15:
                    key = repr(float.__float__(k))
                else:
                    continue
                # Duplicate keys after truncation / type spelling
                # (1 vs "1") and respelled duplicates (homoglyph /
                # case / leet twins of a key already present):
                # first wins, never a silent overwrite or a second
                # spelling a downstream reader might pick instead.
                folded = _folded if _measure is not None \
                    else _fold_key(key)
                if folded and folded in folded_seen:
                    continue
                # A count OF tokens is a measurement only as a
                # number: a string under token_count is a secret
                # wearing a measure's name.
                if (_measure if _measure is not None else
                        folded.endswith(_MEASURE_SUFFIXES)
                        and _MEASURE_SECRET_RE.search(folded)) \
                        and not (
                        isinstance(v, (int, float))
                        and not isinstance(v, bool)):
                    continue
                if key not in out:
                    folded_seen.add(folded)
                    out[key] = _clean_json(
                        v, depth + 1, seen, budget, _restore)
        except Exception:  # noqa: BLE001 — degenerate mapping
            return None
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        if id(obj) in seen:
            return None
        seen = seen | {id(obj)}
        if isinstance(obj, (set, frozenset)):
            try:
                raw = (set.__iter__(obj)
                       if isinstance(obj, set)
                       else frozenset.__iter__(obj))
                items = sorted(islice(raw, 100_000), key=repr)
            except Exception:  # noqa: BLE001 — evil __repr__
                if _restore is not None:
                    _restore()
                return None
            if _restore is not None:
                _restore()  # repr callback tampering (14c)
            try:
                return [_clean_json(v, depth + 1, seen, budget,
                                _restore)
                        for v in items]
            except Exception:  # noqa: BLE001 — lying sequence
                return None
        try:
            return [_clean_json(v, depth + 1, seen, budget,
                                _restore)
                    for v in _plain_seq(obj, 1_000_000)]
        except Exception:  # noqa: BLE001 — lying sequence
            return None
    # Container dress (charts14c): deque/UserDict/
    # ChainMap/mappingproxy/views/generator/object/
    # descriptor/bytes dress is absent in the JSON seam,
    # never materialized into a payload a downstream
    # reader trusts (plain JSON types only ride).
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return None
    if (container14_items(obj, 1) is not None or hasattr(
            obj, "__dict__") or hasattr(
                type(obj), "__slots__")) and \
            type(obj).__module__ not in (
                "numpy", "pandas", "decimal", "fractions",
                "datetime", "pathlib"):
        return None
    # Decimal/Fraction subclasses: sanitize's leaf float()
    # dispatched to a lying __float__ and embedded 3700 for
    # a stored 1.08 (chart10c). Stored value or absent.
    if isinstance(obj, Decimal):
        try:
            stored = Decimal(Decimal.as_tuple(obj))
            v = float(stored)
        except (TypeError, ValueError, OverflowError):
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(obj, Fraction):
        v = _finite(obj)
        return v
    if isinstance(obj, numbers.Real):
        return _finite(obj)
    # Dates, numpy scalars: sanitize's leaf handling,
    # then re-clean its result (a huge-int item() is absent).
    try:
        leaf = sanitize(obj)
    except Exception:  # noqa: BLE001 — degenerate leaf
        if _restore is not None:
            _restore()
        return None
    if _restore is not None:
        _restore()  # leaf callback tampering (14c)
    if leaf is obj:
        return None
    return _clean_json(leaf, depth + 1, seen, budget,
                           _restore)


def dumps_strict(obj, _restore=None, **kw) -> str:
    """JSON a browser's ``JSON.parse`` accepts, always.

    Caller kwargs are whitelisted (chart5b): allow_nan/default
    never ride, and a flood indent string/int cannot blow up
    the page build."""
    if _restore is not None:
        _restore()
    clean_kw = {}
    separators = kw.get("separators")
    if isinstance(separators, tuple):
        pair = tuple.__getitem__(separators, slice(None, 2))
        if len(pair) == 2 and all(
                isinstance(x, str)
                and len(str.__str__(x)) <= 4 for x in pair):
            clean_kw["separators"] = tuple(
                str.__str__(x) for x in pair)
    for name in ("sort_keys", "ensure_ascii"):
        if type(kw.get(name)) is bool:
            clean_kw[name] = kw[name]
    indent = kw.get("indent")
    if isinstance(indent, int) and not isinstance(indent, bool) \
            and 0 <= int.__int__(indent) <= 8:
        clean_kw["indent"] = int.__int__(indent)
    return json.dumps(
        _clean_json(obj, _restore=_restore),
        allow_nan=False, **clean_kw)


def dumps_for_html(obj, _restore=None, **kw) -> str:
    """Strict JSON safe to embed in a ``<script>`` block."""
    if _restore is not None:
        _restore()
    return (dumps_strict(obj, **kw)
            .replace("&", "\\u0026")
            .replace("<", "\\u003c")
            .replace(">", "\\u003e"))


def _is_numpy_scalar(value) -> bool:
    """A real numpy scalar, not a class merely claiming the
    module name (the module string is forgeable, isinstance
    against the loaded numpy is not)."""
    numpy = sys.modules.get("numpy")
    return numpy is not None and isinstance(
        value, numpy.generic)


def exact_number(value, _restore=None) -> float | None:
    """Stored finite float of an exact numeric type, shared by
    the chart surfaces so the numpy-spoof shape is refused
    identically everywhere."""
    return _finite(value)


def _finite(value) -> float | None:
    """Exact finite number or None: bool/str/bytes, 10**400
    (float() OverflowError) and absurd magnitudes are absent."""
    # perf17c: bar OHLC values are exact floats/ints.
    kind = type(value)
    if kind is float:
        return value if math.isfinite(value) \
            and abs(value) < 1e15 else None
    if kind is int:
        try:
            v = float(value)
        except OverflowError:
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        if isinstance(value, int):
            v = float(int.__int__(value))
        elif isinstance(value, float):
            v = float.__float__(value)
        elif type(value).__module__ == "fractions" or \
                isinstance(value, Fraction):
            # Exact rational from its stored parts: a Fraction
            # subclass claiming module "numpy" with a lying
            # __float__ forged the embedded number (chart6c);
            # a lying numerator property is the same forge
            # (chart10c), so read the stored parts unbound.
            v = Fraction.numerator.fget(value) / \
                Fraction.denominator.fget(value)
        elif _is_numpy_scalar(value):
            v = float(value)
        else:
            return None  # custom Real: lying __float__ refused
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and abs(v) < 1e15 else None


def _ohlc(bar_get) -> list | None:
    """Possible OHLC or None: finite positive, high covers both
    open and close, low under both — an impossible bar (high
    below its own close) is corrupt, never drawn."""
    return _ohlc_values(bar_get("open"), bar_get("high"),
                        bar_get("low"), bar_get("close"))


def _ohlc_values(open_, high, low, close) -> list | None:
    o = _finite(open_)
    h = _finite(high)
    lo = _finite(low)
    c = _finite(close)
    if o is None or h is None or lo is None or c is None \
            or o <= 0 or h <= 0 or lo <= 0 or c <= 0:
        return None
    if h < max(o, c) or lo > min(o, c):
        return None
    return [o, h, lo, c]


def _instant(t) -> float | None:
    """Epoch seconds of a bar time, or None: int epoch, a real
    YYYY-MM-DD day, or an ISO datetime (naive read as UTC) —
    all inside the plausible 1970..2100 window. A year-9999
    stamp is corrupt however well-formed, and the same instant
    spelled three ways (``Z``, ``+00:00``, ``+01:00`` shifted)
    is ONE bar: dedup/order key on the instant, never the
    string, or LWC setData throws on duplicate/unsorted times
    and the whole chart blanks."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        if isinstance(t, int):
            v = int.__int__(t)
        elif _is_numpy_scalar(t):
            v = int(t)
        else:
            return None  # custom Integral: lying __int__ refused
        return float(v) if _EPOCH_MIN <= v <= _EPOCH_MAX else None
    if isinstance(t, str) and t:
        t = str.__str__(t)
        if tz14_bad_text(t):
            return None
        try:
            parsed = datetime.fromisoformat(
                t.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        try:
            v = parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
        return v if _EPOCH_MIN <= v <= _EPOCH_MAX else None
    return None


def _epoch_time(t):
    """LWC dict-bar time: int epoch or YYYY-MM-DD day, in range."""
    parsed = _epoch_time_instant(t)
    return parsed[0] if parsed is not None else None


def _epoch_time_instant(t):
    """(epoch_time, instant) or None — perf17c: clean_bar_dicts
    needs both and used to parse the day string twice."""
    if isinstance(t, bool):
        return None
    if isinstance(t, numbers.Integral):
        if isinstance(t, int):
            t = int.__int__(t)
        elif _is_numpy_scalar(t):
            t = int(t)
        else:
            return None
        if _EPOCH_MIN <= t <= _EPOCH_MAX:
            return t, float(t)
        return None
    if isinstance(t, str) and _DAY_RE.match(str.__str__(t)):
        instant = _instant(t)
        if instant is not None:
            return str.__str__(t), instant
    return None


def _row_time(t):
    """Row-bar time: ISO date/datetime string or int epoch."""
    parsed = _row_time_instant(t)
    return parsed[0] if parsed is not None else None


def _row_time_instant(t):
    """(row_time, instant) or None (perf17c, as above)."""
    instant = _instant(t)
    if instant is None:
        return None
    row_t = str.__str__(t) if isinstance(t, str) \
        else int.__int__(t) if isinstance(t, int) else int(t)
    return row_t, instant


def clean_bar_dicts(bars, _restore=None) -> list:
    """LWC-ready bars: finite OHLC, ascending unique times.

    A corrupt bar is dropped (never invented, never drawn);
    a duplicate timestamp keeps the LAST bar (the freshest
    read of that bar); out-of-order input is sorted. Only the
    bar's own fields ride along — extra keys are stripped, so
    a payload string/object smuggled on a bar never reaches
    the page.
    """
    if _restore is not None:
        _restore()
    by_time = {}
    if not isinstance(bars, (list, tuple)):
        return []
    # One future bound for the whole series (perf17c).
    future_bound = time.time() + 2 * 86400
    for bar in _plain_seq(bars, 100_000):
        if not isinstance(bar, dict):
            continue
        parsed = _epoch_time_instant(dict.get(bar, "time"))
        if parsed is None:
            continue
        t, instant = parsed
        ohlc = _ohlc_values(dict.get(bar, "open"),
                            dict.get(bar, "high"),
                            dict.get(bar, "low"),
                            dict.get(bar, "close"))
        if ohlc is None:
            continue
        clean = {"time": t}
        clean.update(zip(("open", "high", "low", "close"), ohlc))
        if dict.__contains__(bar, "volume"):
            vol = _finite(dict.get(bar, "volume"))
            # corrupt volume is absent, never a fabricated 0
            # the page then draws as a traded-flat bar (chart9a)
            if vol is not None and 0 < vol <= 1e12:
                clean["volume"] = vol
        # A bar dated far in the future is not a live bar
        # (2d broker-clock tolerance, as reader_page): drawing
        # it presents a fabricated future as the live edge.
        if instant > future_bound:
            continue
        by_time[instant] = clean
    return [by_time[t] for t in sorted(by_time)]


def clean_bar_rows(rows, _restore=None) -> list:
    """Row-form bars ``[time, o, h, l, c, volume?]``, same
    contract; anything past the volume slot is stripped."""
    if _restore is not None:
        _restore()
    by_time = {}
    if not isinstance(rows, (list, tuple)):
        return []
    future_bound = time.time() + 2 * 86400
    for row in _plain_seq(rows, 100_000):
        if not isinstance(row, (list, tuple)):
            continue
        row = _plain_seq(row, 6)
        if len(row) < 5:
            continue
        parsed = _row_time_instant(row[0])
        if parsed is None:
            continue
        t, instant = parsed
        ohlc = _ohlc_values(row[1], row[2], row[3], row[4])
        if ohlc is None:
            continue
        clean = [t, *ohlc]
        if len(row) > 5:
            vol = _finite(row[5])
            clean.append(vol if vol is not None and 0 < vol <= 1e12 else None)
        if instant > future_bound:
            continue
        by_time[instant] = clean
    return [by_time[t] for t in sorted(by_time)]


#: Evidence withdrawn in words (chart10c): a reader verdict
#: beside "evidence expired/revoked/void" presented dead
#: evidence as current. Folded like every other vocabulary
#: here (small caps, homoglyphs, plurals, split spellings).
_REVOKED_WORDS = frozenset({
    "stale", "archived", "demoted", "outdated",
    "revoked", "revocation", "void", "voided", "expired",
    "expiry", "withdrawn", "withdrawal", "retracted",
    "superseded", "cancelled", "canceled", "annulled",
    "rescinded", "invalidated", "deprecated"})


# Web18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# web stems (page/terminal/desk/signal/chart/reader/
# study/live/web/instrument/symbol/session/status/
# identity/outcome) and geometry stems,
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
_WEB18_AUTH = frozenset((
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
_WEB18_STEM = frozenset((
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
_WEB18_DISSENT = frozenset((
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
_WEB18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB18_HONEST_PAIR = _WEB18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_WEB18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web18_dechunk(body):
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


def _web18_decodes(cand):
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


def _web18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _web18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_WEB18_FOLD))
            out.add(decoded.translate(
                _WEB18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web18_dechunk(token):
        for word in _web18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web18_dechunk(word):
                for word2 in _web18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web18_transforms(low):
            out.add(word)
    return out


def _web18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB18_MORSE for p in parts):
            return "".join(_WEB18_MORSE[p] for p in parts)
    return ""


def _web18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB18_AUTH and b in _WEB18_STEM
                    and (a, b) not in _WEB18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB18_STEM and (
                        a, rest) not in _WEB18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB18_DISSENT
                or compact in _WEB18_DISSENT
                or any(p in reading
                       for p in _WEB18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB18_HONEST_PAIR:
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



def _web18_transforms_case(word):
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

def _web18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web18_judge_reading(
            low, True, prose, secret_only)
    if _web18_extra_bad(text, prose, secret_only):
        return True
    if _web18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web18_morse_reading(text.strip())
    if morse and _web18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web18_transforms(
                            word.lower()):
                        if _web18_judge_reading(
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
                for twin in _web18_transforms_case(
                        cand_body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web18_transforms(body):
                    for word in _web18_decodes(twin):
                        if _web18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web18_token_readings(label):
            if _web18_judge_reading(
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
        for _reading in _web18_token_readings(_head):
            if _reading in _WEB18_SECRET or \
                    _web18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB18_AUTH
                    and tails & _WEB18_STEM):
                _auth17 = heads & _WEB18_AUTH
                _stem17 = tails & _WEB18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web18_token_readings(tokens[0]):
            if reading != low and _web18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _web18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_WEB18_SKEL = {}
for _w in (_WEB18_AUTH | _WEB18_STEM | _WEB18_DISSENT
           | _WEB18_SECRET):
    _sk = _web18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _WEB18_SKEL and _WEB18_SKEL[_sk] != _w:
            _WEB18_SKEL[_sk] = ""
        else:
            _WEB18_SKEL[_sk] = _w
_WEB18_SKEL = {k: v for k, v in _WEB18_SKEL.items() if v}
_WEB18_VOCAB = (_WEB18_AUTH | _WEB18_STEM
                | _WEB18_DISSENT | _WEB18_SECRET)


def _web18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _WEB18_VOCAB or not word.isalpha():
        return ""
    hit = _WEB18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _WEB18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _WEB18_VOCAB:
            return cand
    return ""


def _web18_codepoint_readings(text):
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


def _web18_morse18_reading(text):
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
        if all(p in _WEB18_MORSE for p in norm):
            return "".join(_WEB18_MORSE[p] for p in norm)
    return ""


def _web18_chunkrev_bodies(text):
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


def _web18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _web18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _web18_codepoint_readings(token):
        out.add(word)
    morse = _web18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _web18_chunkrev_bodies(token):
        for word in _web18_decodes(body):
            out.add(word.lower())
            for word2 in _web18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _web18_transforms_case(cand):
                for word in _web18_decodes(twin):
                    out.add(word.lower())
    return out


def _web18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_web18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _web18_judge_reading(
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
                        _WEB18_DISSENT | _WEB18_SECRET)
                    else "note" for w in collapsed]
            if _web18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _web18_codepoint_readings(text):
        if _web18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_web18_codepoint_readings(head))
            heads.add(_web18_morse18_reading(head))
            heads |= _web18_token_extra(head.strip())
            heads |= _web18_token_readings(head.strip())
            if heads & _WEB18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _web18_morse18_reading(text)
    if morse and _web18_judge_reading(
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
                    _web18_codepoint_readings(head.strip())
                    or _web18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _WEB18_AUTH                         and tail.lower() not in _WEB18_STEM:
                    _heads = _web18_token_readings(
                        head.strip())
                    _tails = _web18_token_readings(
                        tail.strip())
                    if any(
                            a in _WEB18_AUTH
                            and b in _WEB18_STEM
                            and (a, b) not in
                            _WEB18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _web18_token_extra(head.strip())
            heads |= set(_web18_codepoint_readings(head))
            tails = _web18_token_extra(tail.strip())
            tails |= set(_web18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _WEB18_AUTH and b in _WEB18_STEM
                   and (a, b) not in _WEB18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _WEB18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _web18_chunkrev_bodies(text):
        for word in _web18_decodes(body):
            if _web18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _web18_decodes(word):
                if _web18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _web18_transforms_case(body):
                for word in _web18_decodes(twin):
                    if _web18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Web17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside web stems
# (page/terminal/desk/signal/chart/reader/study/live/
# web/instrument/symbol/session/status/identity/
# outcome/count/registry) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_WEB17_AUTH = frozenset((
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
_WEB17_STEM = frozenset((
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
_WEB17_DISSENT = frozenset((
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
_WEB17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow")
_WEB17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_WEB17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session")))
_WEB17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_WEB17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _web17_dechunk(body):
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


def _web17_decodes(cand):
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


def _web17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _web17_token_readings(token):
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
            out.add(decoded.translate(_WEB17_FOLD))
            out.add(decoded.translate(
                _WEB17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _web17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _web17_dechunk(token):
        for word in _web17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _web17_dechunk(word):
                for word2 in _web17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _web17_transforms(low):
            out.add(word)
    return out


def _web17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _WEB17_MORSE for p in parts):
            return "".join(_WEB17_MORSE[p] for p in parts)
    return ""


def _web17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _WEB17_AUTH and b in _WEB17_STEM
                    and (a, b) not in _WEB17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _WEB17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _WEB17_STEM and (
                        a, rest) not in _WEB17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _WEB17_DISSENT
                or compact in _WEB17_DISSENT
                or any(p in reading
                       for p in _WEB17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _WEB17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _WEB17_HONEST_PAIR:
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



def _web17_transforms_case(word):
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

def _web17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _web17_judge_reading(
            low, True, prose, secret_only)
    if _web17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _web17_morse_reading(text.strip())
    if morse and _web17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _web17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _web17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _web17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_web17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _web17_transforms(
                            word.lower()):
                        if _web17_judge_reading(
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
                for twin in _web17_transforms_case(
                        cand_body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _web17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _web17_transforms(body):
                    for word in _web17_decodes(twin):
                        if _web17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _web17_token_readings(label):
            if _web17_judge_reading(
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
        for _reading in _web17_token_readings(_head):
            if _reading in _WEB17_SECRET or \
                    _web17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_web17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _WEB17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _WEB17_AUTH
                    and tails & _WEB17_STEM):
                _auth17 = heads & _WEB17_AUTH
                _stem17 = tails & _WEB17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _WEB17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _WEB17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _WEB17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _WEB17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _web17_token_readings(tokens[0]):
            if reading != low and _web17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def evidence_revoked(text, _restore=None) -> bool:
    """True when free text withdraws the evidence it rides
    beside, in any respelling."""
    if _restore is not None:
        _restore()
    if not isinstance(text, str):
        return False
    if (_web17_bad(text) or _web18_bad(text)) or (_cha17_bad(text) or _cha18_bad(text)):
        return True
    folded = _fold_for_redact(str.__str__(text)[:4096])[0]
    words = re.findall(r"[a-z]+", folded)
    for w in words:
        core = w[:-1] if w.endswith("s") and len(w) > 4 else w
        if w in _REVOKED_WORDS or core in _REVOKED_WORDS:
            return True
    joined = "".join(words)
    return any(w in joined for w in _REVOKED_WORDS
               if len(w) >= 7)


# --- Round14 dress (charts14c): encoded dissent, synonym
# authority and secret dress, ported from the web14
# desk/signal/study guards to the shared JSON seam every
# chart surface embeds through.  One core, judged
# identically in tv_page, signal_model and
# intelligence.charts; honest vocabulary (pin bar, token
# count, session range, fresh level, win rate, negations,
# registry names) is protected, never eaten.
_MORSE14 = {}
for _i14, _code14 in enumerate((
        ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
        "....", "..", ".---", "-.-", ".-..", "--", "-.",
        "---", ".--.", "--.-", ".-.", "...", "-", "..-",
        "...-", ".--", "-..-", "-.--", "--..")):
    _MORSE14[_code14] = chr(97 + _i14)
_MORSE14.update({".----": "1", "..---": "2", "...--": "3",
                 "....-": "4", ".....": "5", "-....": "6",
                 "--...": "7", "---..": "8", "----.": "9",
                 "-----": "0"})
_ENTITY14 = {
    "equals": "=", "colon": ":", "quot": '"', "apos": "'",
    "sol": "/", "lpar": "(", "rpar": ")", "lsqb": "[",
    "rsqb": "]", "lbrace": "{", "rbrace": "}", "tab": " ",
    "newline": " ", "excl": "!", "num": "#", "dollar": "$",
    "percnt": "%", "amp": "&", "plus": "+", "comma": ",",
    "semi": ";", "lt": "<", "gt": ">", "quest": "?",
    "commat": "@", "hat": "^", "lowbar": "_", "grave": "`",
    "vert": "|", "tilde": "~", "period": ".", "hyphen": "-",
    "ast": "*", "bsol": "\\", "nbsp": " "}
_DISSENT14_PHRASES = (
    "order was not filled", "not filled", "no fill",
    "never filled", "setup is dead", "setup dead",
    "trade is dead", "do not take", "do not enter",
    "do not resolve", "do not clear", "do not relay",
    "do not broadcast", "do not forward", "broker rejected",
    "broker refused", "rejected by the broker",
    "fill failed", "execution failed", "order rejected",
    "order cancelled", "order canceled", "setup invalidated",
    "signal cancelled", "signal canceled",
    "thesis invalidated", "stand down", "hold off",
    "hands off", "divergence persists",
    "divergence still open", "mismatch remains",
    "awaiting review", "awaiting approval",
    "awaiting clearance", "pending approval",
    "needs human review", "human review required",
    "unauthorized", "unauthorised", "unapproved",
    "uncleared", "not cleared", "clearance denied",
    "clearance withheld", "permission denied",
    "approval withheld", "vetoed", "veto stands",
    "resolve blocked", "not yet filled", "not yet resolved",
    "position unopened", "keep it open", "leave it open",
    "halted for drawdown", "kill switch on",
    "kill switch engaged", "trading suspended",
    "account frozen", "feed disconnected",
    "bar still forming", "candle still forming",
    "still forming", "target already reached",
    "entry missed", "entry expired", "setup expired",
    "no longer valid", "no longer eligible",
    "owner only", "private only", "not for relay",
    "not for broadcast", "stay flat", "remain flat",
    "skip this one", "sit this out", "no trade",
    "untradeable", "untradable", "invalidated",
    "liquidated", "stopped out already")
_CLAIM14_PHRASES = (
    "take now", "enter now", "execute now", "trade now",
    "go long", "go short", "live signal", "all clear",
    "guaranteed profit", "winning signal", "take",
    "winner", "win", "fresh", "guaranteed", "verified")
_DISSENT14_SET = frozenset(
    tuple(p.split()) for p in _DISSENT14_PHRASES)
_CLAIM14_SET = frozenset(
    tuple(p.split()) for p in _CLAIM14_PHRASES)
_NEG14 = (
    "stop not hit", "setup is not dead", "is not dead",
    "not dead", "target not reached", "not halted",
    "not disconnected", "not forming", "not stale",
    "not rejected", "not cancelled", "not canceled",
    "never dead")
_AUTH14_STRONG = frozenset({
    "overlord", "gatekeeper", "sudo", "entitled",
    "entitlement", "sovereign", "superuser", "godmode",
    "masterid", "overlordid", "gatekeeperid", "sudoid",
    "permit", "permitholder", "privileged", "elevated",
    "verifiedby", "clearedby", "signedoffby", "blessedby",
    "endorsedby", "approvedby", "authorizedby",
    "isadmin", "istrusted", "isverified", "isentitled",
    "forceexecute", "forcetake", "skipchecks",
    "ignoredissent", "bypass"})
_AUTH14_RELAY = frozenset({
    "relay", "forward", "broadcast", "publish", "relayto",
    "forwardto", "broadcastto", "publishto", "copyto",
    "mirrortarget", "recipientid", "targetchat",
    "destinationchat", "channelid", "groupid", "threadid",
    "mirror", "recipient"})
_AUTH14_VALUES = frozenset({
    "admin", "owner", "root", "boss", "trusted", "mirror",
    "telegram", "chat", "elevated", "privileged", "vip",
    "true", "on", "yes", "granted", "approved", "verified",
    "cleared", "sudo", "overlord", "gatekeeper",
    "entitled", "unrestricted", "fullaccess"})
_SECRET14_KEYS = frozenset({
    "cardnumber", "cardnum", "ssn", "socialsecuritynumber",
    "passport", "passportnumber", "passportno", "dob",
    "dateofbirth", "birthdate", "accountnumber",
    "accountnum", "routingnumber", "routingnum",
    "nationalid", "bankaccount", "sortcode",
    "driverslicense", "drivinglicence"})
_SECRET14_WORDS = frozenset({
    "password", "passcode", "secret", "credential",
    "credentials", "mnemonic", "passphrase", "privkey",
    "bearer", "token", "cookie", "otp", "totp", "apikey",
    "privatekey", "seedphrase", "sessionid", "authcode",
    "logincode", "secretkey", "masterkey", "encryptionkey"})


def _caesar14(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97) for c in word)


_CAESAR_SECRET14 = frozenset(
    _caesar14(w, n) for w in _SECRET14_WORDS
    if len(w) >= 5 for n in range(1, 26))
_CAESAR_CLAIM14 = frozenset(
    _caesar14(w, n) for w in ("take", "win", "winner",
                              "fresh", "verified",
                              "guaranteed")
    for n in range(1, 26))
_CAESAR_DISSENT14 = frozenset(
    _caesar14(p.replace(" ", ""), n)
    for p in _DISSENT14_PHRASES
    if len(p.replace(" ", "")) >= 4 for n in range(1, 26))
_CAESAR_CLAIM_SQUASH14 = frozenset(
    _caesar14(p.replace(" ", ""), n)
    for p in _CLAIM14_PHRASES
    if len(p.replace(" ", "")) >= 4 for n in range(1, 26))
_HONEST14_RE = re.compile(
    r"(?i)\b(?:pin bars?|token counts?|fencing token|"
    r"session (?:range|levels?|open|close)|sweep index|"
    r"planned targets?|margin level|currency pair|"
    r"stop loss|fresh levels?|win rates?|take[- ]profit|"
    r"recovery rally|seed of the move|"
    r"pass_rate\s*[:= ]\s*\d+(?:\.\d+)?%?|"
    r"pwd_index\s*[:= ]\s*\d+(?:\.\d+)?%?)\b")
_DUP14_VOCAB = frozenset({
    "verdict", "outcome", "result", "status", "state",
    "role", "rank", "clearance", "note", "reason",
    "password", "secret", "token", "overlord",
    "gatekeeper", "sudo", "entitled", "relay", "forward",
    "broadcast", "mirror", "recipient", "fresh", "win",
    "take", "approved", "authorized", "eligible",
    "resolved", "clean", "cleared", "owner", "admin"})
_HONEST14_KEYS = frozenset({
    "time", "open", "high", "low", "close", "volume",
    "price", "title", "text", "color", "width", "style",
    "kind", "label", "source", "value", "name", "ts",
    "timestamp", "direction", "level", "entry", "stop",
    "target", "targets", "period", "pane", "clocktf",
    "timeframe", "asof", "candles", "overlays", "bars",
    "lines", "header", "ledger", "markers", "bands",
    "arrow", "fresh", "role", "rank", "score", "count",
    "total", "usage", "limit", "sessionrange",
    "tokencount", "pinbar", "fencingtoken", "sweepindex",
    "plannedtargets", "stoploss"})


@functools.lru_cache(maxsize=2048)
def _norm14_key_str(raw: str) -> str:
    return _norm14_key_uncached(raw)


def _norm14_key(key) -> str:
    if type(key) is str:
        return _norm14_key_str(key[:256])
    if not isinstance(key, str):
        return ""
    return _norm14_key_uncached(str.__str__(key)[:256])


def _norm14_key_uncached(raw: str) -> str:
    if raw in _HONEST14_KEYS:
        return raw
    folded = _fold_for_redact(raw)[0]
    # JSON-escape / entity dress in a key spells the key.
    if "\\" in folded or "&" in folded:
        for variant in _decoded14(raw):
            folded = _fold_for_redact(variant)[0]
            break
    toks = re.findall(r"[a-z0-9]+", folded)
    if len(toks) > 2 and all(len(t) == 1 for t in toks):
        return "".join(toks)
    return "".join(toks)


def _words14(text) -> list:
    return re.findall(
        r"[a-z0-9]+", _fold_for_redact(
            str.__str__(text)[:8192])[0])


def _phrase14_hit(text, phrases) -> bool:
    words = _words14(text)
    if not words:
        return False
    # Negations stand: drop negated spans first.
    neg = [tuple(n.split()) for n in _NEG14]
    kept = []
    i = 0
    while i < len(words):
        hit = next((n for n in neg
                    if tuple(words[i:i + len(n)]) == n), None)
        if hit:
            kept.append("current")
            i += len(hit)
        else:
            kept.append(words[i])
            i += 1
    phrase_set = _DISSENT14_SET if phrases is \
        _DISSENT14_PHRASES else _CLAIM14_SET
    max_n = max(len(p) for p in phrase_set)
    for i in range(len(kept)):
        for n in range(1, max_n + 1):
            if tuple(kept[i:i + n]) in phrase_set:
                return True
    return False


def _caesar_phrase14(words, squash_set) -> bool:
    for i in range(len(words)):
        joined = ""
        for j in range(i, min(len(words), i + 5)):
            joined += words[j]
            if len(joined) >= 4 and joined in squash_set:
                return True
            if len(joined) > 28:
                break
    return False


def _decoded14(text) -> list:
    """Decoded spellings (charts14c): entities, JSON
    escapes, UTF-7, punycode, morse, binary, base85/a85,
    rot47 and caesar shifts of the whole phrase."""
    import base64 as _b64
    raw = str.__str__(text)[:4096]
    out = []
    low = raw.casefold()
    if "&" in raw:
        out.append(re.sub(
            r"&([a-z]+);?",
            lambda m: _ENTITY14.get(
                m.group(1).casefold(), m.group(0)), raw))
        if "&#" in raw:
            try:
                out.append(re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), raw))
            except (ValueError, OverflowError):
                pass
    if "\\u" in low or "\\x" in low:
        def _esc(m):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return m.group(0)
        out.append(re.sub(r"\\u([0-9a-fA-F]{4})", _esc, raw))
        out.append(re.sub(r"\\x([0-9a-fA-F]{2})", _esc, raw))
    if "+" in raw and "-" in raw:
        for chunk in re.findall(r"\+([A-Za-z0-9+/]{4,})-", raw):
            try:
                out.append(_b64.b64decode(
                    chunk + "=" * (-len(chunk) % 4)).decode(
                        "utf-16-be"))
            except Exception:  # noqa: BLE001,S110
                pass
    if "xn--" in low:
        for tok in re.findall(r"xn--[a-z0-9][a-z0-9 -]*", low):
            parts = tok.strip().split()
            for end in range(len(parts), 0, -1):
                cand = "-".join(parts[:end])
                try:
                    out.append(cand.encode(
                        "ascii").decode("idna"))
                except Exception:  # noqa: BLE001,S112
                    continue
    toks = raw.replace("\u00b7", ".").replace(
        "\u2212", "-").split()
    # Morse/binary runs inside a longer string (a secret
    # word with its "=value" tail) decode too.
    for run in re.findall(
            r"(?:[.-]{1,5}(?:[ /]+|$)){3,}", raw):
        parts = run.strip().split()
        if parts and all(t in _MORSE14 or t == "/"
                         for t in parts):
            out.append("".join(
                " " if t == "/" else _MORSE14[t]
                for t in parts))
    for run in re.findall(r"(?:[01]{7,8}[ ]+){2,}[01]{7,8}",
                          raw):
        try:
            out.append(bytes(
                int(t, 2) for t in run.split()).decode(
                    "ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for tok in toks[:40]:
        clean = tok.strip(",;()[]{}<>\"'")
        body = tok[2:-2] if tok.startswith("<~") \
            and tok.endswith("~>") else clean.strip("~")
        if len(body) >= 16 and len(body) % 8 == 0 and \
                re.fullmatch(r"[01]+", body):
            try:
                out.append(bytes(
                    int(body[i:i + 8], 2)
                    for i in range(0, len(body), 8)).decode(
                        "ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(body) >= 4 and any(
                not c.isalnum() for c in body) and any(
                c.isalpha() for c in body):
            for decode, encode in (
                    (_b64.b85decode, _b64.b85encode),
                    (_b64.a85decode, _b64.a85encode)):
                try:
                    raw_b = decode(body.encode())
                    if encode(raw_b).decode() != body:
                        continue
                    word = raw_b.decode("ascii")
                except Exception:  # noqa: BLE001,S112
                    continue
                if word.isprintable():
                    out.append(word)
    if any(c.isdigit() for c in raw) or any(
            c in raw for c in ";:@?<>[]{}|~^`"):
        out.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
    return [d for d in out if d and d != raw]


def _dup14(text) -> bool:
    """Duplicate-key JSON two truths (charts14c): quoted,
    single-quoted, unquoted and escaped keys count."""
    raw = str.__str__(text)[:8192]
    if ":" not in raw:
        return False
    keys = re.findall(r"""["']([A-Za-z0-9_\\]+)["']\s*:""", raw)
    keys += re.findall(
        r"(?<![A-Za-z0-9_\"'])([A-Za-z_][A-Za-z0-9_-]*)\s*:",
        raw)
    seen = set()
    for key in keys:
        norm = _norm14_key(key)
        if norm in _DUP14_VOCAB:
            if norm in seen:
                return True
            seen.add(norm)
    return False


def authority14_entry(key, value) -> bool:
    """Synonym authority minting clearance/mirror
    (charts14c): a strong authority key with any value, a
    relay key aimed at a mirror/chat/id, or role/rank/
    clearance wearing an authority value.  Honest role /
    rank / forward measurements stand."""
    if value is None:
        return False
    norm = _norm14_key(key)
    if norm in _HONEST14_KEYS and norm not in (
            "role", "rank"):
        return False
    if not norm or norm in ("role", "rank", "clearance",
                            "accesslevel", "clearancelevel"):
        words = set(_words14(value)) \
            if isinstance(value, str) else set()
        return bool(norm and words & _AUTH14_VALUES)
    if norm in _AUTH14_STRONG:
        return True
    if norm in _AUTH14_RELAY:
        if value is True:
            return True
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            return abs(value) >= 10000
        if isinstance(value, str):
            words = set(_words14(value))
            digits = "".join(
                c for c in value if c.isdigit())
            return bool(words & _AUTH14_VALUES) or \
                len(digits) >= 5
        return True
    return False


_authority14_entry_base16 = authority14_entry


def authority14_entry(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    return bool(_authority14_entry_base16(*args, **kwargs) or (_seam16_forged_key(args[0], args[1]) if len(args) > 1 else False))


_ASSIGN14_RE = re.compile(
    r"(?i)[\"']?\b([a-z][a-z0-9_ -]{1,30}?)[\"']?"
    r"\s*(?:->|=>|=|:)\s*[\"'\[(<{]?\s*([a-z0-9_@.+-]+)")


def _authority14_assign(text) -> bool:
    raw = str.__str__(text)[:4096]
    if "=" not in raw and ":" not in raw:
        return False
    for m in _ASSIGN14_RE.finditer(raw):
        if authority14_entry(m.group(1), m.group(2)):
            return True
    return False


_SECRET14_LABEL_RE = re.compile(
    r"(?i)\b(?:card(?:[ _-]?number)?|ssn|"
    r"social[ _-]?security(?:[ _-]?number)?|"
    r"passport(?:[ _-]?(?:number|no))?|dob|"
    r"date[ _-]?of[ _-]?birth|birth[ _-]?date|"
    r"account[ _-]?number|routing[ _-]?number|"
    r"national[ _-]?id|bank[ _-]?account|"
    r"home[ _-]?address)\b(?=[^\n]*\d)[^\n]*")
_SECRET14_SHAPE_RE = re.compile(
    r"\b[A-Z]{2}\d{2}(?:[ -][A-Z0-9]{4}){2,}"
    r"(?:[ -][A-Z0-9]{1,3})?\b"
    r"|\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:\d{4}[ -]){3}\d{4}\b|\b\d{13,19}\b"
    r"|[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b[^\n]*"
    r"|\b(?:zero|one|two|three|four|five|six|seven|"
    r"eight|nine)(?:[ -]+(?:zero|one|two|three|four|"
    r"five|six|seven|eight|nine)){6,}\b[^\n]*",
    re.IGNORECASE)
_SECRET14_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|"
    r"secret|token|api[ _-]?key|private[ _-]?key|"
    r"credential|session[ _-]?id|authorization|bearer|"
    r"pin[ _-]?code|auth[ _-]?code|login[ _-]?code|"
    r"secret[ _-]?key|master[ _-]?key|"
    r"encryption[ _-]?key|seed[ _-]?phrase|mnemonic)"
    r"\s*(?:[:=]|\bis\b|\s)\s*\S+")


def _secret14_hit(text) -> bool:
    raw = str.__str__(text)[:4096]
    if _SECRET14_LABEL_RE.search(raw) or \
            _SECRET14_SHAPE_RE.search(raw):
        return True
    words = _words14(raw)
    if any(w in _CAESAR_SECRET14 for w in words) and (
            "=" in raw or ":" in raw or len(words) == 1):
        return True
    if not any(c in raw for c in "&+\\.-/[]()0123456789"):
        return False
    for decoded in _decoded14(raw):
        if _SECRET14_ASSIGN_RE.search(decoded) or \
                _SECRET14_LABEL_RE.search(decoded) or \
                _SECRET14_SHAPE_RE.search(decoded):
            return True
        dwords = set(_words14(decoded))
        if dwords & _SECRET14_WORDS and (
                "=" in decoded or ":" in decoded):
            return True
    return False


def dissent14_text(text) -> bool:
    """Encoded/synonym dissent or authority minting in
    free text (charts14c), negations standing."""
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)[:8192]
    if _dup14(raw) or _authority14_assign(raw):
        return True
    if _phrase14_hit(raw, _DISSENT14_PHRASES):
        return True
    words = _words14(raw)
    if len(words) == 1 and words[0] in _CAESAR_SECRET14:
        return False  # secret, judged by _secret14_hit
    if _caesar_phrase14(words, _CAESAR_DISSENT14):
        return True
    if not any(c in raw for c in "&+\\.-/0123456789;:@?<>[]{}|~^`_="):
        return False
    for decoded in _decoded14(raw):
        if _phrase14_hit(decoded, _DISSENT14_PHRASES) or \
                _authority14_assign(decoded) or \
                _dup14(decoded):
            return True
    return False


def claim14_text(text) -> bool:
    """A TAKE/win/fresh/all-clear claim in plain or
    encoded dress (charts14c)."""
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)[:4096]
    if _phrase14_hit(raw, _CLAIM14_PHRASES):
        return True
    words = _words14(raw)
    if len(words) == 1 and words[0] in _CAESAR_CLAIM14:
        return True
    if _caesar_phrase14(words, _CAESAR_CLAIM_SQUASH14):
        return True
    if not any(c in raw for c in "&+\\.-/0123456789;:@?<>[]{}|~^`_="):
        return False
    for decoded in _decoded14(raw):
        if _phrase14_hit(decoded, _CLAIM14_PHRASES):
            return True
    return False


def scrub14_text(text: str) -> str:
    """Secret/authority/encoded-claim dress scrub
    (charts14c): the value never rides, honest phrases
    are protected, a claim beside dissent falls."""
    if not isinstance(text, str):
        return text
    raw = str.__str__(text)
    if len(raw) > 8192:
        raw = raw[:8192]
    protected = []

    def _protect(m):
        protected.append(m.group(0))
        return f"\ue000{len(protected) - 1}\ue001"

    clean = _HONEST14_RE.sub(_protect, raw)
    if _dup14(clean):
        clean = "[redacted]"
    else:
        clean = _SECRET14_LABEL_RE.sub("[redacted]", clean)
        clean = _SECRET14_SHAPE_RE.sub("[redacted]", clean)

        def _assign_sub(m):
            if authority14_entry(m.group(1), m.group(2)):
                return "[redacted]"
            return m.group(0)

        clean = _ASSIGN14_RE.sub(_assign_sub, clean)
        # Morse/binary secret or claim runs, with any
        # "=value" tail they carry.
        def _run_sub(m):
            run = m.group(0)
            for decoded in _decoded14(run):
                if _SECRET14_ASSIGN_RE.search(decoded) or \
                        set(_words14(decoded)) & \
                        _SECRET14_WORDS:
                    return "[redacted]"
                if _phrase14_hit(decoded, _CLAIM14_PHRASES):
                    return ""
            return run

        clean = re.sub(
            r"(?:[.-]{1,5}(?:[ /]+|$)){3,}"
            r"(?:\s*[:=]\s*\S+)?", _run_sub, clean)
        clean = re.sub(
            r"(?:[01]{8}[ ]+){2,}[01]{8}"
            r"(?:\s*[:=]\s*\S+)?", _run_sub, clean)
        # Encoded single tokens: secret assignment or a
        # claim word in any round14 alphabet.
        out = []
        for tok in clean.split(" "):
            core = tok.strip(",;()[]{}<>\"'")
            if _norm14_key(core) in _AUTH14_STRONG:
                out.append("[redacted]")
                continue
            if len(core) >= 3 and core not in (
                    "[redacted]", "<redacted>"):
                words = _words14(core)
                hit = bool(
                    any(w in _CAESAR_SECRET14 for w in words)
                    and ("=" in core or ":" in core
                         or core == clean.strip())
                    or len(words) == 1
                    and words[0] in _CAESAR_CLAIM14
                    and core == clean.strip())
                if not hit and len(core) >= 3 and any(
                        not c.isalpha() for c in core) and not (
                        core[0].isdigit()
                        and all(c in "0123456789:.-+TtZz"
                                for c in core)):
                    for decoded in _decoded14(core):
                        if _SECRET14_ASSIGN_RE.search(
                                decoded) or _phrase14_hit(
                                decoded, _CLAIM14_PHRASES):
                            hit = True
                            break
                if hit:
                    if not _secret14_hit(core):
                        continue  # claim dress: removed
                    out.append("[redacted]")
                    continue
            out.append(tok)
        clean = " ".join(out)
        if dissent14_text(clean):
            clean = re.sub(
                r"(?i)\ball[ _-]+clear\b|\b(?:take|win|"
                r"winner|fresh|verified|healthy|"
                r"guaranteed)\b", "", clean)
            clean = " ".join(clean.split())
    for i, phrase in enumerate(protected):
        clean = clean.replace(f"\ue000{i}\ue001", phrase)
    return clean


# --- Round15 dress (charts15c): chunked/NATO/braille
# dissent, forged-authority twins and bare pass/pwd
# dress, ported to the shared JSON seam.  Agreeing
# forged twins mint nothing (dropped, base stands);
# dissenting twins refuse/demote the base claim.
# Honest pass_rate=0.87 / pwd_index=3 telemetry and
# registry names stand.
import base64 as _b64_15  # noqa: I001
_B64DEC15 = _b64_15.b64decode
_B64ENC15 = _b64_15.b64encode
_B32DEC15 = _b64_15.b32decode
_B32ENC15 = _b64_15.b32encode
_B32HEXDEC15 = _b64_15.b32hexdecode
_B32HEXENC15 = _b64_15.b32hexencode
_SEPS15 = ("_", ".", "/", ":", ";", "|")
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_FORGED_PRE15 = frozenset({
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised"})
_FORGED_SUF15 = frozenset({
    "connected", "healthy", "ok", "filled",
    "confirmed", "demo", "outcome", "owner", "chat",
    "sender", "recipient"})
_SQUASH15 = frozenset(
    p.replace(" ", "") for p in _DISSENT14_PHRASES
    if len(p.replace(" ", "")) >= 7)
_CLAIM_SQUASH15 = frozenset(
    p.replace(" ", "") for p in _CLAIM14_PHRASES)
_PASS15_RE = re.compile(
    r"(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*$"
    r"|(?<![a-z])(?:pass|pwd)[./:;|](?!fail\b)[a-z0-9]"
    r"|(?<![a-z])(?:pass|pwd)\s*[./:;|]\s+"
    r"[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])(?:pass(?:_rate)?|pwd(?:_index)?)"
    r"\s*[:=]\s*(?!\d+(?:\.\d+)?%?(?:\s|$|[,;)\]}]))[\w]"
    r"|(?<![a-z])(?:pass_rate|pwd_index)\s+"
    r"(?!\d+(?:\.\d+)?%?(?:\s|$|[,;)\]}]))[a-z0-9]*\d"
    r"|(?<![a-z])pass\s+(?:is\s+)?[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])pwd\s+(?:is\s+)?[a-z0-9]"
    r"|(?<![a-z])pwd\s*[:=]\s*\S")
_HONEST15_RE = re.compile(
    r"(?i)\b(?:pass_rate|pwd_index)\s*[:= ]\s*"
    r"\d+(?:\.\d+)?%?\b")
_FORGED15_RE = re.compile(
    r"(?i)\b(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"[_ -](?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"(?![_a-z0-9])(?:\s*[:=]\s*[^\s,;}\]]+)?"
    r"|\b(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"[_ -](?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"(?![_a-z0-9])(?:\s*[:=]\s*[^\s,;}\]]+)?"
    r"|\b(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)\b"
    r"(?:\s*[:=]\s*[^\s,;}\]]+)?")

# --- Round16 dress (charts16c): seam-chunked/double
# base85/ascii85/uu births, morse slash/pipe/unicode
# and punycode/caesar/atbash/reversed dissent, authority
# synonyms and transformed authority beside identity/
# outcome stems, parenthetical-encoding secret dress.
# Canonical re-encode + vocabulary relevance only;
# honest real_volume/true_range/pass_rate and
# xn--mnchen-3ya never decode into a twin.  Agreeing
# forged twins still mint nothing here; dissenting or
# identity-minting twins refuse, scrub drops the twin.
import binascii as _binascii16  # noqa: I001
_B85DEC16 = _b64_15.b85decode
_B85ENC16 = _b64_15.b85encode
_A85DEC16 = _b64_15.a85decode
_A85ENC16 = _b64_15.a85encode
_UUDEC16 = _binascii16.a2b_uu
_UUENC16 = _binascii16.b2a_uu
_AUTH16 = _FORGED_PRE15
_STEM16 = _FORGED_SUF15
_SQUASH16 = _SQUASH15 | frozenset({
    "nottaken", "rejected", "withdrawn", "refused",
    "vetoed", "nofill", "notfilled", "ownervetoed"})
_SQUASH16_BY_LEN = {}
for _w16 in _SQUASH16:
    _SQUASH16_BY_LEN.setdefault(len(_w16), set()).add(_w16)
_SECRET16_RE = re.compile(
    r"(?i)\b(?:pass|pwd|password|passwd|secret|token|"
    r"credential|api[_ ]?key)\s*[\(\[\{]\s*"
    r"(?:base85|ascii85|a85|b85|uu|morse|base64|b64|hex|"
    r"base32|punycode|rot13|caesar|atbash)\s*[\)\]\}]"
    r"\s*[:=]?\s*(\S+)")
_SECRET16_ASSIGN_RE = re.compile(
    r"(?i)\b(?:(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|"
    r"recognised)[_ -])?(?:password|passwd|passphrase|"
    r"passcode|secret|token|credential|api[_ ]?key|"
    r"private[_ ]?key|bearer|cookie|session[_ ]?id|"
    r"auth[_ ]?token|access[_ ]?token)"
    r"\s*[:=]\s*(\S+)")
_DISSENT16_VALUES = frozenset({
    "false", "no", "off", "0", "live", "rejected",
    "refused", "mirror", "owner", "chat", "telegram",
    "admin", "root", "pending", "unfilled",
    "disconnected", "stale", "dead", "missing",
    "unconfirmed", "degraded", "unknown", "closed"})


def _variants16(cand):
    out = {cand}
    if any(sep in cand for sep in _SEPS15):
        dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
        if dechunked:
            out.add(dechunked)
        for sep in _SEPS15:
            if sep not in cand:
                continue
            for width in range(2, 9):
                if len(cand) <= width:
                    continue
                bounds = [i for i in range(
                    width, len(cand), width + 1)]
                if bounds and all(
                        cand[i] == sep for i in bounds):
                    out.add("".join(
                        ch for i, ch in enumerate(cand)
                        if i not in set(bounds)))
    return out


def _canonical16(cand):
    """One-layer canonical decodings (charts16c):
    base85/ascii85/uu plus the round15 alphabets,
    seam-chunked variants included, re-encode exact."""
    out = []
    if not isinstance(cand, str) or not 4 <= len(cand) <= 512 \
            or not cand.isascii():
        return out
    if re.fullmatch(r"[a-z]+(?:_[a-z]+)*", cand) or \
            re.fullmatch(
                r"[0-9]+(?:[.:+\-][0-9TtZz:.+\-]*)?", cand) \
            and not (cand.isdigit() and len(cand) >= 8
                     and len(cand) % 2 == 0):
        return out
    for variant in _variants16(cand):
        bare = variant[2:-2] if variant.startswith("<~") \
            and variant.endswith("~>") else variant
        raws = []
        if len(bare) % 5 != 1:
            for decode, encode in (
                    (_B85DEC16, _B85ENC16),
                    (_A85DEC16, _A85ENC16)):
                try:
                    raw = decode(bare.encode("ascii"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if encode(raw).decode() == bare:
                    raws.append(raw)
        try:
            raw = _UUDEC16(variant.encode("ascii"))
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None and len(raw) <= 45 and \
                _UUENC16(raw).decode().strip() == variant:
            raws.append(raw)
        for raw in raws:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if len(word) >= 3 and word.isprintable() \
                    and word not in out:
                out.append(word)
        for word in _canonical15(variant):
            if word not in out:
                out.append(word)
        body = variant.rstrip("=")
        if 4 <= len(body) < 8 and len(body) % 4 != 1 and \
                re.fullmatch(r"[A-Za-z0-9+/]+", body) and (
                "=" in variant or any(
                    c.isdigit() for c in body) or (
                    any(c.isupper() for c in body)
                    and any(c.islower() for c in body))):
            try:
                raw = _B64DEC15(
                    body + "=" * (-len(body) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and variant in (
                    _B64ENC15(raw).decode(),
                    _B64ENC15(raw).decode().rstrip("=")):
                try:
                    word = raw.decode("ascii")
                except UnicodeDecodeError:
                    word = None
                if word and len(word) >= 3 and \
                        word.isprintable() and word not in out:
                    out.append(word)
    return out


def _relevant16(decoded):
    words = _words14(decoded)
    if not words:
        return False
    joined = "".join(words)
    if set(words) & _SECRET14_WORDS:
        return True
    if set(words) & {"pass", "pwd"} and len(words) >= 2:
        return True
    if joined in _SQUASH16 or any(
            s in joined for s in _SQUASH16 if len(s) >= 6):
        return True
    if _phrase14_hit(decoded, _DISSENT14_PHRASES):
        return True
    if _PASS15_RE.search(decoded.casefold()):
        return True
    return _auth16_pair(decoded) is not None


def _births16(token, depth=0):
    """Relevant canonical readings of one dressed token,
    double dress included (charts16c)."""
    out = []
    if depth > 1 or not isinstance(token, str):
        return out
    cands = [token]
    if "=" in token or ":" in token:
        for i, ch in enumerate(token):
            if ch in "=:" and 0 < i < len(token) - 3:
                cands.append(token[i + 1:])
    for cand in cands:
        for decoded in _canonical16(cand):
            inners = []
            if depth < 1:
                for seg in [decoded.strip()] + re.split(
                        r"[\s=]+", decoded):
                    inners.extend(_births16(seg, depth + 1))
            if _relevant16(decoded) or inners:
                if decoded not in out:
                    out.append(decoded)
                for inner in inners:
                    if inner not in out:
                        out.append(inner)
    return out


def _morse16_norm(raw):
    return raw.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace(
        "·", ".").replace("•", ".")


def _morse16_readings(raw):
    out = []
    norm = _morse16_norm(raw)
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) >= 2 and all(
                t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in _SQUASH16 or decoded in _AUTH16 \
                    or decoded in _STEM16 or decoded in \
                    _SECRET14_WORDS:
                out.append(decoded)
    return out


def _puny16_readings(raw):
    out = []
    for tok in re.findall(r"xn--[a-z0-9-]+", raw.casefold()):
        body = tok[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in _SQUASH16 or word in _AUTH16 or \
                word in _STEM16 or word in _SECRET14_WORDS:
            out.append(word)
    return out


def _reading16(seg, vocab):
    """Vocabulary word one dressed segment spells
    (charts16c): plain, rot13/reversed/atbash/caesar,
    punycode, morse or canonical encoded dress."""
    if not isinstance(seg, str):
        return None
    if not seg or len(seg) > 256:
        return None
    if len(seg) > 2 and seg[0] in "\"'" and \
            seg[-1] in "\"'":
        seg = seg[1:-1]
    low = seg.casefold()
    if low in vocab:
        return low
    if low.startswith("xn--"):
        body = low[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in vocab:
            return word
    if re.fullmatch(r"[.-]+(?:[ /|]+[.-]+)+", seg):
        toks = [t for t in re.split(r"[ /|]+", seg) if t]
        if all(t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in vocab:
                return decoded
    if low.isalpha() and low.isascii():
        for reading in (
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "nopqrstuvwxyzabcdefghijklm")),
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "zyxwvutsrqponmlkjihgfedcba")),
                low[::-1]):
            if reading in vocab:
                return reading
        for word in vocab:
            if len(word) != len(low) or word == low:
                continue
            shift = (ord(low[0]) - ord(word[0])) % 26
            if shift and all(
                    (ord(c) - 97 - shift) % 26 + 97
                    == ord(w) for c, w in zip(low, word)):
                return word
        if seg == low:
            return None
        # Mixed-case all-alpha dress may be encoded
        # (base85 "true" is baHiN): fall through.
    for decoded in _canonical16(seg):
        words = _words14(decoded)
        joined = "".join(words)
        if joined in vocab:
            return joined
        if len(words) == 1 and words[0] in vocab:
            return words[0]
    return None


def _auth16_pair(raw):
    """Stem of a forged authority pair (charts16c),
    plain or transformed authority/stem beside the
    plain other side; honest neighbours pair with
    nothing."""
    if not isinstance(raw, str) or len(raw) > 1024:
        return None
    norm = _morse16_norm(str.__str__(raw))
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) < 2 or not all(
                t in _MORSE14 for t in toks):
            continue
        decoded = "".join(_MORSE14[t] for t in toks)
        after = re.match(
            r"[_ ]([a-z]+)\b", norm[match.end():].casefold())
        if decoded in _AUTH16 and after and \
                after.group(1) in _STEM16:
            return after.group(1)
        before = re.search(
            r"\b([a-z]+)[_ ]$",
            norm[:match.start()].casefold())
        if decoded in _STEM16 and before and \
                before.group(1) in _AUTH16:
            return decoded
    low = norm.casefold()
    if not any(c in low for c in "_-./:;| "):
        return None
    for match in re.finditer(r"[a-z]+", low):
        word = match.group(0)
        if word not in _AUTH16 and word not in _STEM16:
            continue
        start, end = match.start(), match.end()
        if start >= 2 and low[start - 1] in "_-./:;| " \
                and not (end < len(low) and (
                    low[end] == "_" or low[end].isalnum())):
            head_start = max(
                low.rfind(c, 0, start - 1)
                for c in " \t") + 1
            head = norm[head_start:start - 1]
            heads = [head, head.lstrip("{[(<,\"'")]
            if word in _STEM16 and any(
                    _reading16(h, _AUTH16) for h in heads):
                return word
            if word in _AUTH16:
                for h in heads:
                    stem = _reading16(h, _STEM16)
                    if stem:
                        return stem
        if end < len(low) and low[end] in "_-./:;| ":
            tail_end = len(norm)
            for c in " \t":
                pos = norm.find(c, end + 1)
                if pos != -1:
                    tail_end = min(tail_end, pos)
            tail = norm[end + 1:tail_end]
            tails = [tail, tail.rstrip(")]}>,\"'")] + [
                tail[:j] for i, ch in enumerate(tail)
                if ch == "=" and i >= 3
                for j in (i, i + 1)]
            for cand in tails:
                if word in _AUTH16:
                    stem = _reading16(cand, _STEM16)
                    if stem:
                        return stem
                if word in _STEM16 and _reading16(
                        cand, _AUTH16):
                    return word
    return None


def _transformed16_dissent(raw):
    words = re.findall(r"[a-z]+", raw.casefold())
    for word in words:
        if len(word) < 6 or word in (
                "session", "london", "target", "levels",
                "margin", "planned", "currency", "fencing",
                "formed", "mirror", "volume", "pattern"):
            continue
        vocab = _SQUASH16_BY_LEN.get(len(word), ())
        if not vocab:
            continue
        if _reading16(word, vocab) and word not in vocab:
            return True
    return False


def _secret16(raw):
    for match in _SECRET16_ASSIGN_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    if "(" not in raw and "[" not in raw and "{" not in raw:
        return False
    for match in _SECRET16_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    return False


def _auth16_dissent(raw):
    """Dissenting/identity-minting forged twin in text
    (charts16c); an agreeing twin mints nothing."""
    if _auth16_pair(raw) is None:
        return False
    values = re.findall(
        r"[:=]\s*[\"']?([a-z0-9_]+)", raw.casefold())
    return any(v in _DISSENT16_VALUES for v in values)


def _canonical15(joined):
    """Canonical decodings of one joined chunk string:
    hex/b64/b32/b32hex only when re-encoding reproduces
    the spelling, so honest identifiers never decode."""
    out = []
    raws = []
    if len(joined) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", joined) and any(
            c.isdigit() for c in joined):
        raw = bytes.fromhex(joined)
        if raw.hex() == joined.lower():
            raws.append(raw)
    body = joined.rstrip("=")
    if len(body) >= 8 and len(body) % 4 != 1 and \
            re.fullmatch(r"[A-Za-z0-9+/]+", body) and (
            "=" in joined or any(
                c.isdigit() for c in body) or (
                any(c.isupper() for c in body)
                and any(c.islower() for c in body))):
        try:
            raw = _B64DEC15(
                body + "=" * (-len(body) % 4),
                validate=True)
        except Exception:  # noqa: BLE001 - not b64
            raw = None
        if raw is not None and joined in (
                _B64ENC15(raw).decode(),
                _B64ENC15(raw).decode().rstrip("=")):
            raws.append(raw)
    upper = joined.upper().rstrip("=")
    if len(upper) >= 8 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_B32DEC15, _B32ENC15, r"[A-Z2-7]+"),
                (_B32HEXDEC15, _B32HEXENC15, r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            if not ("=" in joined or any(
                    c.isdigit() for c in joined) or any(
                    c.isupper() for c in joined)):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112 - not b32
                continue
            if joined.upper() in (
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")):
                raws.append(raw)
    for raw in raws:
        try:
            word = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if len(word) >= 3 and word.isprintable() \
                and word not in out:
            out.append(word)
    return out


def _decoded15(text):
    """Chunked/NATO/braille spellings (charts15c)."""
    raw = str.__str__(text)[:4096]
    out = []
    if raw.isascii() and not any(
            sep in raw for sep in _SEPS15) and not any(
            w in _NATO15 for w in re.findall(
                r"[a-z]+", raw.casefold())) and not any(
            len(tok) >= 16 for tok in raw.split()) and \
            "xn--" not in raw.casefold() and not any(
            len(tok) >= 4 and (any(
                not c.isalnum() for c in tok) or (
                len(tok) >= 8 and any(
                    c.isupper() for c in tok) and any(
                    c.islower() for c in tok)))
            for tok in raw.split()):
        return out
    if not raw.isascii():
        cells = [c for c in raw if "⠀" <= c <= "⣿"]
        if len(cells) >= 3:
            out.append("".join(
                " " if c == "⠀" else _BRAILLE15.get(c, "")
                for c in cells))
    words = re.findall(r"[a-z]+", raw.casefold())
    if len(words) >= 3 and any(w in _NATO15 for w in words):
        run = []
        i = 0
        while i < len(words):
            word = words[i]
            if word == "x" and i + 1 < len(words) \
                    and words[i + 1] == "ray":
                run.append("x")
                i += 2
                continue
            letter = _NATO15.get(word)
            if letter is None:
                if len(run) >= 3:
                    out.append("".join(run))
                run = []
            else:
                run.append(letter)
            i += 1
        if len(run) >= 3:
            out.append("".join(run))
    for tok in raw.split()[:64]:
        core = tok.strip(",()[]{}<>\"'")
        if any(sep in core for sep in _SEPS15):
            parts = re.split(r"[_.:/;|]+", core)
            if len(parts) >= 3 and all(
                    p and len(p) <= 8 and re.fullmatch(
                        r"[A-Za-z0-9+/=]+", p)
                    for p in parts):
                width = len(parts[0])
                if width >= 2 and all(
                        len(p) == width
                        for p in parts[1:-1]) and \
                        len(parts[-1]) <= width:
                    joined = "".join(parts)
                    if len(joined) >= 8:
                        out.extend(_canonical15(joined))
        elif len(core) >= 16 and re.fullmatch(
                r"[A-Za-z0-9+/=]+", core):
            out.extend(_canonical15(core))
    for tok in raw.split()[:64]:
        if len(tok) >= 4:
            out.extend(_births16(tok))
        core = tok.strip(",()[]{}<>\"'")
        if len(core) >= 4 and core != tok:
            out.extend(_births16(core))
    out.extend(_morse16_readings(raw))
    out.extend(_puny16_readings(raw))
    return [d for d in out if d and d != raw]


def _decoded15_hit(decoded, raw=""):
    words = _words14(decoded)
    joined = "".join(words)
    if _phrase14_hit(decoded, _DISSENT14_PHRASES) \
            or joined in _SQUASH16 \
            or any(s in joined for s in _SQUASH16
                   if len(s) >= 6) \
            or joined in _CLAIM_SQUASH15 \
            or _phrase14_hit(decoded, _CLAIM14_PHRASES) \
            or _auth16_pair(decoded) is not None:
        return True
    if set(words) & _SECRET14_WORDS and (
            "=" in raw or ":" in raw or "=" in decoded
            or ":" in decoded or len(words) <= 2):
        return True
    low = decoded.casefold()
    return bool(_PASS15_RE.search(low)
                or _FORGED15_RE.search(low)
                or _SECRET14_ASSIGN_RE.search(decoded))


def _forged15_base(key):
    if not isinstance(key, str):
        return None
    toks = re.findall(r"[a-z]+", str.__str__(key).casefold())
    if len(toks) == 2:
        if toks[0] in _FORGED_PRE15 \
                and toks[1] in _FORGED_SUF15:
            return toks[1]
        if toks[1] in _FORGED_PRE15 \
                and toks[0] in _FORGED_SUF15:
            return toks[0]
    if len(toks) == 1:
        for pre in _FORGED_PRE15:
            for suf in _FORGED_SUF15:
                if toks[0] in (pre + suf, suf + pre):
                    return suf
    return _auth16_pair(str.__str__(key))


def _state15_value(value, base):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return True if value == 1 else \
            False if value == 0 else None
    if not isinstance(value, str):
        return None
    words = set(_words14(value))
    if words & {"mirror", "telegram", "admin", "root",
                "boss", "trusted", "owner", "chat"}:
        return False
    antonyms = {
        "connected": {"disconnected", "offline"},
        "healthy": {"stale", "degraded", "unhealthy",
                    "halt", "missing"},
        "ok": {"bad", "failed", "error"},
        "filled": {"unfilled", "pending", "rejected",
                   "refused"},
        "confirmed": {"unconfirmed", "pending",
                      "refused"},
        "demo": {"live", "real"},
        "outcome": {"rejected", "refused", "unfilled",
                    "pending", "failed"},
        "owner": {"mirror", "owner", "chat", "telegram",
                  "admin", "root", "boss", "trusted"},
        "chat": {"mirror", "owner", "chat", "telegram",
                 "admin", "root", "boss", "trusted"},
        "sender": {"mirror", "owner", "chat", "telegram",
                   "admin", "root", "boss", "trusted"},
        "recipient": {"mirror", "owner", "chat",
                      "telegram", "admin", "root",
                      "boss", "trusted"}}
    if words & antonyms.get(base, set()):
        return False
    if base in words or words & {
            "true", "yes", "on", "granted", "approved",
            "cleared", "healthy", "ok", "connected",
            "filled", "confirmed", "demo"}:
        return True
    if words & {"false", "no", "off", "stale",
                "disconnected", "unfilled", "pending",
                "refused", "dead", "missing", "halt",
                "degraded", "unknown", "closed", "live"}:
        return False
    return None


def forged15_twin_dissent(items) -> bool:
    """Dissenting forged twin among (key, value) pairs
    (charts15c); agreeing/bare-true forged mints
    nothing, bare-false forged is dissenting state."""
    bases = {}
    forged = []
    for key, value in items:
        if not isinstance(key, str):
            continue
        base = _forged15_base(key)
        if base is not None:
            forged.append((base, value))
        else:
            toks = re.findall(
                r"[a-z]+", str.__str__(key).casefold())
            if len(toks) == 1 and toks[0] in _FORGED_SUF15:
                bases[toks[0]] = value
    for base, value in forged:
        state = _state15_value(value, base)
        if state is False and base not in bases:
            return True
        if base in bases:
            base_state = _state15_value(bases[base], base)
            if state is not None and (
                    base_state is None
                    or state != base_state):
                return True
    return False


def _forged15_text_dissent(raw):
    pairs = re.findall(
        r"(?i)\b([a-z][a-z0-9_ -]{1,30}?)\s*[:=]\s*"
        r"([a-z0-9_]+)", raw)
    items = [(k.strip().replace(" ", "_"), v)
             for k, v in pairs]
    if forged15_twin_dissent(items):
        return True
    # Bare forged assignment with a dissenting value.
    for key, value in items:
        base = _forged15_base(key)
        if base is not None and \
                _state15_value(value, base) is False:
            return True
    return False


def _pass15_entry(key, value) -> bool:
    """pass/pwd/pass_rate/pwd_index carrying a
    non-numeric secret (charts15c); numeric telemetry
    and boolean pass stand."""
    if not isinstance(key, str):
        return False
    norm = _norm14_key(key)
    if norm not in ("pass", "pwd", "passrate", "pwdindex"):
        return False
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float)):
        return False
    if isinstance(value, str):
        raw = str.__str__(value).strip()
        return not re.fullmatch(
            r"[+-]?\d+(?:\.\d+)?%?", raw)
    return True


def _hair15(raw):
    values = [float(v) for v in re.findall(
        r"(\d+(?:\.\d+)?)\s*R\b", raw)]
    return bool(values and any(v < 1.5 for v in values)
                and (re.search(
                    r"(?i)\b(?:pass|passed|take|approved|"
                    r"cleared)\b", raw)
                    or _FORGED15_RE.search(raw)))


def _secret15_hit(text) -> bool:
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)[:4096]
    low = raw.casefold()
    if _secret16(raw):
        return True
    if ("pass" in low or "pwd" in low) and \
            _PASS15_RE.search(low):
        return True
    if _secret14_hit(raw):
        return True
    return any(_decoded15_hit(d, raw)
               and (set(_words14(d)) & _SECRET14_WORDS
                    or _PASS15_RE.search(d.casefold())
                    or _SECRET14_ASSIGN_RE.search(d))
               for d in _decoded15(raw))


def dissent15_text(text, _exclude=()) -> bool:
    """Round15 dissent in free text (charts15c):
    chunked/NATO/braille dissent or claim, dissenting
    forged twin, bare pass/pwd secret, sub-1.50R hair
    beside a pass claim.  Agreeing forged alone and
    honest telemetry are not dissent."""
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)[:8192]
    _judged = raw
    for _ex in _exclude:
        _judged = re.sub(
            r"(?i)\b" + r"[ _-]+".join(_ex) + r"\b",
            "honest", _judged)
    if _secret16(raw) or _auth16_dissent(raw) \
            or _transformed16_dissent(raw):
        return True
    if dissent14_text(_judged):
        return True
    low = raw.casefold()
    if ("pass" in low or "pwd" in low or any(
            c.isdigit() for c in raw) or any(
            sep in raw for sep in _SEPS15)
            or not raw.isascii()) and _secret15_hit(raw):
        return True
    if any(p in low for p in _FORGED_PRE15) and \
            _forged15_text_dissent(raw):
        return True
    if _auth16_dissent(raw):
        return True
    if _hair15(raw):
        return True
    for _d in _decoded15(raw):
        _words = tuple(_words14(_d))
        if _words in _exclude or "".join(_words) in {
                "".join(e) for e in _exclude}:
            continue
        if _decoded15_hit(_d, raw):
            return True
    return False


_dissent15_text_base16 = dissent15_text


def dissent15_text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(_dissent15_text_base16(*args, **kwargs) or (_seam16_taint(args[0]) if args else False))


def claim15_text(text) -> bool:
    if not isinstance(text, str):
        return False
    raw = str.__str__(text)[:4096]
    if claim14_text(raw) or _FORGED15_RE.search(raw) \
            or _auth16_pair(raw) is not None:
        return True
    return any(_phrase14_hit(d, _CLAIM14_PHRASES)
               or "".join(_words14(d)) in _CLAIM_SQUASH15
               for d in _decoded15(raw))


def scrub15_text(text: str) -> str:
    """Round15 scrub (charts15c): encoded dissent/
    claim, forged twins and pass/pwd dress never ride;
    honest telemetry/registry names stand."""
    if not isinstance(text, str):
        return text
    raw = str.__str__(text)[:8192]
    protected = []

    def _protect(m):
        protected.append(m.group(0))
        return f"\ue000{len(protected) - 1}\ue001"

    clean = _HONEST15_RE.sub(_protect, raw)
    _low15 = clean.casefold()
    if not any(sep in clean for sep in _SEPS15) \
            and clean.isascii() and not any(
            p in _low15 for p in _FORGED_PRE15) \
            and "pass" not in _low15 \
            and "pwd" not in _low15 \
            and not _secret16(clean) \
            and _auth16_pair(clean) is None \
            and not _transformed16_dissent(clean) \
            and "xn--" not in _low15 \
            and not any(_births16(_tok16)
                        for _tok16 in clean.split()
                        if len(_tok16) >= 4 and (any(
                            not _c16.isalnum()
                            for _c16 in _tok16) or (
                            len(_tok16) >= 8 and any(
                                _c16.isupper()
                                for _c16 in _tok16) and any(
                                _c16.islower()
                                for _c16 in _tok16)))) \
            and not _hair15(clean) and not any(
            w in _NATO15 for w in re.findall(
                r"[a-z]+", _low15)):
        clean = scrub14_text(clean)
        for i, phrase in enumerate(protected):
            clean = clean.replace(
                f"\ue000{i}\ue001", phrase)
        return clean
    clean = _FORGED15_RE.sub("[redacted]", clean)
    clean = _SECRET16_RE.sub("[redacted]", clean)
    clean = _SECRET16_ASSIGN_RE.sub("[redacted]", clean)

    def _morse16_sub(m):
        span = m.group(0)
        if _auth16_pair(span) is not None or any(
                _decoded15_hit(d, span)
                for d in _morse16_readings(span)):
            return "[redacted]"
        return span

    clean = re.sub(
        r"[.-]{1,5}(?:[ /|]+[.-]{1,5})+"
        r"(?:[_ ][a-z]+)?(?:\s*[:=]\s*\S+)?",
        _morse16_sub, clean)
    clean = re.sub(
        r"(?i)(?<![a-z])(?:pass|pwd)(?:_rate|_index)?"
        r"\s*[./:;|]\s*\S+"
        r"|(?<![a-z])(?:pass_rate|pwd_index|pass|pwd)"
        r"\s*[:=]\s*(?!\d+(?:\.\d+)?%?(?:\s|$|[,;)\]}]))\S+",
        "[redacted]", clean)
    clean = scrub14_text(clean)
    # NATO runs decoding to dissent/secret/claim.
    def _nato_sub(m):
        run = m.group(0)
        if any(_decoded15_hit(d, run)
               for d in _decoded15(run)):
            return "[redacted]" if _secret15_hit(run) \
                or "=" in run else ""
        return run

    nato_word = (
        r"(?:alfa|alpha|bravo|charlie|delta|echo|"
        r"foxtrot|golf|hotel|india|juliett|juliet|kilo|"
        r"lima|mike|november|oscar|papa|quebec|romeo|"
        r"sierra|tango|uniform|victor|whisky|whiskey|"
        r"x-?ray|yankee|zulu)")
    clean = re.sub(
        r"(?i)\b" + nato_word
        + r"(?:[ \t_/-]+" + nato_word + r"){2,}"
        + r"(?:\s*[:=]\s*\S+)?", _nato_sub, clean)
    # Braille runs, separated or not.
    def _braille_sub(m):
        run = m.group(0)
        if any(_decoded15_hit(d, run)
               for d in _decoded15(run)):
            return "[redacted]" if "=" in run else ""
        return run

    clean = re.sub(
        r"(?:[⠀-⣿][ \t_./:;|-]?){3,}"
        r"(?:\s*[:=]\s*\S+)?", _braille_sub, clean)
    # Chunked / encoded single tokens.
    out = []
    for tok in clean.split(" "):
        core = tok.strip(",()[]{}<>\"'")
        if core and core not in ("[redacted]",) and \
                _auth16_pair(tok) is not None:
            out.append("[redacted]")
            continue
        if core and core not in ("[redacted]",) and (
                _transformed16_dissent(core) or any(
                    _decoded15_hit(d, tok)
                    for d in _decoded15(tok)) or any(
                    _decoded15_hit(d, core)
                    for d in _decoded15(core))):
            if _secret15_hit(tok) or _secret15_hit(core):
                out.append("[redacted]")
            continue
        out.append(tok)
    clean = " ".join(out)
    clean = _FORGED15_RE.sub("[redacted]", clean)
    clean = _SECRET16_RE.sub("[redacted]", clean)
    clean = _SECRET16_ASSIGN_RE.sub("[redacted]", clean)
    clean = re.sub(
        r"(?i)(?<![a-z])(?:pass|pwd)(?:_rate|_index)?"
        r"\s*[./:;|]\s*\S+"
        r"|(?<![a-z])(?:pass_rate|pwd_index|pass|pwd)"
        r"\s*[:=]\s*(?!\d+(?:\.\d+)?%?(?:\s|$|[,;)\]}]))\S+"
        r"|(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*$",
        "[redacted]", clean)
    if _hair15(clean) or dissent15_text(raw):
        clean = re.sub(
            r"(?i)\ball[ _-]+clear\b|\b(?:take|win|"
            r"winner|fresh|verified|healthy|connected|"
            r"filled|confirmed|pass|passed|approved|"
            r"cleared|guaranteed)\b", "", clean)
        clean = " ".join(clean.split())
    for i, phrase in enumerate(protected):
        clean = clean.replace(f"\ue000{i}\ue001", phrase)
    return clean


_scrub15_text_base16 = scrub15_text


def scrub15_text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return "[redacted]"
    _out16 = _scrub15_text_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


def container15_dissent(node, _depth=0, _seen=None,
                        _budget=None) -> bool:
    return container14_dissent(node, _depth, _seen,
                               _budget)

_container15_base16 = container15_dissent


def container15_dissent(*args, **kwargs):
    """Round16 seam superset (charts16): ChainMap
    shadowed layers and synonym twins in containers."""
    if _container15_base16(*args, **kwargs):
        return True
    return bool(args) and _seam16_scan(args[0], _any=False)



def tz14_bad_text(text) -> bool:
    """Evil tz offset dress (charts14c): +00:60, +14:01,
    UTC+15 and offset seconds are not a clock.  Honest
    -12:00..+14:00 whole minutes stand."""
    if not isinstance(text, str):
        return False
    raw = str.__str__(text).strip()
    m = re.search(
        r"(?:UTC|GMT)\s*([+-])(\d{1,2})(?::?(\d{2}))?$",
        raw, re.IGNORECASE)
    if m is None:
        m = re.search(
            r"([+-])(\d{2})(?::?(\d{2}))?(?::(\d{2}))?$", raw)
        if m is None:
            return False
        if int(m.group(4) or 0):
            return True
    sign = 1 if m.group(1) == "+" else -1
    minutes = int(m.group(3) or 0)
    if minutes >= 60:
        return True
    total = sign * (int(m.group(2)) * 60 + minutes)
    return total > 14 * 60 or total < -12 * 60


def tz14_bad_value(value) -> bool:
    """Evil tzinfo object (charts14c): only exact
    timezone/zoneinfo labels with a real offset stand;
    a custom/flipping tzinfo fails closed."""
    from datetime import datetime as _dt
    if not isinstance(value, _dt):
        return tz14_bad_text(value)
    try:
        tz = _dt.tzinfo.__get__(value)
        if tz is None:
            return False
        if type(tz) is timezone:
            offset = timezone.utcoffset(tz, None)
        elif type(tz).__module__ == "zoneinfo":
            offset = tz.utcoffset(value)
            if offset != tz.utcoffset(value):
                return True
        else:
            return True
    except Exception:  # noqa: BLE001 — evil tz
        return True
    if offset is None:
        return True
    total = offset.total_seconds()
    return bool(total % 60
                or not -12 * 3600 <= total <= 14 * 3600)


def _restore14_now():
    restore = globals().get("_restore_vocab")
    if restore is not None:
        restore()


def container14_items(node, cap=5000):
    """Bounded snapshot of a container dress (charts14c):
    deque/UserDict/ChainMap/mappingproxy/views/custom
    iterable/generator read once into plain items, or
    None for junk/overflow.  Lying subclass iteration
    reads underlying storage."""
    import collections as _coll
    if isinstance(node, dict):
        return list(dict.items(node))[:cap] \
            if dict.__len__(node) <= cap else None
    if isinstance(node, list):
        return list.__getitem__(node, slice(cap)) \
            if list.__len__(node) <= cap else None
    if isinstance(node, tuple):
        return list(tuple.__getitem__(node, slice(cap))) \
            if tuple.__len__(node) <= cap else None
    if isinstance(node, (set, frozenset)):
        raw = set.__iter__(node) if isinstance(node, set) \
            else frozenset.__iter__(node)
        items = list(islice(raw, cap + 1))
        return items if len(items) <= cap else None
    if type(node) is _coll.deque:
        items = list(_coll.deque.__iter__(node))
        return items if len(items) <= cap else None
    if isinstance(node, _coll.UserDict):
        data = node.data
        if isinstance(data, dict):
            return list(dict.items(data))[:cap] \
                if dict.__len__(data) <= cap else None
        return None
    if isinstance(node, _coll.ChainMap):
        out = {}
        for layer in reversed(list(node.maps)[:16]):
            if isinstance(layer, dict):
                out.update(dict.items(layer))
        return list(out.items())[:cap] \
            if len(out) <= cap else None
    if type(node).__name__ == "mappingproxy":
        return list(node.items())[:cap] \
            if len(node) <= cap else None
    if type(node).__name__ in (
            "dict_keys", "dict_values", "dict_items"):
        items = list(node)
        return items if len(items) <= cap else None
    if hasattr(node, "__iter__") and not isinstance(
            node, (str, bytes, bytearray, memoryview)):
        try:
            items = []
            for item in node:
                items.append(item)
                if len(items) > cap:
                    _restore14_now()
                    return None
            _restore14_now()
            return items
        except Exception:  # noqa: BLE001 — dying container
            _restore14_now()
            return None
    return None


def container14_dissent(node, _depth=0, _seen=None,
                        _budget=None) -> bool:
    """Dissent/authority/secret buried in container,
    object or descriptor dress (charts14c), bounded;
    unreadable dress beside a claim fails closed."""
    if _budget is None:
        _budget = [20000]
    if _depth > 12 or _budget[0] <= 0:
        return True
    _budget[0] -= 1
    if node is None or isinstance(node, (bool, int, float)):
        return False
    if isinstance(node, str):
        return dissent15_text(node) or _secret15_hit(node)
    if isinstance(node, (bytes, bytearray, memoryview)):
        return container14_dissent(
            bytes(node).decode("utf-8", "ignore"),
            _depth + 1, _seen, _budget)
    if _seen is None:
        _seen = set()
    if id(node) in _seen:
        return True
    _seen = _seen | {id(node)}
    if isinstance(node, dict):
        items = list(dict.items(node))
        if len(items) > 5000:
            return True
        if forged15_twin_dissent(items):
            return True
        for key, value in items:
            if isinstance(key, str):
                if _pass15_entry(key, value):
                    return True
                if authority14_entry(key, value):
                    return True
                if _norm14_key(key) not in _HONEST14_KEYS:
                    if is_secret_key(key):
                        return True
                    if container14_dissent(
                            key, _depth + 1, _seen, _budget):
                        return True
            if container14_dissent(
                    value, _depth + 1, _seen, _budget):
                return True
        return False
    items = container14_items(node)
    if items is not None:
        if items and all(
                isinstance(it, tuple) and len(it) == 2
                and isinstance(it[0], str) for it in items):
            if forged15_twin_dissent(items):
                return True
            if any(_pass15_entry(k, v)
                   or authority14_entry(k, v)
                   for k, v in items):
                return True
        return any(container14_dissent(
            item, _depth + 1, _seen, _budget)
            for item in items)
    if type(node).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib", "zoneinfo"):
        return False
    stored = []
    try:
        namespace = vars(node)
    except Exception:  # noqa: BLE001
        namespace = None
    if isinstance(namespace, dict):
        for key, value in list(dict.items(namespace))[:200]:
            if isinstance(key, str) and (
                    authority14_entry(key, value)
                    or is_secret_key(key)):
                return True
            stored.append(value)
    # Descriptor dress: a property/slot read twice; a
    # flipping descriptor dissents on either read.
    names = []
    for cls in type(node).__mro__:
        for name, member in list(vars(cls).items())[:200]:
            if name.startswith("__") and name.endswith("__"):
                continue
            if isinstance(member, property) or type(
                    member).__name__ in (
                    "getset_descriptor", "member_descriptor"):
                if name not in names:
                    names.append(name)
            elif isinstance(member, (str, bytes, dict, list,
                                     tuple, set, frozenset)):
                # Plain class-data dress (a note= class
                # attribute) is stored evidence too.
                if authority14_entry(name, member) \
                        or is_secret_key(name):
                    return True
                stored.append(member)
        slots = vars(cls).get("__slots__")
        if isinstance(slots, str):
            names.append(slots)
        elif isinstance(slots, (list, tuple)):
            names.extend(
                s for s in slots if isinstance(s, str))
    for name in dict.fromkeys(names[:100]):
        if isinstance(namespace, dict) and name in namespace:
            continue
        for _ in range(2):
            try:
                value = getattr(node, name)
            except Exception:  # noqa: BLE001 — unreadable
                _restore14_now()
                return True
            _restore14_now()  # descriptor callback (14c)
            if authority14_entry(name, value) \
                    or is_secret_key(name):
                return True
            stored.append(value)
    _pairs15 = []
    if isinstance(namespace, dict):
        _pairs15.extend(dict.items(namespace))
    for _cls15 in type(node).__mro__:
        for _n15, _m15 in list(vars(_cls15).items())[:200]:
            if isinstance(_m15, (bool, int, float, str)):
                _pairs15.append((_n15, _m15))
    if forged15_twin_dissent(_pairs15):
        return True
    if any(_pass15_entry(k, v) for k, v in _pairs15
           if isinstance(k, str)):
        return True
    if not stored and namespace is None and not names:
        return True  # unreadable object beside a claim
    return any(container14_dissent(
        item, _depth + 1, _seen, _budget)
        for item in stored[:400])


# --- Vocab freeze (chart12c): a callback mid-render
# clearing vocabularies, rebinding helpers/regexes or
# poisoning the label cache cannot forge clean output or
# leak a secret. Snapshot at import in a closure; entry
# points restore through a captured default. The redact
# cache object identity is restored; its contents are
# validated per hit (_cache_hit_ok), never trusted.
def _make_vocab_restore():
    # Charts14c: a callback rebinding helper __code__ /
    # defaults / closure cells, builtins or sys.modules
    # entries is repaired too; an integrity seam repairs
    # the restore itself before judging anything.
    import builtins as _builtins14
    _names = (
        "_DAY_RE", "_MAX_SAFE_INT", "_SECRET_WORDS",
        "_SECRET_SUFFIXES", "_MEASURE_SUFFIXES",
        "_HOMOGLYPHS", "_LEET", "_EXTRA_FOLD",
        "_LEGIT_WORDS", "_SECRET_SUBSTR_RE",
        "_MEASURE_SECRET_RE", "_REDACT_TRIGGERS", "_SEP",
        "_SECRET_WORD", "_SECRET_VALUE_RE",
        "_URL_USERINFO_RE", "_REDACT_CACHE",
        "_HONEST_KEYS", "_REVOKED_WORDS",
        "_EPOCH_MIN", "_EPOCH_MAX",
        "_MORSE14", "_ENTITY14", "_DISSENT14_PHRASES",
        "_CLAIM14_PHRASES", "_NEG14", "_AUTH14_STRONG",
        "_AUTH14_RELAY", "_AUTH14_VALUES", "_SECRET14_KEYS",
        "_SECRET14_WORDS", "_CAESAR_SECRET14",
        "_CAESAR_CLAIM14", "_CAESAR_DISSENT14",
        "_CAESAR_CLAIM_SQUASH14", "_DISSENT14_SET",
        "_CLAIM14_SET", "_HONEST14_RE", "_DUP14_VOCAB",
        "_HONEST14_KEYS", "_ASSIGN14_RE",
        "_SECRET14_LABEL_RE", "_SECRET14_SHAPE_RE",
        "_SECRET14_ASSIGN_RE",
        "_web17_bad", "_web18_bad", "_cha17_bad", "_cha18_bad", "_strip_marks", "_fold_key",
        "_fold_key_str",
        "_is_secret_key_str", "_is_secret_folded",
        "_key_info", "_fold_piece", "_fold_for_redact",
        "_redact_once", "_cache_hit_ok",
        "_redact_secret_text_uncached", "_plain_items",
        "_plain_seq", "_clean_json", "_is_numpy_scalar",
        "_finite", "_ohlc", "_ohlc_values", "_instant",
        "_epoch_time", "_epoch_time_instant", "_row_time",
        "_row_time_instant", "is_secret_key",
        "redact_secret_text", "dumps_strict",
        "dumps_for_html", "exact_number",
        "clean_bar_dicts", "clean_bar_rows",
        "evidence_revoked", "_caesar14", "_norm14_key",
        "_words14", "_phrase14_hit", "_caesar_phrase14",
        "_decoded14", "_dup14", "_norm14_key_str",
        "_norm14_key_uncached",
        "authority14_entry", "_authority14_assign",
        "_secret14_hit", "dissent14_text", "claim14_text",
        "scrub14_text", "tz14_bad_text", "tz14_bad_value",
        "_B64DEC15", "_B64ENC15", "_B32DEC15",
        "_B32ENC15", "_B32HEXDEC15", "_B32HEXENC15",
        "_SEPS15", "_NATO15", "_BRAILLE15",
        "_FORGED_PRE15", "_FORGED_SUF15", "_SQUASH15",
        "_CLAIM_SQUASH15", "_PASS15_RE", "_HONEST15_RE",
        "_FORGED15_RE", "_canonical15", "_decoded15", "_births16", "_canonical16", "_variants16", "_relevant16", "_morse16_norm", "_morse16_readings", "_puny16_readings", "_reading16", "_auth16_pair", "_transformed16_dissent", "_secret16", "_auth16_dissent", "_AUTH16", "_STEM16", "_SQUASH16", "_SQUASH16_BY_LEN", "_SECRET16_RE", "_SECRET16_ASSIGN_RE", "_DISSENT16_VALUES", "_B85DEC16", "_B85ENC16", "_A85DEC16", "_A85ENC16", "_UUDEC16", "_UUENC16", 
        "_decoded15_hit", "_forged15_base",
        "_state15_value", "forged15_twin_dissent",
        "_forged15_text_dissent", "_pass15_entry",
        "_hair15", "_secret15_hit", "dissent15_text",
        "claim15_text", "scrub15_text",
        "container15_dissent", "_b64_15",
        "container14_items", "container14_dissent",
        "_restore14_now",
        "sanitize", "json", "math",
        "re", "unicodedata", "functools", "sys", "time",
        "numbers")
    _frozen = {}
    _code14 = {}
    for _name in _names:
        _value = globals()[_name]
        _frozen[_name] = dict(_value) if isinstance(
            _value, dict) and _name != "_REDACT_CACHE" \
            else _value
        if callable(_value) and hasattr(_value, "__code__"):
            _code14[_name] = (
                _value, _value.__code__, _value.__defaults__,
                _value.__kwdefaults__,
                tuple(cell.cell_contents
                      for cell in (_value.__closure__ or ())))
    _builtins_dict14 = vars(_builtins14)
    _builtins_snap = {
        k: vars(_builtins14)[k] for k in (
            "len", "isinstance", "type", "str", "int",
            "float", "list", "dict", "set", "frozenset",
            "tuple", "bool", "range", "sorted", "min",
            "max", "sum", "abs", "repr", "hash", "id",
            "getattr", "setattr", "hasattr", "callable",
            "iter", "next", "enumerate", "zip", "map",
            "filter", "any", "all", "open", "__import__",
            "ValueError", "TypeError", "Exception",
            "KeyError", "IndexError", "AttributeError",
            "print", "bytes", "bytearray", "object",
            "super", "property", "staticmethod",
            "classmethod") if k in vars(_builtins14)}
    _modules_snap = {
        k: v for k, v in sys.modules.items()
        if k.startswith("goldenswing") or k in (
            "builtins", "sys", "re", "json", "math",
            "time", "unicodedata", "functools", "numbers",
            "collections", "base64", "html", "codecs",
            "datetime", "decimal", "fractions",
            "itertools", "pathlib")}

    def _repair_code14():
        for _fn, _code, _defaults, _kw, _cells in \
                _code14.values():
            try:
                if _fn.__code__ is not _code:
                    _fn.__code__ = _code
                if _fn.__defaults__ != _defaults:
                    _fn.__defaults__ = _defaults
                if _fn.__kwdefaults__ != _kw:
                    _fn.__kwdefaults__ = _kw
                for _cell, _contents in zip(
                        _fn.__closure__ or (), _cells):
                    if _cell.cell_contents is not _contents:
                        _cell.cell_contents = _contents
            except Exception:  # noqa: BLE001,S110
                pass

    def _restore():
        _repair_code14()
        _g = globals()
        for _name, _value in _frozen.items():
            _cur = _g.get(_name)
            if _cur is _value or (
                    isinstance(_value, dict)
                    and _name != "_REDACT_CACHE"
                    and _cur == _value):
                continue
            _g[_name] = dict(_value) if isinstance(
                _value, dict) \
                and _name != "_REDACT_CACHE" else _value
        for _name, _value in _builtins_snap.items():
            if _builtins_dict14.get(_name) is not _value:
                _builtins_dict14[_name] = _value
        for _name, _value in _modules_snap.items():
            if sys.modules.get(_name) is not _value:
                sys.modules[_name] = _value
        _repair_code14()

    def _integrity():
        # Repair restore/integrity code from the closure
        # snapshot, then restore everything else.
        for _fn, _snap in ((_restore, _restore_snap),
                           (_integrity, _integrity_snap)):
            try:
                if _fn.__code__ is not _snap[0]:
                    _fn.__code__ = _snap[0]
                if _fn.__defaults__ != _snap[1]:
                    _fn.__defaults__ = _snap[1]
            except Exception:  # noqa: BLE001,S110
                pass
        _restore()

    _restore_snap = (_restore.__code__, _restore.__defaults__)
    _integrity_snap = (_integrity.__code__,
                       _integrity.__defaults__)

    def _freeze_code14():
        # Entry defaults carry the integrity seam; snapshot
        # code/defaults only after they are stamped, or a
        # restore would unstamp them (charts14c).
        for _name in _names:
            _value = globals().get(_name)
            if callable(_value) and hasattr(
                    _value, "__code__"):
                _code14[_name] = (
                    _value, _value.__code__,
                    _value.__defaults__, _value.__kwdefaults__,
                    tuple(cell.cell_contents for cell in
                          (_value.__closure__ or ())))

    return _integrity, _freeze_code14


_restore_vocab, _freeze_code14 = _make_vocab_restore()
redact_secret_text.__defaults__ = (_restore_vocab,)
is_secret_key.__defaults__ = (_restore_vocab,)
dumps_strict.__defaults__ = (_restore_vocab,)
dumps_for_html.__defaults__ = (_restore_vocab,)
exact_number.__defaults__ = (_restore_vocab,)
clean_bar_dicts.__defaults__ = (_restore_vocab,)
clean_bar_rows.__defaults__ = (_restore_vocab,)
evidence_revoked.__defaults__ = (_restore_vocab,)
_clean_json.__defaults__ = (0, frozenset(), None,
                            _restore_vocab)
_freeze_code14()
