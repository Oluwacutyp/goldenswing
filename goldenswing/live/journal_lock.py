"""Crash-safe mutual exclusion for the append-only journal.

The journal is a plain file and sequence numbers are derived from the line
count, so concurrent writers would duplicate seqs and interleave lines.
This module is the transaction boundary everything journal-related flows
through.

Design:
- Inter-process: fcntl.flock(LOCK_EX). The OS releases the lock when the
  holder dies, so a crashed process can NEVER leave a stale lock behind.
  (PID lockfiles cannot promise this.) Crash recovery is safe by
  construction: the next acquirer always gets a clean lock.
- Intra-process: re-entrant via a process-local hold count, so a helper
  that appends (and locks) can be called inside a larger transaction
  (which also locks) without self-deadlock. Thread-safe via a mutex.

Torn-tail recovery: if a previous writer died mid-append, the file may end
with a partial line (no trailing newline). On acquisition we truncate back
to the last newline. Rationale: we always terminate records with "\\n", so
a final line WITHOUT one was never a complete record — and letting the
next append glue onto it would destroy two records instead of zero.

Contract:
- Every journal WRITE happens inside journal_transaction().
- blocking=False lets a tick detect a contested journal (recovery in
  progress) and skip its cycle cleanly instead of queuing behind it.
- Reads tolerate a torn tail (the parser skips bad lines), but writers
  always repair it first, so seq derivation (line count + 1) is stable
  inside the transaction.
"""
from __future__ import annotations

import base64
import collections
import collections.abc
import datetime
import decimal
import errno
import fractions
import hashlib
import json
import logging
import math
import os
import re
import stat
import threading
import time
import unicodedata
from contextlib import contextmanager

# Journal14c shared readings/authority/callback pins:
# one decoder at the state seam, judged identically
# here (state_io imports no journal module: no cycle).
from goldenswing.state_io import (
    _authority14_mint,
    _callback_restore14,
    _callback_snapshot14,
    _chainmap_items15,
    _compact14,
    _dress14_readings,
    _dress15_key_readings,
    _dress15_text_readings,
    _forged15_text,
    _metric15_secret_value,
    _object_items15,
    _pass15_secret,
    _restore_placeholder15,
    _short14_readings,
)

try:
    import fcntl
except ImportError:  # Windows (the live MT5 box): msvcrt byte-range locks
    fcntl = None
    import msvcrt

log = logging.getLogger(__name__)

# Confusable homoglyphs / leet / encoded respellings (journal8a):
# "\u0455eq", "s3q", "%73eq" and "seq:" all display/decode as the
# stamped seq key a downstream reader would collapse.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0455": "s",
    "\u0456": "i", "\u0458": "j", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0405": "S",
    "\u0406": "I", "\u0408": "J",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03c9": "w", "\u03b2": "b",
    # Armenian/Cherokee/Canadian/IPA twins (journal13c):
    # "tr\u0561de lost" beside a booked win read clean.
    "\u0561": "a", "\u0565": "e", "\u0578": "o",
    "\u057d": "s", "\u0581": "g", "\u0582": "n",
    "\u0531": "a", "\u0548": "o", "\u13aa": "a",
    "\u13a0": "d", "\u13ac": "g", "\u13c0": "g",
    "\u13c2": "h", "\u13c5": "b", "\u13ce": "s",
    "\u13d2": "r", "\u13d4": "w", "\u13da": "s",
    "\u13e2": "p", "\u13e4": "g", "\u13ec": "o",
    "\u13f3": "y", "\u13f4": "b", "\u1438": "p",
    "\u142f": "e", "\u1431": "i", "\u145e": "t",
    "\u1460": "o", "\u1455": "c", "\u146d": "p",
    "\u148b": "r", "\u1490": "d", "\u14c0": "n",
    "\u14c2": "i", "\u14c4": "o", "\u14c7": "l",
    "\u14ed": "s", "\u14f0": "i", "\u14f1": "o",
    "\u14f4": "s", "\u1516": "s", "\u152d": "y",
    "\u154b": "r", "\u154c": "r", "\u1555": "u",
    "\u1557": "u", "\u0251": "a", "\u0254": "o",
    "\u025b": "e", "\u026a": "i", "\u0262": "g",
    "\u029c": "h", "\u0299": "b", "\u029f": "l",
    "\u0274": "n", "\u0280": "r", "\u028f": "y",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c8f": "h", "\u2c95": "k", "\u2c97": "l",
    "\u2c99": "m", "\u2c9b": "n", "\u2c9f": "o",
    "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "y", "\u2cad": "x", "\u2cb1": "w",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z",
}
_LEET = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}

# Small-caps letters (journal10a): NFKC does not fold them, so
# a small-caps key/leader displays as the Latin identity it is
# not and minted a twin beside the honest field.
_SMALL_CAPS = {
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
}


def _has_small_caps(text) -> bool:
    return any(c in _SMALL_CAPS for c in text)



def _has_confusable(text) -> bool:
    return any(c in _CONFUSABLES for c in text)


def _decode_encoded(text: str) -> str:
    def pct(m):
        return chr(int(m.group(0)[1:], 16))
    def ent(m):
        body = m.group(0)[2:-1]
        try:
            return chr(int(body[1:], 16) if body[:1] in "xX"
                       else int(body))
        except (ValueError, OverflowError):
            return m.group(0)
    # Repeated passes (journal11a): a double/triple-encoded
    # twin ("%2561pi_key", "&amp;#97;pi_key") decodes to the
    # exact field downstream, while one pass left it a second
    # identity beside the honest field.  Bounded; every pass
    # that changes the text shortens it.
    # Tag-char dress (journal13c): U+E0074.. spells ASCII
    # invisibly; decode, never strip to nothing.
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E else c
        for c in text)
    for _ in range(8):
        if "%" not in text and "&" not in text \
                and "\\" not in text:
            break
        decoded = text.replace("&amp;", "&").replace(
            "&AMP;", "&")
        decoded = re.sub(r"%[0-9a-fA-F]{2}", pct, decoded)
        decoded = re.sub(r"&#[xX]?[0-9a-fA-F]+;", ent, decoded)
        decoded = re.sub(r"\\u([0-9a-fA-F]{4})",
                         lambda m: chr(int(m.group(1), 16)),
                         decoded)
        decoded = re.sub(r"\\x([0-9a-fA-F]{2})",
                         lambda m: chr(int(m.group(1), 16)),
                         decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _skeleton(text: str) -> str:
    folded = unicodedata.normalize("NFKC", _decode_encoded(text))
    folded = "".join(
        _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
        for c in folded)
    folded = "".join(_LEET.get(c, c) for c in folded.casefold())
    return "".join(c for c in folded if c.isalnum())


_SECRET_KEY_EXACT = {
    "token", "auth", "bearer", "password", "passwd", "secret",
    "apikey", "privatekey", "accesstoken", "refreshtoken",
    "fencingtoken", "authorization", "credential", "credentials",
    "clientsecret", "sessionkey", "encryptionkey", "signingkey",
    "secretkey", "sharedsecret", "jwt", "cookie", "setcookie",
    "seed", "pin", "recovery", "keyphrase", "pass", "pwd",
    "cvv", "cvc", "iban",
}
# Compound shapes (journal9a): "api_key_value", "bearer_token"
# and "client_secret_value" carry the secret marker mid-key,
# where exact/suffix matching never saw it and the plain value
# reached durability.
_SECRET_KEY_MARKERS = (
    "password", "passwd", "apikey", "privatekey", "accesstoken",
    "refreshtoken", "fencingtoken", "bearertoken", "sessiontoken",
    "authtoken", "authorization", "credential", "secret",
    "tokenvalue", "cookie", "jwt",
    # Synonym/compound vocabulary (journal10a): passphrase and
    # seed-phrase shapes, key compounds the exact set only
    # matched whole ("signing_key_value", "session_keys"), and
    # recovery/auth code compounds carried plain values.
    "passphrase", "passcode", "seedphrase", "mnemonic",
    "signingkey", "encryptionkey", "sessionkey", "secretkey",
    "masterkey", "accesskey", "sharedkey", "hmackey",
    "recoverycode", "backupcode", "authcode",
    "verificationcode", "logincode",
    # Plain-English synonyms (journal11a): seed / recovery /
    # backup phrase and word compounds, key-phrase, and the
    # sms/security/access/mfa code family carried plain values
    # beside the exact fields they twin.
    "recoveryphrase", "recoverywords", "recoverykey",
    "backupphrase", "backupwords", "restorephrase",
    "keyphrase", "privatewords", "seedwords", "seedvalue",
    "pinvalue", "securitycode", "accesscode", "smscode",
    "mfacode", "twofactorcode", "walletseed", "masterseed",
    "privateseed")
_SECRET_KEY_ALLOW = {
    "tokenversion", "tokencount", "tokentype", "tokenid",
    "tokenname", "secretnote", "passwordhint",
    "tokenbudget", "tokenlimit", "tokenusage", "tokenrate",
    "tokentotal", "tokenused", "tokenremaining",
    "tokenblocked"}
# Token metadata compounds stay honest beside the generic
# token segment rule below (journal10a).
_TOKEN_META = (
    "version", "count", "type", "id", "name", "budget",
    "limit", "usage", "rate", "total", "used", "remaining",
    "blocked", "per")
_SECRET_VALUE_RE = re.compile(
    r"(?:Bearer|Basic)\s+\S+|sk[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")

# Lowercase bearer/basic with a credential-shaped token
# (journal11a): "bearer <token>" rode raw while the
# capitalized spelling redacted; honest "basic structure"
# prose (short, digit-free next word) stays.
_SECRET_VALUE_CI_RE = re.compile(
    r"(?i)\b(?:bearer|basic)\s+(?=\S{12,})"
    r"(?=\S*[\d\-_./+=])\S+")

# Plain-phrase secrets (journal12a): a labelled recovery /
# seed phrase (tail included), passcode, IBAN (spaced or
# compact), cvv/cvc or otp label with its value persisted
# verbatim beside the redacted exact fields.  The bare
# label mention and the <redacted> placeholder stand honest
# (a purge save must land byte-identical).
_PLAIN_SECRET_RE = re.compile(
    r"(?i)\b(?:recovery|seed|backup|restore|mnemonic)"
    r"(?:[ _-]?phrase|[ _-]?words)(?:[ _-]?tail)?"
    r"\s*(?:[:=]|is)\s*(?!<redacted>|\[redacted\])\S+"
    r"|\b(?:recovery|seed|backup|restore|mnemonic)"
    r"[ _-]phrase(?:[ _-]tail)?\s+"
    r"(?!<redacted>|\[redacted\])[a-z]+\s+[a-z]+"
    r"|\bpassphrase\b\s*(?:[:=]|is)\s*"
    r"(?!<redacted>|\[redacted\])\S+"
    r"|\bpasscode\b\s*(?:[:=]|is)?\s*"
    r"(?!<redacted>|\[redacted\])[A-Za-z0-9]*\d[A-Za-z0-9]*"
    r"|\b(?:cvv|cvc)\b\s*(?:[:=]|is)?\s*\d{3,4}\b"
    r"|\biban\b\s*(?:[:=]|is)?\s*[A-Za-z]{2}\d{2}"
    r"(?:[ ]?[A-Za-z0-9]{4}){2,}(?:[ ]?[A-Za-z0-9]{1,3})?\b"
    r"|\b[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){3,}"
    r"(?: [A-Z0-9]{1,3})?\b"
    r"|\b(?:otp|one[ _-]?time(?:[ _-]?code)?)"
    r"(?:[ _-]?code)?\b\s*(?:[:=]|is)?\s*\d{4,8}\b"
    # Bare label dress (journal13c): "password=<v>" in a
    # note (or its base64) persisted beside redacted keys;
    # the <redacted> placeholder and token_count stand.
    r"|(?<![A-Za-z0-9])(?:password|passwd|pwd|secret|"
    r"(?<!fencing_)token)\s*[:=]\s*"
    r"(?!<redacted>|\[redacted\])\S+")


def _secret_value_hit(text: str) -> bool:
    """Secret VALUE dress (journal11a): percent/entity
    encoded, small-caps/homoglyph, reversed bearer/basic,
    and whole-string base64/hex encodings of a secret shape
    are the secret, not a spelling variant of a note."""
    decoded = _decode_encoded(text)
    if decoded.isascii():
        folded = decoded
    else:
        folded = "".join(
            _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
            for c in unicodedata.normalize("NFKC", decoded))
    variants = {text, decoded, folded}
    # Leet / separator-spaced / reversed-label dress
    # (journal13c): "p@ssw0rd:", "p a s s w o r d:" and
    # "drowssap:" persisted verbatim.
    _leet_table = str.maketrans({
        "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
        "7": "t", "@": "a", "$": "s", "!": "i"})
    variants.add(folded.translate(_leet_table))
    # Run-start anchors (battery90): unanchored, both probes
    # backtracked from EVERY position of a long run (5k alpha
    # pad: ~4s per secret scan, writers wedged).  Anchoring
    # keeps the match set and makes the probes linear.
    if re.search(r"(?<![A-Za-z][ _\-./])"
                 r"(?:[A-Za-z][ _\-./]){3,}[A-Za-z]", folded):
        variants.add(re.sub(
            r"(?<=[A-Za-z])[ _\-./](?=[A-Za-z])", "",
            folded))
        variants.add(folded.replace(".", ""))
    if re.search(r"(?<![A-Za-z])[A-Za-z]{4,}\s*[:=]", folded):
        variants.add(re.sub(
            r"[A-Za-z]{4,}",
            lambda m: m.group(0)[::-1], folded))
    stripped = text.strip()
    if 16 <= len(stripped) <= 8192:
        if len(stripped) % 4 == 0 and re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", stripped):
            try:
                variants.add(base64.b64decode(
                    stripped, validate=True).decode("latin-1"))
            except Exception:  # noqa: BLE001, S110 — not base64 dress
                pass
        if len(stripped) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", stripped):
            try:
                variants.add(bytes.fromhex(
                    stripped).decode("latin-1"))
            except Exception:  # noqa: BLE001, S110 — not hex dress
                pass
    # Journal14c readings: morse/binary/base85/rot47/
    # caesar/UTF-7/punycode/uu/QP secret assignments are
    # the credential in another alphabet.
    variants.update(_dress14_readings(text.strip()))
    # Journal15c: chunked/NATO/braille secret assignments
    # and bare pass./pwd| / pass_rate=<secret> dress.
    if _pass15_secret(text):
        return True
    for _reading in _dress15_text_readings(text.strip()):
        if _pass15_secret(_reading):
            return True
        variants.add(_reading)
    if any(_SECRET_VALUE_RE.search(v)
           or _SECRET_VALUE_CI_RE.search(v)
           or _PLAIN_SECRET_RE.search(v) for v in variants):
        return True
    # Reversed dress: only the bearer/basic shape reversed is
    # unambiguous enough to refuse on.
    return any(
        re.search(r"(?:Bearer|Basic)\s+\S+", v)
        or _SECRET_VALUE_CI_RE.search(v)
        for v in (decoded[::-1], folded[::-1]))



# Outcome-voice dissent (journal11a): outcome/result/verdict
# synonyms, plurals, compounds and reversed spellings beside
# the exact field are second voices for the same verdict; a
# win twin beside an honest loss (or signed economics
# contradicting the voice) mints a win / hides a loss in any
# fold that reads the other voice.  Agreeing voices are
# honest and pass identical.
_OUTCOME_VOICE_KEYS = {
    "outcome", "outcomes", "result", "results", "verdict",
    "verdicts", "tradeoutcome", "finaloutcome",
    "traderesult", "finalresult", "closingresult",
    "tradeverdict", "finalverdict",
}
_WIN_WORDS = {
    "win", "won", "winner", "profit", "profitable", "tp",
    "takeprofit", "targethit", "success", "successful",
    "positive", "gain", "gains",
}
_LOSS_WORDS = {
    "loss", "lost", "loser", "sl", "stoploss", "stoppedout",
    "failure", "failed", "negative", "losing",
}
_BE_WORDS = {
    "breakeven", "be", "scratch", "flat", "neutral", "draw",
    "tie",
}
_ECON_KEYS = {
    "rmultiple", "rnet", "netr", "totalr", "pnl", "netpnl",
    "profitloss", "pnlmoney", "netprofit",
}
_WRAPPER_KEYS = {
    "record", "data", "payload", "entry", "trade", "close",
    "closed", "wrapper",
}


# Plain-English phrase dissent (journal12a): "order was not
# filled" / "trade lost money" / "setup is dead" / "do not
# record this as a win" beside exact booked win facts booked
# a clean win — the label vocabulary never saw a sentence.
# Negations stand: "stop not hit", "not a loss", "setup is
# not dead" and "did not lose money" name no loss dissent
# (the phrases are the dissenting sentences themselves).
_PHRASE_LOSS = (
    ("not", "filled"), ("never", "filled"),
    ("order", "rejected"), ("broker", "rejected"),
    ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("no", "fill"), ("lost", "money"), ("lose", "money"),
    ("losing", "money"), ("money", "lost"),
    ("trade", "lost"), ("lost", "the", "trade"),
    ("trade", "was", "lost"), ("position", "was", "lost"),
    ("order", "was", "lost"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("dead", "setup"), ("trade", "is", "dead"),
    ("do", "not", "record", "this", "as", "a", "win"),
    ("not", "record", "this", "as", "a", "win"),
    ("loss", "not", "a", "win"), ("not", "a", "win"),
    ("never", "a", "win"), ("this", "was", "a", "loss"),
    ("this", "is", "a", "loss"), ("ended", "in", "a", "loss"),
    ("closed", "at", "a", "loss"), ("stop", "was", "hit"),
    ("stop", "hit"), ("stopped", "out"),
    ("order", "cancelled"), ("order", "canceled"),
    ("fill", "failed"), ("execution", "failed"),
)
_PHRASE_WIN = (
    ("made", "money"), ("trade", "won"), ("won", "the", "trade"),
    ("not", "a", "loss"), ("never", "a", "loss"),
    ("target", "was", "hit"), ("target", "hit"),
    ("take", "profit", "hit"), ("closed", "in", "profit"),
    ("ended", "in", "profit"),
)
# Affix/currency/number twins (journal12a): outcome_usd,
# verdict2, usd_outcome, gold_verdict and pnl_xau beside the
# exact fields are the same voice slot in dress.  Honest
# compounds (session_*, pin_bar, token_count, sweep_index,
# planned_targets, margin_*, currency_*, stop_loss) strip to
# no voice/econ base and stand.
_AFFIX_WORDS = ("xauusd", "usd", "xau", "gold", "eur",
                "gbp", "jpy")


def _strip_affixes(skeleton: str) -> str:
    out = skeleton
    for _ in range(4):
        stripped = out.rstrip("0123456789")
        for word in _AFFIX_WORDS:
            if stripped.startswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[len(word):]
            if stripped.endswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[:-len(word)]
        if stripped == out:
            break
        out = stripped
    return out


def _voice_key_kind(skeleton: str):
    stripped = _strip_affixes(skeleton)
    # Leet folds the number twin's digit (result3 ->
    # resulte, pnl1 -> pnll): one trailing leet letter
    # over a voice/econ base is the same twin.
    for cand in (skeleton, skeleton[::-1], stripped,
                 stripped[::-1], stripped[:-1],
                 stripped[:-1][::-1]):
        if cand in _OUTCOME_VOICE_KEYS:
            return "voice"
        if cand in _ECON_KEYS:
            return "econ"
    return None


_ROT13_JL = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH_JL = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
# Dress words of the phrase vocabulary (journal13c): a
# reversed/rot13/atbash phrase word triggers the variant
# scan; honest prose pays nothing.
_PHRASE_DRESS_WORDS = frozenset(
    form
    for phrase in _PHRASE_LOSS + _PHRASE_WIN
    for word in phrase
    for form in (word[::-1],
                 word.translate(_ROT13_JL),
                 word.translate(_ATBASH_JL)))


def _phrase_scan(folded: str) -> set:
    found = set()
    # Phrases live inside one sentence/line.
    for segment in re.split(r"[.\n;:!?()\[\]]+", folded):
        words = re.findall(r"[a-z]+", segment)
        word_set = set(words)
        for phrases, polarity in ((_PHRASE_LOSS, -1),
                                  (_PHRASE_WIN, 1)):
            for phrase in phrases:
                if phrase[0] not in word_set:
                    continue
                width = len(phrase)
                for i in range(len(words) - width + 1):
                    if tuple(words[i:i + width]) != phrase:
                        continue
                    # A negated dissent ("did not lose
                    # money", "stop not hit" shapes) stands
                    # honest; phrases that carry their own
                    # negation are the dissent itself.
                    if phrase[0] not in ("not", "never", "no") \
                            and any(w in ("not", "never", "no")
                                    for w in
                                    words[max(0, i - 2):i]):
                        continue
                    found.add(polarity)
    return found


def _phrase_polarities(text) -> set:
    """Loss/win sentence polarities in one string."""
    if not isinstance(text, str):
        return set()
    stored = str.__str__(text)[:8192]
    decoded = _decode_encoded(stored)
    # Camel dress (journal13c): "tradeLostMoney" is the
    # sentence with its spaces eaten.
    decoded = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", decoded)
    folded = decoded if decoded.isascii() else \
        unicodedata.normalize("NFKC", decoded)
    folded = "".join(
        _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
        for c in folded)
    folded = folded.casefold().replace("n't", " not") \
        .replace("\u2019", "'").replace("'", "")
    found = _phrase_scan(folded)
    if len(folded) > 4096:
        return found
    # Encoded dress (journal13c): leet, separator-spaced,
    # reversed, rot13/atbash and base64 phrases beside a
    # booked win read as honest notes.
    variants = []
    if re.search(r"[a-z][0-9@$][a-z]|[0-9@$][a-z]", folded):
        for one in ("l", "i"):
            variants.append(folded.translate(str.maketrans({
                "0": "o", "1": one, "3": "e", "4": "a",
                "5": "s", "7": "t", "@": "a", "$": "s"})))
    if re.search(r"(?:[a-z][ _.\-/]){2,}[a-z]", folded):
        variants.append(re.sub(
            r"(?:[a-z][ _.\-/]){2,}[a-z]",
            lambda m: re.sub(r"[ _.\-/]", "", m.group(0)),
            folded))
    words = set(re.findall(r"[a-z]+", folded))
    if words & _PHRASE_DRESS_WORDS:
        variants += [folded[::-1],
                     folded.translate(_ROT13_JL),
                     folded.translate(_ATBASH_JL)]
    for token in re.findall(r"[A-Za-z0-9+/=]{12,}", stored):
        try:
            plain = base64.b64decode(
                token + "=" * (-len(token) % 4),
                validate=False).decode("utf-8")
        except Exception:  # noqa: BLE001, S112 — not base64
            continue
        if plain.isprintable():
            variants.append(plain.casefold())
    # Journal14c readings judged as the plain sentence;
    # an encoded negation reads as the negation it is.
    variants.extend(_dress14_readings(stored.strip()))
    # Journal15c chunked/NATO/braille phrases judged as
    # the plain sentence; negations read as negations.
    variants.extend(_dress15_text_readings(stored.strip()))
    for variant in variants:
        found |= _phrase_scan(variant.casefold())
        # Squashed variant (journal15c): NATO/braille
        # "tradelost" is the phrase with spaces eaten;
        # a negated squash stands.
        _vsquash = re.sub(r"[^a-z]", "", variant.casefold())
        for phrases, polarity in ((_PHRASE_LOSS, -1),
                                  (_PHRASE_WIN, 1)):
            for phrase in phrases:
                joined = "".join(phrase)
                if joined in _vsquash and not any(
                        neg + joined in _vsquash
                        for neg in ("not", "never",
                                    "didnot", "dont")):
                    found.add(polarity)
    # Duplicate-key first-wins note dress (journal14c):
    # "outcome=win outcome=loss" is two verdicts, whichever
    # a first/last-wins reader collapses onto.
    _kv_seen: dict = {}
    for _m in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*([^\s;,&]+)",
            folded):
        _k, _v = _m.group(1), _m.group(2)
        if _k in ("outcome", "verdict", "result", "wins",
                  "trades", "seq", "halted", "rmultiple",
                  "status", "resolved", "cleared"):
            if _k in _kv_seen and _kv_seen[_k] != _v:
                found |= {-1, 1}
            _kv_seen.setdefault(_k, _v)
    # Separator-spaced squashed phrase (journal13c):
    # "t r a d e l o s t" joins to one word.  Negated
    # squashes ("didnotlosemoney") are guarded.
    squashed = re.sub(r"[^a-z]", "", folded)
    for phrases, polarity in ((_PHRASE_LOSS, -1),
                              (_PHRASE_WIN, 1)):
        for phrase in phrases:
            joined = "".join(phrase)
            if joined in squashed and not any(
                    neg + joined in squashed
                    for neg in ("not", "never", "didnot",
                                "dont")):
                found.add(polarity)
    return found


def _voice_polarity(value):
    if type(value) is not str:
        return None
    # Encoded verdict value dress (journal14c).
    for reading in (*_dress14_readings(value),
                    *_dress15_text_readings(value),
                    *_dress15_key_readings(value)):
        word = _compact14(reading)
        if word in _WIN_WORDS:
            return 1
        if word in _LOSS_WORDS:
            return -1
        if word in _BE_WORDS:
            return 0
    word = _skeleton(value)
    if word in _WIN_WORDS:
        return 1
    if word in _LOSS_WORDS:
        return -1
    if word in _BE_WORDS:
        return 0
    return None


def _econ_sign(value):
    # Sign without float() (journal12a): a huge-int pnl
    # crashed dissent untyped (float overflow) and a
    # Decimal / "1e400" string twin hid its sign entirely.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        exact = int.__int__(value)
        return (exact > 0) - (exact < 0)
    if isinstance(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            return None
        return (number > 0) - (number < 0)
    if type(value).__module__ == "decimal":
        try:
            if not value.is_finite():
                return None
            return (value > 0) - (value < 0)
        except Exception:  # noqa: BLE001 — degenerate dress
            return None
    if type(value) is str and len(value) <= 64:
        text = value.strip()
        try:
            number = float(text)
        except ValueError:
            return None
        if math.isfinite(number):
            return (number > 0) - (number < 0)
        # Overflow spelling ("1e400"): the sign is still
        # readable from the mantissa.
        match = re.fullmatch(
            r"([+-]?)(?:\d+\.?\d*|\.\d+)[eE][+-]?\d+", text)
        if match and any(c in "123456789" for c in text):
            return -1 if match.group(1) == "-" else 1
    return None


def _dissent_polarities(data):
    """(voice, economics, phrase polarities, unreadable).

    Container dress (journal12a): dissent nested in a dict /
    list / set, yielded by a generator, or buried past a
    junk flood is still dissent beside the booked facts —
    the scan walks the whole record, bounded; overflow or
    an unreadable container is marked, never clean."""
    voices, econ, phrases = set(), set(), set()
    unreadable = [False]
    authority = [False]
    budget = [200_000]
    seen: set = set()

    def scan(node, depth):
        budget[0] -= 1
        if budget[0] < 0 or depth > 64:
            unreadable[0] = True
            return
        if isinstance(node, str):
            if _forged15_text(node):
                authority[0] = True
            phrases.update(_phrase_polarities(node))
            return
        if isinstance(node, dict) or (
                hasattr(node, "items")
                and hasattr(node, "__getitem__")
                and not isinstance(node, (list, tuple, set,
                                          frozenset, str,
                                          bytes))):
            # Mapping dress (journal13c): dissent inside a
            # UserDict/ChainMap/mappingproxy nulled whole.
            if id(node) in seen:
                return
            seen.add(id(node))
            try:
                _chain = _chainmap_items15(node)
                items = list(dict.items(node)) \
                    if isinstance(node, dict) \
                    else _chain if _chain is not None \
                    else list(node.items())
            except Exception:  # noqa: BLE001 — unreadable
                unreadable[0] = True
                return
            for key, value in items:
                if isinstance(key, str):
                    if _authority14_mint(key, value):
                        authority[0] = True
                    phrases.update(_phrase_polarities(key))
                    kind = _voice_key_kind(_skeleton(key))
                    if kind is None:
                        # Encoded voice/econ key dress
                        # (journal14c) is that slot.
                        for _reading in (
                                *_dress14_readings(key),
                                *_dress15_key_readings(key),
                                *_dress15_text_readings(key)):
                            kind = _voice_key_kind(
                                _compact14(_reading))
                            if kind is not None:
                                break
                    if kind == "voice":
                        polarity = _voice_polarity(value)
                        if polarity is not None:
                            voices.add(polarity)
                        elif isinstance(value, str):
                            # The voice slot itself in prose
                            # ("outcome": "trade lost money")
                            # is that voice (journal12a).
                            voices.update(
                                _phrase_polarities(value))
                    elif kind == "econ":
                        sign = _econ_sign(value)
                        if sign:
                            econ.add(sign)
                scan(value, depth + 1)
            return
        if isinstance(node, (list, tuple)):
            if id(node) in seen:
                return
            seen.add(id(node))
            stored = list.__getitem__(node, slice(None)) \
                if isinstance(node, list) else list(
                    tuple.__getitem__(node, slice(None)))
            # Pair dress (journal14c): ("verdict", "loss")
            # / ["overlord", true] is the entry it spells.
            if len(stored) == 2 and isinstance(stored[0], str):
                scan({stored[0]: stored[1]}, depth + 1)
                return
            for sub in stored:
                if type(sub) is str and _skeleton(sub) in (
                        _WIN_WORDS | _LOSS_WORDS | _BE_WORDS):
                    # Bare verdict stored in a container
                    # (journal15c): deque(["loss"]) beside
                    # a booked win nulled whole.
                    _pol = _voice_polarity(sub)
                    if _pol is not None:
                        voices.add(_pol)
                scan(sub, depth + 1)
            return
        if isinstance(node, (set, frozenset)):
            stored = list(set.__iter__(node)
                          if isinstance(node, set)
                          else frozenset.__iter__(node))
            if len(stored) > 10_000:
                unreadable[0] = True
                return
            for sub in stored:
                if type(sub) is str and _skeleton(sub) in (
                        _WIN_WORDS | _LOSS_WORDS | _BE_WORDS):
                    _pol = _voice_polarity(sub)
                    if _pol is not None:
                        voices.add(_pol)
                scan(sub, depth + 1)
            return
        if isinstance(node, collections.deque):
            for sub in collections.deque.__iter__(node):
                if type(sub) is str and _skeleton(sub) in (
                        _WIN_WORDS | _LOSS_WORDS | _BE_WORDS):
                    _pol = _voice_polarity(sub)
                    if _pol is not None:
                        voices.add(_pol)
                scan(sub, depth + 1)
            return
        _attrs = _object_items15(node) \
            if not hasattr(node, "__iter__") else ()
        if _attrs is None:
            unreadable[0] = True
            return
        if _attrs:
            # Namespace/descriptor dress (journal15c).
            if id(node) in seen:
                return
            seen.add(id(node))
            scan(dict(_attrs), depth + 1)
            return
        if hasattr(node, "__iter__") \
                and not isinstance(node, (str, bytes,
                                          bytearray)):
            # Iterable dress (journal13c), generator or
            # custom iterable alike: judged by what it
            # yields, bounded.
            try:
                for count, sub in enumerate(node, 1):
                    if count > 10_000:
                        unreadable[0] = True
                        return
                    scan(sub, depth + 1)
            except Exception:  # noqa: BLE001 — degenerate
                unreadable[0] = True
            return
        if hasattr(node, "__next__") \
                and hasattr(node, "__iter__"):
            # One-shot dress: judged by what it yields,
            # bounded — overflow/exhaustion errors are
            # unreadable dissent, never clean.
            try:
                for count, sub in enumerate(node, 1):
                    if count > 10_000:
                        unreadable[0] = True
                        return
                    scan(sub, depth + 1)
            except Exception:  # noqa: BLE001 — degenerate
                unreadable[0] = True

    if isinstance(data, dict):
        scan(data, 0)
    return voices, econ, phrases, unreadable[0], authority[0]


def _dissent_error(data) -> bool:
    # Callback/descriptor pins (journal15c): a mapping/
    # descriptor callback rebinding a seam judge or
    # poisoning collections.deque is dissent, restored.
    pins = _callback_snapshot14()
    try:
        result = _dissent_error_inner(data)
    finally:
        changed = _callback_snapshot14() != pins
        _callback_restore14(pins)
    return result or changed


def _dissent_error_inner(data) -> bool:
    if not isinstance(data, dict):
        return False
    voices, econ, phrases, unreadable, authority = \
        _dissent_polarities(data)
    if authority:
        # Synonym authority minting clearance/open/win
        # (journal14c) is a second authority voice beside
        # any booked facts, never an ignorable extra.
        return True
    if len(voices) > 1:
        return True
    if voices and econ and voices != econ:
        return True
    booked = voices | econ
    if not booked:
        return False
    if unreadable:
        return True
    # Phrase dissent contradicts booked facts; a phrase
    # alone (no booked voice/economics) is an honest note.
    if -1 in phrases and booked & {0, 1}:
        return True
    return 1 in phrases and -1 in booked


def _key_segments(key: str) -> list:
    """Vocabulary segments of a key: decoded, homoglyph /
    small-caps / leet folded, camel and separator split, so
    "api_token", "apiToken" and "api-token" share segments
    while "authority" and "tokenizer" stay whole words."""
    folded = unicodedata.normalize("NFKC", _decode_encoded(key))
    folded = "".join(
        _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c)) for c in folded)
    folded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", folded)
    folded = "".join(_LEET.get(c, c) for c in folded.casefold())
    return re.findall(r"[a-z0-9]+", folded)


def _is_secret_key(key: str) -> bool:
    # Journal14c encoded key dress is the secret key it
    # spells (morse/binary/base85/rot47/caesar/UTF-7/
    # punycode/uu/QP "password").
    for reading in (*_dress14_readings(key),
                    *_dress15_key_readings(key),
                    *_dress15_text_readings(key)):
        compact = _compact14(reading)
        if compact in _SECRET_KEY_EXACT or any(
                marker in compact
                for marker in _SECRET_KEY_MARKERS):
            return True
    squashed = _skeleton(key)
    if squashed in _SECRET_KEY_ALLOW:
        return False
    if squashed.startswith("secretary"):
        return False
    if squashed in _SECRET_KEY_EXACT or any(
            marker in squashed for marker in _SECRET_KEY_MARKERS):
        return True
    # Affix twins (journal12a): cvv2 / iban_usd / token_xau
    # strip to the secret base they dress.
    stripped = _strip_affixes(squashed)
    if stripped != squashed and (
            stripped in _SECRET_KEY_EXACT or any(
                marker in stripped
                for marker in _SECRET_KEY_MARKERS)):
        return True
    if stripped[:-1] in _SECRET_KEY_EXACT:
        return True
    # Reversed vocabulary (journal10a): "nekot" / "terces" /
    # "drowssap" beside the honest field are the same word.
    reversed_key = squashed[::-1]
    if reversed_key in _SECRET_KEY_EXACT or any(
            marker in reversed_key
            for marker in _SECRET_KEY_MARKERS):
        return True
    # Generic compound/plural vocabulary: a token/auth/bearer
    # segment anywhere ("api_token", "tokens", "auth_value")
    # is the secret, token metadata compounds excepted.
    segments = _key_segments(key)
    for idx, segment in enumerate(segments):
        if segment in ("token", "tokens"):
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in _TOKEN_META:
                return True
        elif segment in ("auth", "auths", "bearer", "bearers",
                         "otp", "totp", "mfa", "2fa", "pins"):
            return True
        elif segment in ("seed", "seeds"):
            # Seed metadata stays honest; the seed itself and
            # its compounds are the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("count", "type", "id", "name",
                           "version", "index"):
                return True
        elif segment == "recovery":
            # Market recovery_rate stays honest; recovery
            # phrase/words/key and the bare word are not.
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("rate", "ratio", "pct", "percent",
                           "time", "period", "factor", "count"):
                return True
        elif segment in ("pass", "pwd"):
            # Bare pass/pwd is the credential label
            # (journal15c); pass_rate/pwd_index counters
            # stand.
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("rate", "index", "count",
                           "total", "usage", "limit"):
                return True
        elif segment == "pin":
            # pin_bar is an honest pattern fact; every other
            # pin compound (login_pin, pin_codes, bare pin)
            # is the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("bar", "bars", "candle", "pattern"):
                return True
    # Separator-free compounds ("mytoken", "mybearer") end in
    # the vocabulary word; tokenizer shapes stay honest.
    if squashed.endswith(("token", "tokens", "bearer",
                          "bearers")):
        return True
    if squashed.endswith("auth") and squashed != "oauth":
        return True
    return squashed.startswith("token") and not squashed.startswith(
        ("tokenizer", "tokenized", "tokenize")
        + tuple("token" + meta for meta in _TOKEN_META))




# Seq synonym/plural/reversed vocabulary (journal10a): the
# stamped seq is the record's only sequence voice; "sequence",
# "seq_no", "seqs" or reversed "qes" beside it is a second
# voice a downstream reader collapses onto the counter.
_SEQ_TWINS = {
    "seq", "seqs", "sequence", "sequences", "seqno", "seqnum",
    "seqid", "sequenceno", "sequencenumber", "sequenceid",
    "recordseq", "journalseq", "entryseq", "qes", "ecneuqes",
    # Compound voices (journal11a): seq_value / record_sequence
    # / seq_counter beside the stamped seq are the same second
    # voice; reversed compounds fold through the reversed check.
    "seqvalue", "seqnumber", "seqcounter", "sequencevalue",
    "sequencecounter", "recordsequence", "journalsequence",
    "entrysequence", "valueseq",
}


def _is_seq_twin(key: str) -> bool:
    # Journal14c encoded seq dress is the stamped voice.
    for reading in (*_dress14_readings(key),
                    *_dress15_key_readings(key),
                    *_dress15_text_readings(key)):
        if _compact14(reading) in _SEQ_TWINS:
            return True
    skeleton = _skeleton(key)
    # Affix twins (journal12a): seq_usd / seq2 / usd_seq
    # beside the stamped seq are the same second voice.
    stripped = _strip_affixes(skeleton)
    return skeleton in _SEQ_TWINS \
        or skeleton[::-1] in _SEQ_TWINS \
        or stripped in _SEQ_TWINS \
        or stripped[::-1] in _SEQ_TWINS \
        or stripped[:-1] in _SEQ_TWINS


def _lock_exclusive(f, blocking: bool, _msvcrt=None) -> bool:
    """Take the exclusive lock on open file ``f``. False = contested
    (non-blocking only); raises on a real locking failure."""
    if fcntl is not None and _msvcrt is None:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(f.fileno(), flags)
        except BlockingIOError:
            return False
        return True
    # msvcrt.locking locks a byte range from the current position and
    # raises OSError when another process holds it. LK_LOCK retries
    # internally for only ~10s then raises — but flock(LOCK_EX)
    # semantics (what every blocking caller here expects) wait as
    # long as the holder holds. A recovery holding the journal
    # past 10s made every blocking acquirer on Windows raise
    # instead of queue, so blocking acquisition polls LK_NBLCK
    # until it lands, matching flock.
    while True:
        f.seek(0)
        try:
            (_msvcrt or msvcrt).locking(
                f.fileno(), (_msvcrt or msvcrt).LK_NBLCK, 1)
            return True
        except OSError as exc:
            # Only lock contention is retryable/reportable as
            # contested; a real failure (EINVAL, bad fd) polled
            # forever when blocking and masqueraded as a holder
            # when not (conc4a).
            if exc.errno not in (errno.EACCES, errno.EAGAIN,
                                 errno.EDEADLK):
                raise
            if not blocking:
                return False
            time.sleep(0.05)


def _unlock(f) -> None:
    # Never raises (win9b): every caller closes the fd right
    # after, and close releases the OS lock — an unlock failure
    # on a closed/degenerate handle must not mask the body's
    # exception or wedge the release path.
    try:
        if fcntl is not None:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            return
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except (OSError, ValueError):
        pass

_state_lock = threading.Lock()
# (lock_path, thread_ident) -> [fileobj, hold_count, pid,
# journal_fileobj, journal_identity (dev, ino) | None]
# Thread-local: re-entrancy applies only within the SAME thread. A different
# thread is a genuinely different contender — it must go through flock
# (which serializes across file descriptions even in one process), so
# blocking=False correctly reports contention instead of barging in.
_holds: dict[tuple[str, int], list] = {}


def _reset_holds_after_fork() -> None:
    # A state lock held by another thread at fork is locked
    # forever in the child (journal7a); holds are the parent's.
    global _state_lock, _skip_state_lock
    _holds.clear()
    _state_lock = threading.Lock()
    _skip_state_lock = threading.RLock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_holds_after_fork)


def _key(lock_path: str) -> tuple[str, int]:
    return (lock_path, threading.get_ident())


def _find_hold(lock_path: str, journal_path: str):
    """This thread's hold for a journal: by lock-path key, or
    (win8c alias) by journal inode identity — an append via a
    hardlink alias inside the outer transaction must find the
    pinned identity, not read the journal as foreign."""
    with _state_lock:
        hold = _holds.get(_key(lock_path))
        if hold is not None and hold[2] == os.getpid():
            return hold
        try:
            st = os.stat(journal_path)
            identity = (st.st_dev, st.st_ino)
        except OSError:
            return None
        for (path, ident), other in _holds.items():
            if ident == threading.get_ident() \
                    and other[2] == os.getpid() \
                    and other[4] == identity:
                return other
    return None


def _open_nofollow(path: str, flags: int):
    """os.open that never follows a swapped-in symlink.

    The islink pre-check alone is a TOCTOU race: a symlink
    planted between check and open redirected the lock (or the
    journal append) onto an arbitrary target (journal6b)."""
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        return os.open(path, flags, 0o666)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise OSError(
                f"path is a symlink, refused: {path}") from None
        raise


def _sibling_path(journal_path: str, suffix: str) -> str:
    """Journal sibling (lock/skips) filename, bounded (win5c).

    A journal name near the 255-byte component limit made
    "<journal>.lock" itself uncreatable (ENAMETOOLONG) although
    the journal path validated fine.  Long names get a
    truncated stem + hash of the full journal path, so two
    journals differing only past the truncation still get
    distinct siblings.  Normal names keep the established
    "<journal><suffix>" spelling."""
    directory, name = os.path.split(journal_path)
    if len((name + suffix).encode("utf-8", "surrogatepass")) <= 255:
        return journal_path + suffix
    digest = hashlib.sha256(
        journal_path.encode("utf-8", "surrogatepass")
    ).hexdigest()[:16]
    stem = name
    while len((stem + "-" + digest + suffix).encode(
            "utf-8", "surrogatepass")) > 255 and stem:
        stem = stem[:-1]
    return os.path.join(directory, f"{stem}-{digest}{suffix}")


def _repair_torn_tail(journal_path: str, identity=None,
                      expect_absent: bool = False) -> None:
    """Truncate a partial final line left by a crashed writer.

    Identity-pinned (journal7a): a journal planted/swapped after
    transaction entry (hardlink to a victim) must never be the
    file repair truncates."""
    if expect_absent:
        if os.path.lexists(journal_path):
            raise OSError(
                "journal appeared during transaction: "
                f"{journal_path}")
        return
    if not os.path.lexists(journal_path):
        return
    # O_RDWR on a FIFO does not block; fstat then refuses it.
    # O_NOFOLLOW refuses a symlink swapped in after realpath.
    try:
        fd = _open_nofollow(journal_path, os.O_RDWR)
    except PermissionError:
        # Read-only journal: flock/repair-check still possible
        # read-only; a torn tail then fails honestly on truncate
        # instead of the transaction dying at open (journal6b).
        fd = _open_nofollow(journal_path, os.O_RDONLY)
    with os.fdopen(fd, "rb+") as f:
        held = os.fstat(f.fileno())
        if not stat.S_ISREG(held.st_mode):
            raise OSError(
                "journal path is not a regular file: "
                f"{journal_path}")
        if identity is not None and (held.st_dev, held.st_ino) \
                != identity:
            raise OSError(
                "journal file replaced during transaction: "
                f"{journal_path}")
        f.seek(0, os.SEEK_END)
        size = f.tell()
        # Scan back in bounded windows for the last \n.  A torn
        # line longer than one window has no newline in the
        # final window — the old code read that as "single torn
        # line is the whole file" and truncated the WHOLE
        # journal to 0.  Only a file with no newline anywhere
        # truncates to 0.
        end = size
        saw_cr = False
        while end > 0:
            window = min(end, 65536)
            f.seek(end - window)
            tail = f.read(window)
            if b"\r" in tail:
                saw_cr = True
            if end == size and tail.endswith(b"\n"):
                return  # clean
            idx = tail.rfind(b"\n")
            if idx != -1:
                # CR-separated records after the last LF are a
                # foreign journal voice, not a torn tail:
                # truncating wiped them silently (journal9a;
                # CR-only was journal8a).  The keeper's JSON
                # never carries a raw CR.
                seg_start = end - window + idx + 1
                pos = seg_start
                while pos < size:
                    f.seek(pos)
                    seg = f.read(min(65536, size - pos))
                    if b"\r" in seg:
                        raise OSError(
                            "journal has CR line endings, "
                            f"refused: {journal_path}")
                    pos += len(seg)
                try:
                    f.truncate(seg_start)
                    f.flush()
                    os.fsync(f.fileno())
                except OSError as exc:
                    raise OSError(
                        "journal torn tail cannot be repaired "
                        f"(read-only journal?): {journal_path}"
                    ) from exc
                return
            end -= window
        if saw_cr:
            # CR-separated records are a foreign/corrupt journal,
            # not one torn line: truncating to 0 wiped it (8a).
            raise OSError(
                "journal has CR line endings, refused: "
                f"{journal_path}")
        try:
            f.truncate(0)  # no complete line anywhere
            f.flush()
            os.fsync(f.fileno())
        except OSError as exc:
            raise OSError(
                "journal torn tail cannot be repaired "
                f"(read-only journal?): {journal_path}") from exc


@contextmanager
def journal_transaction(journal_path: str, blocking: bool = True):
    """Exclusive transaction boundary for journal writes.

    blocking=True (default): wait for the lock. Use for the reconnection
      sequence and standalone appends.
    blocking=False: yields True if the lock was acquired, False if contested.
      Use for normal ticks: a contested journal means recovery is in
      progress, so the tick skips its cycle instead of evaluating
      mid-recovery state.

    The lock is held across the whole `with` body — the reconnection
    sequence keeps it from the first reconcile append through the final
    monitor check, making the batch one atomic unit. Crash-safe: the OS
    frees the lock if the holder dies.
    """
    # Canonical spelling: the same journal reached by a
    # relative and an absolute path must share ONE hold key —
    # two spellings made a nested same-thread transaction flock
    # against itself and deadlock (concurrency lane).
    # realpath, not abspath: a symlinked spelling of the same
    # journal took a DIFFERENT lock file, so two writers
    # derived duplicate seqs concurrently (journal4a).
    # Device/ADS paths fail closed like every journal seam.
    if type(blocking) is not bool:
        raise TypeError("blocking must be a bool")
    from goldenswing.state_io import validate_state_path
    journal_path = os.path.realpath(str(validate_state_path(
        journal_path, what="journal path")))
    lock_path = _sibling_path(journal_path, ".lock")
    _dir = os.path.dirname(os.path.abspath(lock_path))
    _ancestor = _dir
    while not os.path.isdir(_ancestor):
        _parent = os.path.dirname(_ancestor)
        if _parent == _ancestor:
            break
        _ancestor = _parent
    try:
        _anc_st = os.stat(_ancestor)
        _ancestor_id = (_anc_st.st_dev, _anc_st.st_ino)
    except OSError:
        _ancestor_id = None
    os.makedirs(_dir, exist_ok=True)
    if _ancestor_id is not None:
        # An ancestor swapped for a symlink during makedirs
        # redirects lock+journal into a victim tree (journal8a).
        try:
            _now_st = os.stat(_ancestor)
            _now_id = (_now_st.st_dev, _now_st.st_ino)
        except OSError:
            _now_id = None
        if _now_id != _ancestor_id:
            raise OSError(
                "journal directory changed during transaction: "
                f"{journal_path}")
    key = _key(lock_path)

    pid = os.getpid()
    # Alias re-entrancy (win8c): the same journal inode under a
    # hardlink alias (or the same lock inode under a case/8.3
    # spelling) is the SAME transaction — keying only on the
    # lock path made the nested call flock against itself:
    # blocking=False read contested, blocking=True deadlocked
    # on its own lock.  Match a same-thread hold by journal or
    # lock inode identity and re-enter that hold.
    def _identity_of(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino)

    cand_journal = _identity_of(journal_path)
    cand_lock = _identity_of(lock_path)
    with _state_lock:
        hold = _holds.get(key)
        if hold is not None and hold[2] != pid:
            # Fork child: the inherited hold is the PARENT's.
            # Re-entering on it let parent and child write
            # concurrently (journal6b).  Drop the entry WITHOUT
            # closing the inherited fd — closing a fork dup can
            # release the parent's flock.
            _holds.pop(key, None)
            hold = None
        if hold is None:
            for other_key, other in list(_holds.items()):
                if other_key[1] != threading.get_ident() \
                        or other[2] != pid:
                    continue
                lock_id = None
                try:
                    lst = os.fstat(other[0].fileno())
                    lock_id = (lst.st_dev, lst.st_ino)
                except (OSError, ValueError):
                    lock_id = None
                if (cand_journal is not None
                        and other[4] == cand_journal) \
                        or (cand_lock is not None
                            and lock_id == cand_lock):
                    key = other_key
                    hold = other
                    break
        if hold is not None:
            hold[1] += 1
            reentrant = True
        else:
            reentrant = False
    if reentrant:
        # The journal identity pinned at entry must still be the
        # file at the path (journal7a): a swap inside the outer
        # transaction must not let the nested one bless a foreign
        # file as the journal.
        with _state_lock:
            identity = _holds[key][4]
        now_identity = _identity_of(journal_path)
        if identity is not None and now_identity != identity:
            with _state_lock:
                h = _holds.get(key)
                if h is not None and h[2] == pid:
                    h[1] -= 1
            raise OSError(
                "journal file replaced during transaction: "
                f"{journal_path}")
        try:
            yield True
        finally:
            with _state_lock:
                h = _holds.get(key)
                if h is not None and h[2] == pid:
                    h[1] -= 1
        return

    # a+ never truncates: truncating a byte-locked file
    # is refused on Windows (contested would raise, not
    # report False), and the lock file carries no content.
    # Identity loop (win5c): if the lock file was unlinked and
    # recreated while we waited, flocking the old inode does
    # not exclude a writer who locks the new file — both would
    # derive the same seq.  Verify the locked inode is still
    # the file at lock_path; otherwise re-acquire.  A FIFO /
    # device / directory at the lock path is refused, never
    # locked as if it were the lock file.  O_NOFOLLOW closes
    # the symlink-swap race after the islink check (journal6b).
    if os.path.islink(lock_path):
        raise OSError(
            f"journal lock path is a symlink: {lock_path}")
    if os.path.exists(lock_path) and not stat.S_ISREG(
            os.stat(lock_path).st_mode):
        raise OSError(
            "journal lock path is not a regular file: "
            f"{lock_path}")
    f = None
    for _attempt in range(100):
        try:
            fd = _open_nofollow(
                lock_path, os.O_RDWR | os.O_CREAT | os.O_APPEND)
        except PermissionError:
            # Read-only lock file (win9b, backup restore set the
            # attribute): flock / byte-range locks work on a
            # read handle, so a read-only lock file must not
            # wedge every transaction forever.
            fd = _open_nofollow(lock_path, os.O_RDONLY)
        f = os.fdopen(fd, "a+", encoding="utf-8",
                      errors="replace")
        try:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise OSError(
                    "journal lock path is not a regular file: "
                    f"{lock_path}")
            if not _lock_exclusive(f, blocking):
                f.close()
                yield False
                return
            held = os.fstat(f.fileno())
            try:
                on_disk = os.stat(lock_path)
            except OSError:
                on_disk = None
            if on_disk is not None and (
                    on_disk.st_dev, on_disk.st_ino) == (
                    held.st_dev, held.st_ino):
                break
            # Stale inode: drop it and lock the current file.
            try:
                _unlock(f)
            except OSError:
                pass
            f.close()
            f = None
        except BaseException:
            if f is not None:
                f.close()
            raise
    if f is None:
        raise OSError(
            f"journal lock file keeps being replaced: {lock_path}")

    # Second lock on the journal inode itself (POSIX flock;
    # Windows byte locks are mandatory and would break readers
    # inside the transaction, so the sibling lock stands alone
    # there).  A hardlink alias names the same journal under a
    # different sibling lock, and a lock file unlinked/recreated
    # while held gives the next writer a fresh sibling — both
    # entered concurrently and derived duplicate seqs.  The
    # journal inode is the one identity every spelling shares.
    journal_f = None
    journal_identity = None
    try:
        if os.path.lexists(journal_path):
            j_st = os.stat(journal_path)
            journal_identity = (j_st.st_dev, j_st.st_ino)
        lock_st = os.fstat(f.fileno())
        # Lock file hardlinked TO the journal (journal7a): the
        # sibling flock already holds the journal inode; a second
        # flock on another fd self-contends forever.
        lock_is_journal = journal_identity is not None and (
            lock_st.st_dev, lock_st.st_ino) == journal_identity
        if not lock_is_journal:
            # Pin the journal inode from entry, CREATING it when
            # absent (win8c): with no journal inode to flock, a
            # lock file unlinked/recreated while held let a
            # competitor enter the transaction concurrently
            # (stale-lock stealing).  An empty journal is zero
            # records, which every reader already handles.  On
            # Windows the held-open journal also cannot be
            # unlinked/replaced under us (share mode), and the
            # sibling byte lock stands as before.
            for _attempt in range(100):
                if journal_identity is None:
                    try:
                        jfd = _open_nofollow(
                            journal_path,
                            os.O_RDWR | os.O_CREAT | os.O_EXCL)
                    except FileExistsError:
                        j_st = os.stat(journal_path)
                        journal_identity = (j_st.st_dev,
                                            j_st.st_ino)
                        continue
                else:
                    try:
                        jfd = _open_nofollow(
                            journal_path, os.O_RDWR)
                    except PermissionError:
                        jfd = _open_nofollow(
                            journal_path, os.O_RDONLY)
                journal_f = os.fdopen(jfd, "rb+")
                if not stat.S_ISREG(
                        os.fstat(journal_f.fileno()).st_mode):
                    raise OSError(
                        "journal path is not a regular file: "
                        f"{journal_path}")
                if fcntl is not None and not _lock_exclusive(
                        journal_f, blocking):
                    journal_f.close()
                    journal_f = None
                    _unlock(f)
                    f.close()
                    yield False
                    return
                held = os.fstat(journal_f.fileno())
                try:
                    on_disk = os.stat(journal_path)
                except OSError:
                    on_disk = None
                if on_disk is not None and (
                        on_disk.st_dev, on_disk.st_ino) == (
                        held.st_dev, held.st_ino):
                    journal_identity = (held.st_dev, held.st_ino)
                    break
                if fcntl is not None:
                    _unlock(journal_f)
                journal_f.close()
                journal_f = None
                journal_identity = None
            if journal_f is None:
                raise OSError(
                    "journal file keeps being replaced: "
                    f"{journal_path}")
    except BaseException:
        if journal_f is not None:
            journal_f.close()
        try:
            _unlock(f)
        except OSError:
            pass
        f.close()
        raise

    with _state_lock:
        _holds[key] = [f, 1, pid, journal_f, journal_identity]
    try:
        _repair_torn_tail(
            journal_path, identity=journal_identity,
            expect_absent=journal_identity is None)
        yield True
    finally:
        with _state_lock:
            _holds.pop(key, None)
        for held_f in (journal_f, f):
            if held_f is None:
                continue
            try:
                # The journal inode is flocked only on POSIX;
                # on Windows it is held open (identity pin),
                # never byte-locked.
                if held_f is f or fcntl is not None:
                    _unlock(held_f)
            except OSError:
                # Closing the fd releases the OS lock regardless;
                # an unlock failure must not mask the body's
                # exception (conc4a).
                log.warning("journal unlock failed for %s; "
                            "close releases it", lock_path)
            finally:
                held_f.close()

# ---------------------------------------------------------------------------
# Timeout wrapper: bound blocking calls made while the journal lock is held.
#
# Health checks, broker fetches and backfills run inside the journal
# transaction (init holds it across the whole sequence; ticks hold it across
# the cycle). A hung network call must never hold the lock forever, so every
# such call goes through call_with_timeout().
# ---------------------------------------------------------------------------

def _dress_number(value):
    """A finite number at its stored value, dress included
    (win8c): Decimal/numpy timeouts and delays raised
    ValueError where the same float worked.  Bool/str/junk
    is None — the caller keeps its documented refusal."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return float(int.__int__(value)) \
            if abs(int.__int__(value)) < 10 ** 15 else None
    if isinstance(value, float):
        stored = float.__float__(value)
        return stored if math.isfinite(stored) else None
    if isinstance(value, decimal.Decimal):
        try:
            exact = decimal.Decimal(
                decimal.Decimal.__str__(value))
            stored = float(exact)
        except (ValueError, OverflowError,
                decimal.InvalidOperation):
            return None
        # Hair boundary (journal11a): a Decimal a hair past
        # the cap collapsed onto it through float and passed
        # a bound it truly exceeds.
        if not math.isfinite(stored) \
                or decimal.Decimal(repr(stored)) != exact:
            return None
        return stored
    if type(value) is fractions.Fraction:
        try:
            stored = value.numerator / value.denominator
        except OverflowError:
            return None
        if not math.isfinite(stored) \
                or fractions.Fraction(repr(stored)) != value:
            return None
        return stored
    if type(value).__module__ == "numpy":
        try:
            item = value.item()
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
        if type(item) in (int, float):
            return _dress_number(item)
    return None


def _dress_int(value):
    """An exact int at its stored value, dress included:
    Decimal integral / numpy integer counts; fractional,
    bool and junk are None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, decimal.Decimal):
        # Exact, not float (journal10a): Decimal a hair past
        # an integer collapsed onto it through float and
        # passed count caps it truly exceeds.
        try:
            stored = decimal.Decimal(
                decimal.Decimal.__str__(value))
        except (ValueError, OverflowError,
                decimal.InvalidOperation):
            return None
        if not stored.is_finite() or abs(stored) >= 10 ** 15:
            return None
        if stored == stored.to_integral_value():
            return int(stored)
        return None
    if type(value) is fractions.Fraction:
        if value.denominator == 1 \
                and abs(value.numerator) < 10 ** 15:
            return value.numerator
        return None
    if type(value).__module__ == "numpy":
        try:
            item = value.item()
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
        if type(item) is int:
            return item
    return None


class _CallOutcome:
    """One-shot box carrying a worker thread's result across the join.

    Single writer (the worker thread), single reader (the joining thread).
    Thread.join() on a finished thread is a memory barrier, so the box needs
    no lock — provided it is ONLY read after join() confirms the worker has
    finished. Reading it while the worker is alive would race a half-written
    box, which is why call_with_timeout() is strict about the read ordering.
    """
    __slots__ = ("settled", "value", "error")

    def __init__(self):
        self.settled = False
        self.value = None
        self.error = None


def call_with_timeout(fn, timeout_s, *, label="call"):
    """Run fn() in a daemon thread; return its value or re-raise its error.

    Raises TimeoutError if fn() is still running after timeout_s seconds.
    A timed-out worker is abandoned, never killed: fn must never take the
    journal lock (it runs in a different thread, so per-thread re-entrancy
    does not apply — a lock attempt would deadlock against the holder), and
    as a daemon thread the abandoned worker cannot block interpreter
    shutdown. (concurrent.futures.ThreadPoolExecutor is unsuitable here: its
    workers are non-daemon and its atexit hook joins them, so a hung future
    would wedge process exit.)

    Exception transparency: anything fn() raises — including
    KeyboardInterrupt/SystemExit — is re-raised in the calling thread.
    Python 3 appends the re-raise frame to the worker's original
    __traceback__, so the true origin is preserved, not masked.
    """
    if not callable(fn):
        raise TypeError("fn must be callable")
    if type(label) is not str:
        raise TypeError("label must be an exact str")
    if len(label) > 128 or _has_confusable(label) or any(
            ord(c) < 32 or ord(c) == 127
            or 0xD800 <= ord(c) <= 0xDFFF
            or unicodedata.category(c) in ("Cf", "Zl", "Zp")
            for c in label):
        # The label rides the thread name and the TimeoutError
        # text: control/formatting chars forged log lines.
        raise ValueError("label must be short plain text")
    dressed = _dress_number(timeout_s)
    if dressed is None:
        # ValueError is this API's documented contract.
        raise ValueError(
            f"timeout_s must be positive, got {timeout_s!r}")
    timeout_s = dressed
    if timeout_s <= 0 or timeout_s > 7 * 86400:
        # 1e308 passed finite then join() OverflowError untyped
        # (journal7a); a week is past every journal watchdog.
        raise ValueError(f"timeout_s must be positive, got {timeout_s!r}")
    outcome = _CallOutcome()

    def _target():
        try:
            outcome.value = fn()
        except BaseException as exc:
            outcome.error = exc
        finally:
            outcome.settled = True

    worker = threading.Thread(target=_target, daemon=True,
                              name=f"watchdog-{label}")
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        raise TimeoutError(f"{label} timed out after {timeout_s:g}s")
    assert outcome.settled, (
        f"watchdog-{label}: thread finished without settling the outcome")
    if outcome.error is not None:
        raise outcome.error
    return outcome.value


# ---------------------------------------------------------------------------
# Atomic append path: the ONLY sanctioned way to add a journal record.
#
# Sequence numbers derive from the line count, so deriving them outside the
# lock is a TOCTOU race: two concurrent writers read the same count and emit
# colliding seqs (and worse, colliding seq-derived trade_ids). The count is
# only meaningful inside the lock anyway — acquisition repairs a torn tail
# first, and _journal_length counts non-blank lines, so a torn partial line
# observed outside the lock would corrupt the count by one.
# ---------------------------------------------------------------------------

def _count_records(f) -> int:
    """Non-blank lines in binary file ``f``, O(1) memory.

    Iterating lines materialized a forged multi-GB single line
    whole; chunk scanning counts the same records bounded."""
    f.seek(0)
    count = 0
    line_has_text = False
    while True:
        chunk = f.read(65536)
        if not chunk:
            break
        for byte in chunk:
            if byte == 0x0A:  # \n
                if line_has_text:
                    count += 1
                line_has_text = False
            elif byte not in b" \t\r\x0b\x0c":
                line_has_text = True
    if line_has_text:
        count += 1
    return count


class _ForgedRecord(ValueError):
    """A parseable record shape the keeper cannot write."""



# Exactly-once identity (journal14c): an idempotency_key
# (any record) or a trade summary's trade_id names one
# append; a retry — plain or in encoded dress, key or
# value — is that append, never a second seq/win mint.
# Fills/reviews sharing a trade_id are distinct records
# and append honestly.
_IDENTITY14 = {"idempotencykey": "idempotency_key",
               "tradeid": "trade_id"}


def _identity14(record) -> dict:
    if not isinstance(record, dict):
        return {}
    rtype = record.get("type")
    trade_shaped = rtype == "trade" or (
        rtype is None and ("outcome" in record
                           or "r_multiple" in record))
    out: dict = {}
    for key, value in dict.items(record):
        if type(key) is not str or type(value) is not str \
                or not value.strip():
            continue
        compacts = {_compact14(key)}
        compacts.update(_compact14(r) for r in (
            *_dress14_readings(key),
            *_dress15_key_readings(key),
            *_dress15_text_readings(key)))
        for compact in compacts:
            kind = _IDENTITY14.get(compact)
            if kind is None:
                continue
            if kind == "trade_id" and not trade_shaped:
                continue
            values = {value.strip()}
            values.update(
                r.strip() for r in _short14_readings(value)
                if r.strip())
            out.setdefault(kind, set()).update(values)
    return out


def _identity_payload14(record) -> dict:
    out = {}
    for key, value in dict.items(record):
        if key in ("seq", "ts", "ts_closed", "cleared_at",
                   "recorded_at"):
            continue
        if type(key) is str:
            compacts = {_compact14(key)}
            compacts.update(_compact14(r) for r in (
                *_dress14_readings(key),
                *_dress15_key_readings(key),
                *_dress15_text_readings(key)))
            if compacts & set(_IDENTITY14):
                continue
        out[key] = value
    return out

def _count_and_check_seq(f, _wanted=None):
    """Record count, refusing forged seq voices (journal8a/9a).

    Append assigns count+1; a prefilled line claiming seq 5 in
    a 1-record journal (or duplicate seqs) guarantees a future
    duplicate seq/trade_id.  Round9: the second voice hid
    behind duplicate JSON keys (last-wins parsing), respelled
    seq keys, bool/float/str/zero seq dress, seq regression,
    raw control separators minting a hidden second record,
    and oversized lines whose seq check was skipped — while
    line iteration materialized a forged multi-GB line whole.
    Bounded chunk scanning; oversized is refused named, never
    skipped.  Unparseable damaged lines still count (evidence
    preserved, seq continues past them)."""
    from goldenswing.state_io import _key_dress_criticals
    f.seek(0)
    count = 0
    seen: set = set()
    max_seq = 0
    prev_seq = 0
    existing: list = [None]

    def check_line(raw: bytes) -> None:
        nonlocal count, max_seq, prev_seq
        if raw.endswith(b"\r"):
            raw = raw[:-1]  # CRLF legacy spelling
        if not raw.strip():
            return
        count += 1
        if raw.startswith(b"\xef\xbb\xbf") or b"\t" in raw:
            # BOM / raw-tab spellings the keeper never writes
            # (journal10a): json.loads blessed the BOM line's
            # seq voice as if the keeper stamped it.
            raise OSError(
                "journal record carries foreign spelling")
        if any(byte < 0x20 and byte != 0x09 for byte in raw):
            raise OSError(
                "journal record carries raw control separator")
        if len(raw) > _MAX_RECORD_CHARS:
            raise OSError("journal record oversized, refused")

        def no_duplicates(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise _ForgedRecord("duplicate key")
                obj[key] = value
            return obj

        def parse_int(token):
            if len(token.lstrip("-")) > 19:
                raise _ForgedRecord("int too large")
            return int(token)

        def parse_float(token):
            value = float(token)
            if not math.isfinite(value):
                raise _ForgedRecord("non-finite number")
            return value

        def reject_constant(token):
            raise _ForgedRecord("non-strict constant")

        try:
            rec = json.loads(
                raw, object_pairs_hook=no_duplicates,
                parse_int=parse_int, parse_float=parse_float,
                parse_constant=reject_constant)
        except _ForgedRecord as exc:
            raise OSError(
                f"journal record forged shape: {exc}") from exc
        except ValueError:
            return  # damaged line: counted, preserved
        if not isinstance(rec, dict):
            return
        seen_skeletons = set()
        for key in rec:
            skeleton = _skeleton(key)
            if skeleton in seen_skeletons:
                # Folded twins ("x" beside "x-") are a shape
                # the writer refuses to produce (journal10a).
                raise OSError(
                    "journal duplicate folded key forged")
            seen_skeletons.add(skeleton)
            if key != "seq" and _is_seq_twin(key):
                raise OSError(
                    "journal respelled seq key forged")
        # Restore shape the writer cannot produce (journal11a):
        # a plain secret key/value at any depth, nested folded
        # duplicate twins, or contradictory outcome voices on
        # disk are forged; appending past them blesses the
        # leak / win twin as journal history.
        stack = [rec]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                seen_nested = set()
                seen_critical = set()
                for nkey, nvalue in node.items():
                    nskeleton = _skeleton(nkey)
                    if nskeleton in seen_nested:
                        raise OSError(
                            "journal duplicate folded key forged")
                    seen_nested.add(nskeleton)
                    # Encoded-dress critical twin on disk
                    # (journal13c): "s3q" beside "seq" is a
                    # second sequence truth.
                    dress = _key_dress_criticals(nkey)
                    if dress & seen_critical:
                        raise OSError(
                            "journal duplicate folded key forged")
                    seen_critical |= dress
                    if _metric15_secret_value(nkey, nvalue) \
                            or _is_secret_key(nkey) \
                            and nvalue != "[redacted]" \
                            and not (nkey == "fencing_token"
                                     and type(nvalue) is int
                                     and 0 <= nvalue
                                     <= 10 ** 12):
                        raise OSError(
                            "journal secret value forged")
                    stack.append(nvalue)
            elif isinstance(node, list):
                if len(node) == 2 \
                        and type(node[0]) is str and (
                            _is_secret_key(node[0])
                            or _metric15_secret_value(
                                node[0], node[1])) \
                        and node[1] != "[redacted]":
                    raise OSError(
                        "journal secret value forged")
                stack.extend(node)
            elif isinstance(node, str) \
                    and _secret_value_hit(node):
                raise OSError("journal secret value forged")
        if _dissent_error(rec):
            raise OSError("journal outcome voices contradict")
        if _wanted:
            _existing_identity = _identity14(rec)
            for _kind, _values in _wanted.items():
                if _values & _existing_identity.get(
                        _kind, set()):
                    existing[0] = (
                        rec.get("seq")
                        if type(rec.get("seq")) is int
                        else count, rec)
                    break
        if "seq" not in rec:
            return
        seq = rec["seq"]
        if type(seq) is not int or seq < 1 or seq in seen \
                or seq <= prev_seq:
            raise OSError("journal seq counter forged")
        seen.add(seq)
        prev_seq = seq
        max_seq = max(max_seq, seq)

    buf = bytearray()
    while True:
        chunk = f.read(65536)
        if not chunk:
            break
        buf += chunk
        while b"\n" in buf:
            raw, _, rest = buf.partition(b"\n")
            buf = bytearray(rest)
            check_line(bytes(raw))
        if len(buf) > _MAX_RECORD_CHARS + 1:
            # No newline within the record cap: oversized line,
            # refused without materializing it whole.
            raise OSError("journal record oversized, refused")
    if buf:
        check_line(bytes(buf))
    if max_seq > count:
        raise OSError(
            "journal seq counter forged: max over record count")
    if _wanted:
        return count, existing[0]
    return count


def _journal_length(journal_path: str) -> int:
    """Number of complete records in the journal.

    MUST be called with the journal lock held: only then has any torn tail
    been repaired, making the count exact and stable for the critical section.
    """
    journal_path = os.path.realpath(journal_path)
    if not os.path.lexists(journal_path):
        return 0
    fd = _open_nofollow(
        journal_path,
        os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(
                "journal path is not a regular file: "
                f"{journal_path}")
        return _count_records(f)

#: Readers refuse journal lines past this size as corrupt
#: (divergence_api); writing one would journal a record no
#: reader can read back while seq counts it (journal6b).
_MAX_RECORD_CHARS = 4_000_000


class _Leaf:
    """Callback-bearing leaf held unconverted until the whole
    record structure is frozen (journal9a): converting inline
    let a tzinfo/numpy callback mutate a not-yet-snapshotted
    sibling, or the set being journaled, reshaping the record
    after its snapshot began."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value


class _FrozenSet:
    __slots__ = ("items",)

    def __init__(self, items):
        self.items = items


def append_journal_record(journal_path: str, record: dict) -> int:
    """Append one record, assigning its sequence number atomically.

    Derives seq, stamps record["seq"], appends with fsync — all inside one
    journal_transaction. Returns the assigned seq. Callers must NEVER compute
    seq themselves; any seq-derived content (e.g. default trade_ids) has to be
    resolved inside this critical section too.
    """
    if not isinstance(record, dict):
        raise TypeError(
            f"journal record must be a dict, "
            f"got {type(record).__name__}")

    nodes = [0]
    chars = [0]
    callback_ran = [False]

    def plain(value, depth, path):
        # Plain-storage snapshot (journal6b): sanitize_finite
        # dispatches to items()/__iter__, so a lying nested
        # dict/list subclass journaled forged values.  Keys:
        # exact str, no control/formatting/surrogate respelling
        # — a surrogate-pair key and its combined code point
        # collapsed into duplicate wire keys, one silently lost.
        nodes[0] += 1
        if nodes[0] > 2_000_000:
            raise ValueError("journal record too large")
        if depth > 64:
            raise TypeError("journal record nesting too deep")
        if isinstance(value, (dict,
                              collections.abc.Mapping)):
            # Mapping dress (journal13c): dissent/secret
            # inside a UserDict/ChainMap/mappingproxy
            # journaled as null beside a clean win.  Its
            # items are the record, judged like a dict's.
            if id(value) in path:
                return None  # cycle: absent, as sanitize did
            if isinstance(value, dict):
                items = list(dict.items(value))
            else:
                callback_ran[0] = True
                try:
                    _chain = _chainmap_items15(value)
                    items = _chain if _chain is not None \
                        else list(value.items())
                except Exception as exc:
                    raise TypeError(
                        "journal record mapping unreadable"
                    ) from exc
            out = {}
            folded = set()
            for key, sub in items:
                if type(key) is not str or any(
                        ord(c) < 32 or ord(c) == 127
                        or 0xD800 <= ord(c) <= 0xDFFF
                        or unicodedata.category(c)
                        in ("Cf", "Zl", "Zp") for c in key) \
                        or _has_confusable(key) \
                        or _has_small_caps(key):
                    raise TypeError(
                        "journal record keys must be exact "
                        "plain str")
                chars[0] += len(key)
                if chars[0] > 4_000_000:
                    raise ValueError("journal record too large")
                fold = _skeleton(key)
                if fold in folded:
                    raise TypeError(
                        "duplicate record key after folding")
                folded.add(fold)
                if depth == 0 and key not in (
                        "idempotency_key", "trade_id") and (
                        {_compact14(key)} | {
                            _compact14(r) for r in (
                                *_dress14_readings(key),
                                *_dress15_key_readings(key),
                                *_dress15_text_readings(
                                    key))}
                        ) & set(_IDENTITY14):
                    # Respelled identity key (journal14c):
                    # downstream exact-key readers would
                    # miss the identity this record claims.
                    raise TypeError(
                        "respelled identity key refused")
                if depth == 0 and key != "seq" \
                        and _is_seq_twin(key):
                    # Respelled/synonym seq (journal7a/8a/10a):
                    # fullwidth, separators, case, homoglyph,
                    # leet, encoded, small-caps, synonym,
                    # plural and reversed forms all name the
                    # stamped key's voice.
                    raise TypeError("respelled seq key refused")
                if depth == 0 and key == "seq":
                    # Caller seq is dropped and re-stamped
                    # (perf19c): never traverse its value —
                    # a huge-int caller seq refused a record
                    # whose stamped form is honest.
                    out[key] = 0
                elif _metric15_secret_value(key, sub) or (
                        _is_secret_key(key) and not (
                            key == "fencing_token"
                            and type(sub) is int
                            and 0 <= sub <= 10 ** 12)):
                    # Secrets never reach the journal file (8a);
                    # the subtree is not traversed.  Exact
                    # fencing_token int is a generation
                    # counter, not a credential (journal13c).
                    out[key] = "[redacted]"
                else:
                    out[key] = plain(sub, depth + 1,
                                     path | {id(value)})
            return out
        if isinstance(value, (list, tuple)):
            if id(value) in path:
                return None
            stored = (list.__getitem__(value, slice(None))
                      if isinstance(value, list)
                      else tuple.__getitem__(value, slice(None)))
            if len(stored) == 2 \
                    and type(stored[0]) is str and (
                        _is_secret_key(stored[0])
                        or _metric15_secret_value(
                            stored[0], stored[1])):
                # Pair-tuple secret dress (journal15c):
                # ("password", v) in a deque/set/list
                # stored the credential verbatim.
                return [plain(stored[0], depth + 1,
                              path | {id(value)}),
                        "[redacted]"]
            return [plain(sub, depth + 1, path | {id(value)})
                    for sub in stored]
        if isinstance(value, collections.deque):
            if id(value) in path:
                return None
            return [plain(sub, depth + 1, path | {id(value)})
                    for sub in collections.deque.__iter__(
                        value)]
        if isinstance(value, (set, frozenset)):
            # Copy stored elements first (journal9a): a leaf
            # callback mutating the set mid-iteration crashed
            # untyped / injected elements.  Deterministic sort
            # happens at thaw (journal8a).
            stored = list(set.__iter__(value)
                          if isinstance(value, set)
                          else frozenset.__iter__(value))
            return _FrozenSet(
                [plain(sub, depth + 1, path) for sub in stored])
        if isinstance(value, bool) or value is None:
            return value
        if isinstance(value, int):
            exact = int.__int__(value)
            if abs(exact) >= 10 ** 19:
                # The restore checker refuses >19-digit ints
                # as forged; writing one wedged the journal
                # on the NEXT append (journal11a).  An int
                # past the digit-conversion bound is an
                # oversize record (perf19c: ValueError, like
                # every too-large refusal, no file created);
                # a merely forged magnitude is TypeError.
                if exact.bit_length() > 14300:
                    raise ValueError(
                        "journal record too large")
                raise TypeError(
                    "journal record int too large")
            return exact
        if isinstance(value, float):
            stored = float.__float__(value)
            return stored + 0.0 if stored == 0 else stored
        if isinstance(value, str):
            chars[0] += len(value)
            if chars[0] > 4_000_000:
                raise ValueError("journal record too large")
            plain_str = str.encode(
                value, "utf-8", "surrogatepass").decode(
                "utf-8", "surrogatepass")
            return ("[redacted]"
                    if _secret_value_hit(plain_str)
                    else plain_str)
        # No unknown object reaches sanitize_finite (journal7a):
        # its float()/item()/isoformat() dispatch ran caller
        # callbacks DURING in-transaction serialize, and a
        # reentrant append minted a duplicate seq.  Known dress
        # converts here at stored value; anything else is absent
        # (None), sanitize's own verdict, without the callback.
        if isinstance(value, (decimal.Decimal, datetime.datetime,
                              datetime.date, datetime.time)) \
                or type(value) is fractions.Fraction \
                or type(value).__module__ == "numpy":
            callback_ran[0] = True
            return _Leaf(value)
        if isinstance(value, (bytes, bytearray, memoryview)) \
                or (hasattr(value, "__next__")
                    and hasattr(value, "__iter__")):
            # One-shot / binary dissent (journal10a): a
            # generator or bytes value journaled as null hid
            # the facts the caller believed were recorded.
            raise TypeError(
                "journal record value has no exact JSON form: "
                f"{type(value).__name__}")
        _attrs = _object_items15(value) \
            if not hasattr(value, "__iter__") else ()
        if _attrs is None:
            raise TypeError(
                "journal record object unreadable")
        _public = [(k, v) for k, v in _attrs
                   if not k.startswith("_")]
        if _public:
            # Namespace/descriptor dress (journal15c):
            # stored attributes are the record, judged
            # and stored as the mapping they spell —
            # never nulled beside a clean win.
            callback_ran[0] = True
            if id(value) in path:
                return None
            return plain(dict(_public), depth + 1,
                         path | {id(value)})
        if hasattr(value, "__iter__"):
            # Iterable dress (journal13c): yielded values
            # are the record; dissent inside a custom
            # iterable journaled as null beside a clean win.
            if id(value) in path:
                return None
            callback_ran[0] = True
            items = []
            try:
                for item in value:
                    items.append(item)
                    if len(items) > 100_000:
                        raise ValueError(
                            "journal record too large")
            except ValueError:
                raise
            except Exception as exc:
                raise TypeError(
                    "journal record iterable unreadable"
                ) from exc
            return [plain(sub, depth + 1, path | {id(value)})
                    for sub in items]
        return None

    def thaw(node):
        if isinstance(node, dict):
            return {key: thaw(sub) for key, sub in node.items()}
        if isinstance(node, list):
            return [thaw(sub) for sub in node]
        if isinstance(node, _FrozenSet):
            return sorted((thaw(sub) for sub in node.items),
                          key=lambda v: json.dumps(
                              v, sort_keys=True, default=str))
        if not isinstance(node, _Leaf):
            return node
        value = node.value
        if isinstance(value, decimal.Decimal):
            try:
                stored = decimal.Decimal(
                    decimal.Decimal.__str__(value))
                exact = float(stored)
            except (ValueError, OverflowError,
                    decimal.InvalidOperation):
                return None
            if not math.isfinite(exact):
                return None
            # Hair boundary (journal10a): dress a hair past a
            # float collapsed onto its neighbour / zero and
            # journaled a different number than supplied.
            if decimal.Decimal(repr(exact)) != stored:
                raise TypeError(
                    "journal record Decimal has no exact "
                    "float form")
            return exact + 0.0 if exact == 0 else exact
        if type(value) is fractions.Fraction:
            try:
                exact = value.numerator / value.denominator
            except OverflowError:
                return None
            if not math.isfinite(exact):
                return None
            if fractions.Fraction(repr(exact)) != value:
                raise TypeError(
                    "journal record Fraction has no exact "
                    "float form")
            return exact + 0.0 if exact == 0 else exact
        if isinstance(value, (datetime.datetime, datetime.date,
                              datetime.time)):
            kind = (datetime.datetime if isinstance(
                value, datetime.datetime) else datetime.date
                if isinstance(value, datetime.date)
                else datetime.time)
            try:
                return kind.isoformat(value)
            except Exception:  # noqa: BLE001 — degenerate tzinfo
                return None
        try:
            item = value.item()
        except Exception:  # noqa: BLE001 — degenerate scalar
            return None
        if type(item) in (int, float, str, bool) or item is None:
            return thaw(plain(item, 0, frozenset()))
        # longdouble / datetime64 dress (journal10a) journaled
        # as null hid the supplied value; refuse typed.
        raise TypeError(
            "journal record scalar has no exact JSON form: "
            f"{type(value).__name__}")

    # Imported BEFORE the snapshot (journal11a): importing
    # after let a callback flip finite.sanitize_finite /
    # state_io.validate_state_path and have the append pick
    # up the flipped function, injecting a win outcome.
    from goldenswing import finite as _finite_mod
    from goldenswing import state_io as _state_mod
    sanitize_finite = _finite_mod.sanitize_finite
    validate_state_path = _state_mod.validate_state_path

    def _holds_snapshot():
        return {k: (id(v[0]), v[1], v[2],
                    id(v[3]) if v[3] is not None else None, v[4])
                for k, v in _holds.items()}

    def _pins():
        # Pins snapshotted before callbacks run (journal10a):
        # a tzinfo/numpy callback flipping the record cap,
        # the secret checker or the hold registry mid-snapshot
        # wrote oversized / leaked records and broke
        # re-entrancy.  Contents and module attributes too
        # (journal11a): adding "apikey" to the allow set the
        # pinned checker reads leaked the NEXT append, and
        # clearing _holds inside a transaction deadlocked the
        # nested append flocking against itself.
        return (
            _MAX_RECORD_CHARS, _is_secret_key, _skeleton,
            _SECRET_VALUE_RE, _is_seq_twin, journal_transaction,
            _find_hold, _sibling_path, _count_and_check_seq,
            _open_nofollow, id(_holds), id(_state_lock),
            id(_skip_state_lock), json, hashlib,
            frozenset(_SECRET_KEY_EXACT),
            frozenset(_SECRET_KEY_ALLOW),
            _SECRET_KEY_MARKERS, _TOKEN_META,
            dict(_CONFUSABLES), dict(_SMALL_CAPS), dict(_LEET),
            frozenset(_SEQ_TWINS), _SECRET_VALUE_CI_RE,
            _secret_value_hit, _dissent_error,
            json.dumps, json.loads, hashlib.sha256,
            unicodedata.category, unicodedata.normalize,
            _finite_mod.sanitize_finite,
            _state_mod.validate_state_path,
            _holds_snapshot(),
            # Dissent vocabularies/helpers (journal12a).
            frozenset(_OUTCOME_VOICE_KEYS),
            frozenset(_WIN_WORDS), frozenset(_LOSS_WORDS),
            frozenset(_BE_WORDS), frozenset(_ECON_KEYS),
            frozenset(_WRAPPER_KEYS), _PHRASE_LOSS,
            _PHRASE_WIN, _AFFIX_WORDS, _PLAIN_SECRET_RE,
            _voice_polarity, _econ_sign, _dissent_polarities,
            _phrase_polarities, _strip_affixes,
            _voice_key_kind,
            # Cross-seam pins (journal13c): a callback
            # flipping state_io's redactor/publish seam
            # leaked the NEXT state write, not this append.
            (_state_mod.secret_bearing,
             _state_mod._secret_text_hit,
             _state_mod.atomic_write_json,
             _state_mod.atomic_write_text,
             _state_mod.append_jsonl,
             _state_mod.loads_state_json,
             _state_mod.replace_with_retry,
             _state_mod._check_wire_keys),
            # Builtins/sys.modules pins (journal14c).
            _callback_snapshot14())

    pins_before = _pins()
    # Journal fingerprint before callbacks (journal13c): a
    # tzinfo/mapping callback rewriting the journal with
    # forged clean history mid-snapshot minted seq from it.
    from pathlib import Path as _Path
    _fingerprint = _state_mod._journal_fingerprint(
        _Path(str(journal_path)))
    _saved_holds = (_holds, _state_lock, _skip_state_lock)
    _saved_hold_contents = {k: list(v)
                            for k, v in _holds.items()}

    def _restore_pins() -> None:
        # Refusing alone left the flipped cap/checker live
        # for the next append (journal10a).
        global _MAX_RECORD_CHARS, _is_secret_key, _skeleton
        global _SECRET_VALUE_RE, _is_seq_twin
        global journal_transaction, _find_hold, _sibling_path
        global _count_and_check_seq, _open_nofollow
        global _holds, _state_lock, _skip_state_lock
        global json, hashlib
        global _SECRET_KEY_MARKERS, _TOKEN_META
        global _SECRET_VALUE_CI_RE
        global _secret_value_hit, _dissent_error
        global _PHRASE_LOSS, _PHRASE_WIN, _AFFIX_WORDS
        global _PLAIN_SECRET_RE, _voice_polarity, _econ_sign
        global _dissent_polarities, _phrase_polarities
        global _strip_affixes, _voice_key_kind
        (_MAX_RECORD_CHARS, _is_secret_key, _skeleton,
         _SECRET_VALUE_RE, _is_seq_twin, journal_transaction,
         _find_hold, _sibling_path, _count_and_check_seq,
         _open_nofollow, _holds_id, _state_id, _skip_id,
         json, hashlib, exact_vocab, allow_vocab,
         _SECRET_KEY_MARKERS, _TOKEN_META, confusables,
         small_caps, leet, seq_twins, _SECRET_VALUE_CI_RE,
         _secret_value_hit, _dissent_error, json_dumps,
         json_loads, hashlib_sha256, uni_category,
         uni_normalize, sanitize_attr, validate_attr,
         _holds_snap, voice_keys, win_words, loss_words, be_words,
         econ_keys, wrapper_keys, phrase_loss, phrase_win,
         affix_words, plain_secret_re, voice_polarity,
         econ_sign, dissent_polarities, phrase_polarities,
         strip_affixes, voice_key_kind,
         state_seam, callback_pins) = pins_before
        _callback_restore14(callback_pins)
        _PHRASE_LOSS, _PHRASE_WIN = phrase_loss, phrase_win
        _AFFIX_WORDS = affix_words
        _PLAIN_SECRET_RE = plain_secret_re
        _voice_polarity = voice_polarity
        _econ_sign = econ_sign
        _dissent_polarities = dissent_polarities
        _phrase_polarities = phrase_polarities
        _strip_affixes = strip_affixes
        _voice_key_kind = voice_key_kind
        for _vocab, _saved in (
                (_OUTCOME_VOICE_KEYS, voice_keys),
                (_WIN_WORDS, win_words),
                (_LOSS_WORDS, loss_words),
                (_BE_WORDS, be_words),
                (_ECON_KEYS, econ_keys),
                (_WRAPPER_KEYS, wrapper_keys)):
            _vocab.clear()
            _vocab.update(_saved)
        _holds, _state_lock, _skip_state_lock = _saved_holds
        _holds.clear()
        _holds.update(_saved_hold_contents)
        _SECRET_KEY_EXACT.clear()
        _SECRET_KEY_EXACT.update(exact_vocab)
        _SECRET_KEY_ALLOW.clear()
        _SECRET_KEY_ALLOW.update(allow_vocab)
        _CONFUSABLES.clear()
        _CONFUSABLES.update(confusables)
        _SMALL_CAPS.clear()
        _SMALL_CAPS.update(small_caps)
        _LEET.clear()
        _LEET.update(leet)
        _SEQ_TWINS.clear()
        _SEQ_TWINS.update(seq_twins)
        json.dumps, json.loads = json_dumps, json_loads
        hashlib.sha256 = hashlib_sha256
        unicodedata.category = uni_category
        unicodedata.normalize = uni_normalize
        _finite_mod.sanitize_finite = sanitize_attr
        _state_mod.validate_state_path = validate_attr
        (_state_mod.secret_bearing,
         _state_mod._secret_text_hit,
         _state_mod.atomic_write_json,
         _state_mod.atomic_write_text,
         _state_mod.append_jsonl,
         _state_mod.loads_state_json,
         _state_mod.replace_with_retry,
         _state_mod._check_wire_keys) = state_seam

    try:
        snapshot = thaw(plain(record, 0, frozenset()))
    except BaseException:
        _restore_pins()
        raise
    _pins_now = _pins()
    if _pins_now != pins_before and (
            callback_ran[0]
            or _pins_now[:33] + _pins_now[34:]
            != pins_before[:33] + pins_before[34:]):
        # Holds-snapshot element (index 33) legitimately
        # moves under concurrent appends when no callback
        # ran (journal13c fingerprint widened the window);
        # a callback clearing holds still refuses.
        _restore_pins()
        raise TypeError(
            "journal pins changed during record snapshot")
    if callback_ran[0] and _state_mod._journal_fingerprint(
            _Path(str(journal_path))) != _fingerprint:
        _restore_pins()
        raise TypeError(
            "journal changed identity during record "
            "snapshot")
    if _dissent_error(snapshot):
        raise TypeError("record outcome voices contradict")
    journal_path = os.path.realpath(str(validate_state_path(
        journal_path, what="journal path")))

    # perf19c: sanitize once, dumps twice.  The snapshot is
    # plain/thawed data owned by this call (no caller alias,
    # no callbacks left in it), and sanitize_finite is a pure
    # deep copy, so re-sanitizing per seq produced the same
    # dict both times.  Sanitizing the seq=0 stamped dict —
    # not the bare snapshot — preserves the exact depth at
    # which sanitize truncates deep nesting and drops any
    # caller "seq" value before it is traversed, exactly as
    # serialize(0) did; swapping the int seq in the sanitized
    # copy keeps key position and every other byte identical.
    sanitized = _restore_placeholder15(
        {**snapshot, "seq": 0},
        sanitize_finite({**snapshot, "seq": 0}))

    def serialize(seq: int) -> str:
        line = json.dumps({**sanitized, "seq": seq},
                          allow_nan=False) + "\n"
        if len(line) > _MAX_RECORD_CHARS:
            raise ValueError(
                f"journal record too large: {len(line)} chars")
        return line

    # Serialize BEFORE opening: a huge-int / oversize record
    # must create no journal file (journal5a/6b).
    serialize(0)
    os.makedirs(os.path.dirname(os.path.abspath(journal_path)),
                exist_ok=True)
    with journal_transaction(journal_path):
        # Identity-pinned open (journal7a): the file appended is
        # the inode the transaction pinned at entry, or a file
        # this append creates O_EXCL.  A hardlink planted after
        # entry appended into the victim; a swapped journal
        # minted seq from a foreign file.
        lock_path = _sibling_path(journal_path, ".lock")
        hold = _find_hold(lock_path, journal_path)
        identity = hold[4] if hold is not None else None
        if identity is not None:
            fd = _open_nofollow(journal_path, os.O_RDWR)
        else:
            try:
                fd = _open_nofollow(
                    journal_path,
                    os.O_RDWR | os.O_CREAT | os.O_EXCL)
            except FileExistsError as exc:
                raise OSError(
                    "journal appeared during transaction: "
                    f"{journal_path}") from exc
        with os.fdopen(fd, "r+b") as f:
            held_stat = os.fstat(f.fileno())
            if not stat.S_ISREG(held_stat.st_mode):
                raise OSError(
                    "journal path is not a regular file: "
                    f"{journal_path}")
            if identity is not None and (
                    held_stat.st_dev, held_stat.st_ino) != identity:
                raise OSError(
                    "journal file replaced during transaction: "
                    f"{journal_path}")
            if identity is None:
                hold = _find_hold(lock_path, journal_path)
                if hold is not None:
                    hold[4] = (held_stat.st_dev,
                               held_stat.st_ino)
            # Flock the journal inode unless this thread's
            # transaction already holds it (journal absent at
            # transaction entry, created here / via an alias, or
            # the lock file IS the journal inode).
            hold = _find_hold(lock_path, journal_path)
            already = (
                    hold is not None
                    and ((hold[3] is not None and (
                        os.fstat(hold[3].fileno()).st_dev,
                        os.fstat(hold[3].fileno()).st_ino)
                        == (held_stat.st_dev, held_stat.st_ino))
                        or (hold[3] is None and (
                            os.fstat(hold[0].fileno()).st_dev,
                            os.fstat(hold[0].fileno()).st_ino)
                            == (held_stat.st_dev,
                                held_stat.st_ino))))
            flocked = False
            try:
                if fcntl is not None and not already:
                    _lock_exclusive(f, True)
                    flocked = True
                _wanted = _identity14(sanitized)
                if _wanted:
                    _count, _existing = _count_and_check_seq(
                        f, _wanted)
                else:
                    _count, _existing = \
                        _count_and_check_seq(f), None
                if _existing is not None:
                    _existing_seq, _existing_rec = _existing
                    if _identity_payload14(_existing_rec) != \
                            _identity_payload14(sanitized):
                        raise TypeError(
                            "journal identity already "
                            "appended with a different "
                            "payload; refusing a second mint")
                    # Exactly-once retry: the prior append
                    # is the record; no second line/seq.
                    seq = _existing_seq
                else:
                    seq = _count + 1
                    line = serialize(seq)
                    f.seek(0, os.SEEK_END)
                    f.write(line.encode("utf-8"))
                    f.flush()
                    os.fsync(f.fileno())
            finally:
                if flocked:
                    try:
                        _unlock(f)
                    except OSError:
                        pass
    dict.__setitem__(record, "seq", seq)
    return seq

# ---------------------------------------------------------------------------
# Tick policy: how normal cycles behave when the journal is contested.
#
# A contested journal means the reconnection sequence holds the lock, i.e.
# recovery is in progress. The tick must NOT evaluate mid-recovery state
# (partially reconciled journal, unmarked suspect zones, stale heat).
#
# Policy: skip-fast, skip-visibly, skip-healably.
# - Skip-fast: bounded retry for the just-missed-it case, then give up. Never
#   block indefinitely — a hung recovery must not wedge the tick loop, and
#   waiting workers must not pile up behind it.
# - Skip-visibly: every contention skip is recorded in <journal>.skips.json.
#   N consecutive contention skips fire on_alert once per streak (default 3)
#   — a lock held across multiple tick intervals is pathological (or a
#   genuinely huge backfill) and the operator should know. This mirrors the
#   gap-escalation philosophy: automatic mechanism, human on pathology.
# - Skip-healably: a skip defers work, it never loses it. CALLER CONTRACT:
#   tick_fn must process bars from tracker.last_idx + 1 (catch-up), never
#   assume one-bar-per-tick. The next tick then replays the deferred bars
#   deterministically. (Same principle as the journal itself.)
#
# Note: the reconnection sequence already runs one monitor.check() at its
# end, so a skipped tick misses no evaluation — it avoids a duplicate.
# ---------------------------------------------------------------------------

def _skip_state_path(journal_path: str) -> str:
    # Canonical spelling: symlinked/relative spellings of one
    # journal split the contention streak across files, so the
    # alert threshold never fired (journal6b).
    return _sibling_path(os.path.realpath(journal_path),
                         ".skips.json")


#: Serializes skip-state read-modify-write in-process (conc4a):
#: concurrent tick threads each loaded, incremented and saved
#: over each other — counts were lost, and the fixed
#: "<path>.tmp" name let writers interleave/crash on replace.
_skip_state_lock = threading.RLock()


def _skip_count(value) -> int:
    """A count from the skip file: exact non-negative int or 0.
    A corrupt/partial file ("many", null, -3, 1.5) crashed the
    tick on ``+ 1`` instead of restarting the count."""
    if type(value) is not int or value < 0 or value > 10 ** 9:
        return 0
    return value


def _load_skip_state(path: str) -> dict:
    try:
        from goldenswing.state_io import loads_state_json, read_state_text
        d = loads_state_json(read_state_text(path))
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    # Only known fields survive: a poisoned skip file's extra
    # keys were copied forward on every save (journal6b).
    last = d.get("last_skip_ts")
    if type(last) is str:
        # A future stamp (clock skew / forgery) was copied
        # forward forever (journal9a); the keeper writes the
        # current UTC second, so >5min ahead is not its shape.
        try:
            stamp = datetime.datetime.strptime(
                last, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc).timestamp()
            if stamp > time.time() + 300:
                last = None
        except (ValueError, OverflowError, OSError):
            last = None
    consecutive = _skip_count(
        d.get("consecutive_contention_skips"))
    total = max(_skip_count(d.get("total_contention_skips")),
                consecutive)
    return {
        "consecutive_contention_skips": consecutive,
        "total_contention_skips": total,
        "alerted_for_streak":
            d.get("alerted_for_streak") is True,
        # Only the exact stamp this module writes survives: a
        # forged newline stamp was copied forward (journal8a).
        **({"last_skip_ts": last}
           if type(last) is str and re.fullmatch(
               r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", last)
           else {}),
    }


def _save_skip_state(path: str, state: dict) -> None:
    # Seam write (win5c): unique tmp, fsync file + directory,
    # validated destination; the hand-rolled copy skipped the
    # directory fsync and destination validation.
    # Accounting must never wedge the tick (journal6b): a
    # skip-state save failure (directory planted at the path,
    # full disk) raised out of run_tick_guarded instead of the
    # ran/skipped verdict.
    from goldenswing.state_io import atomic_write_json
    try:
        atomic_write_json(path, state)
    except OSError:
        log.warning("could not save journal skip state %s",
                    path, exc_info=True)


def _reset_contention_streak(journal_path: str) -> None:
    with _skip_state_lock:
        st = _load_skip_state(_skip_state_path(journal_path))
        if st.get("consecutive_contention_skips"):
            st["consecutive_contention_skips"] = 0
            st["alerted_for_streak"] = False
            _save_skip_state(_skip_state_path(journal_path), st)


def _record_contention_skip(journal_path: str, alert_after: int,
                            on_alert) -> None:
    p = _skip_state_path(journal_path)
    msg = None
    with _skip_state_lock:
        st = _load_skip_state(p)
        st["consecutive_contention_skips"] += 1
        st["total_contention_skips"] += 1
        st["last_skip_ts"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        n = st["consecutive_contention_skips"]
        if n >= alert_after and (
                not st.get("alerted_for_streak")
                or n == alert_after):
            # A forged alerted flag preset before the threshold
            # suppressed the alert forever (journal8a); crossing
            # the threshold always alerts once.
            st["alerted_for_streak"] = True
            msg = (f"journal contested for {n} consecutive ticks "
                   f"({journal_path}): recovery may be stuck")
        _save_skip_state(p, st)
    # Alert outside the lock: a callback that re-enters tick
    # accounting must not queue behind itself.
    if msg is not None:
        log.warning(msg)
        if on_alert is not None:
            try:
                on_alert(msg)
            except Exception:
                log.exception("on_alert failed for contention skip")


def run_tick_guarded(journal_path: str, tick_fn, *,
                     retry_attempts: int = 3, retry_delay_s: float = 5.0,
                     contention_alert_after: int = 3,
                     on_alert=None) -> tuple[str, object]:
    """Run one tick cycle, handling journal contention.

    Returns ("ran", tick_fn_result) or ("skipped", reason).

    tick_fn(journal_path) holds the journal lock for its whole body: health
    gate, T1–T4, journal appends, monitor check. It must be idempotent w.r.t.
    missed bars (process from tracker.last_idx + 1).

    On contention: retry a bounded number of times (the sequence may be
    seconds from finishing), then skip. A skip is routine — logged, counted,
    and healed by the next tick — not an error, so this returns normally
    rather than raising.
    """
    # Degenerate policy args crashed untyped inside range()/
    # sleep() or alerted every tick (journal4a).
    if not callable(tick_fn):
        raise TypeError("tick_fn must be callable")
    if on_alert is not None and not callable(on_alert):
        raise TypeError("on_alert must be callable or None")
    retry_attempts = _dress_int(retry_attempts)
    if retry_attempts is None \
            or not 1 <= retry_attempts <= 1000:
        raise ValueError(
            f"retry_attempts must be an exact int >= 1, "
            f"got {retry_attempts!r}")
    retry_delay_s = _dress_number(retry_delay_s)
    if retry_delay_s is None \
            or not 0 <= retry_delay_s <= 3600:
        raise ValueError(
            f"retry_delay_s must be finite >= 0, "
            f"got {retry_delay_s!r}")
    contention_alert_after = _dress_int(contention_alert_after)
    if contention_alert_after is None \
            or not 1 <= contention_alert_after <= 10 ** 6:
        raise ValueError(
            f"contention_alert_after must be an exact int >= 1, "
            f"got {contention_alert_after!r}")
    for attempt in range(retry_attempts):
        with journal_transaction(journal_path, blocking=False) as acquired:
            if acquired:
                _reset_contention_streak(journal_path)
                return ("ran", tick_fn(journal_path))
        if attempt < retry_attempts - 1:
            time.sleep(retry_delay_s)
    log.info("tick skipped: journal contested (recovery in progress)")
    _record_contention_skip(journal_path, contention_alert_after, on_alert)
    return ("skipped", "contention: journal locked (recovery in progress)")
