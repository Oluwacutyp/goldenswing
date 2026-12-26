"""Telegram inline-button callbacks — the interface the EXECUTION
phase will implement.

Button flow
-----------
A Telegram alert carries three inline buttons::

    [✅ Execute] [📄 Paper] [⏭ Skip]

Each button's ``callback_data`` is ``gs:<action>:<alert_id>`` (built by
:func:`make_callback_data`, parsed by :func:`parse_callback_data`).
When a user taps, the bot process receives a ``callback_query``; the
host application (the live runner, Phase 8+) is responsible for
polling ``getUpdates`` and feeding ``callback_query.data`` into
:meth:`CallbackRegistry.dispatch` together with the alerts it has
sent (keyed by ``alert_id``) AND its owner verdict
(``owner_ok=True`` only after the tapper passed the owner gate —
dispatch fails closed without it, so a tap can never act on the
account because a caller forgot the check).

A handler is any object implementing the :class:`CallbackHandler`
protocol — ``handle(action, alert) -> str`` returning the reply text to
show the user.  The execution phase registers ONE handler that maps:

- ``EXECUTE`` -> place the trade via the MetaTrader5 Python executor
  (SPEC: execution is the MT5 python library, demo or real by login),
- ``PAPER``   -> record the trade in the paper book,
- ``SKIP``    -> log the skip (feeds the learning loop).

This module deliberately ships NO default handler and NO fake
execution: dispatching with no handler registered returns
``handled=False`` with the reason, so a button tap can never silently
pretend a trade happened.
"""
from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from enum import Enum
from itertools import islice
from typing import Mapping, Protocol, runtime_checkable

from .narrator import encoded_secret_text, encoded_secret_token

CALLBACK_PREFIX = "gs"

#: Characters Telegram/JSON cannot carry (C0 controls except tab,
#: DEL, lone surrogates) plus invisible/bidi forgers (zero-width,
#: BOM, soft hyphen, bidi controls — ZWJ kept for emoji) — dropped
#: from anything user-visible (tg6b).
_UNCLEAN_RE = re.compile(
    r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff\u00ad\u200b\u200c"
    r"\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
#: Every invisible, ZWJ included — for secret-shape detection: a
#: respelled "tok\u200den=" is still a token assignment (tg6b).
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
#: Cyrillic/Greek lookalikes for the letters secret keys are made
#: of — "t\u043eken=" must redact like "token=" (tg6b).
_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0410": "A",
    "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M",
    "\u041d": "H", "\u041e": "O", "\u0420": "P", "\u0421": "C",
    "\u0422": "T", "\u0425": "X", "\u03b1": "a", "\u03b5": "e",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x", "\u0391": "A",
    # Lowercase Cyrillic/Greek twins the first map missed
    # (tg9a): "тoken=" rode out unredacted.
    "\u0432": "b", "\u043a": "k", "\u043c": "m", "\u043d": "h",
    "\u0442": "t", "\u03b2": "b", "\u03c5": "u", "\u03c9": "w",
    "\u0392": "B", "\u0395": "E", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O",
    "\u03a1": "P", "\u03a4": "T", "\u03a7": "X", "\u0396": "Z",
    # config13b Armenian/Cherokee confusables.
    "\u0585": "o", "\u0578": "o", "\u0565": "e",
    "\u0561": "a", "\u056b": "i", "\u057f": "t",
    "\u0580": "r", "\u0570": "h", "\u0574": "m",
    "\u0576": "n", "\u057a": "p", "\u0562": "b",
    "\u056f": "k", "\u056e": "c", "\u0571": "x",
    "\u13be": "o", "\u13ac": "e", "\u13aa": "a",
    "\u13a2": "i", "\u13b3": "s", "\u13bb": "h",
})


def _exact_text(value) -> str | None:
    """A str's stored text, never a subclass override: a lying
    split()/encode()/__format__ once turned a stored EXECUTE tap
    into a claimed SKIP and minted buttons for a different alert
    than the id carried (tg6b)."""
    if not isinstance(value, str):
        return None
    return str.__getitem__(value, slice(None))
#: Bot-token shapes: the ``/bot<token>/`` URL segment and the bare
#: ``<bot_id>:<secret>`` token itself.  A transport exception string
#: can carry either; neither may ride into a reply or journal.
_BOT_URL_RE = re.compile(r"/bot[^/\s]+/")
_BOT_TOKEN_RE = re.compile(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}")
# Secret assignments in every spelling a journal/reply can carry
# (tg9a): leet keys (t0ken/p@ssword/s3cret), compound keys
# (private_key/secret_key/access-key), JSON-quoted keys/values,
# passwd/pwd/auth/credentials, and encoded separators
# (token%3D.., token&#61;..).  The key must be followed by a
# separator, so tokenizer=/secretary=/author: survive.
_SEP = r"(?:[_\-.]|%5f|%2d|%2e)?"
# Round10 vocabulary (tg10a): synonym keys (passphrase/passcode/
# seed_phrase/mnemonic/otp), compound keys with any prefix
# (session_key/signing_key/app_password), suffix compounds
# (token_value/password_hash/tokenValue), glued prefixes
# (mytoken/topsecret) and reversed keys (nekot/drowssap) all
# rode out unredacted.  A separator is still required after the
# key, so tokenizer=/secretary=/monkey=/token_count= survive;
# the compound prefix needs its own separator, so hotkey= does.
_SECRET_KV_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"((?:b[0o]t" + _SEP + r")?t[0o]k[3e]n"
    r"|(?:[a@]cc[3e]ss|[a@]uth|r[3e]fr[3e]sh|b[0o]t)" + _SEP
    + r"t[0o]k[3e]n"
    r"|[a@]p[1i]" + _SEP + r"k[3e]y"
    r"|(?:[a@]cc[3e]ss|pr[1i]v[a@]t[3e]|s[3e]cr[3e]t|cl[1i][3e]nt)"
    + _SEP + r"(?:k[3e]y|s[3e]cr[3e]t)"
    r"|p[a@][s5][s5]w[0o]rd|p[a@][s5][s5]wd|pwd"
    r"|p[a@][s5][s5]phr[a@][s5][3e]|p[a@][s5][s5]c[0o]d[3e]"
    r"|s[3e][3e]d" + _SEP + r"phr[a@][s5][3e]|mn[3e]m[0o]n[1i]c"
    r"|t?[0o]tp"
    r"|[a-z][a-z0-9]{0,20}[_\-.]"
    r"(?:k[3e]y|s[3e]cr[3e]t|t[0o]k[3e]n|p[a@][s5][s5]w[0o]rd"
    r"|p[a@][s5][s5]phr[a@][s5][3e]|c[0o]{2}k[1i][3e]"
    r"|cr[3e]d[3e]nt[1i][a@]ls?)"
    r"|(?:t[0o]k[3e]n|s[3e]cr[3e]t|p[a@][s5][s5]w[0o]rd)" + _SEP
    + r"(?:v[a@]lu[3e]|h[a@][s5]h)"
    r"|[a-z]{1,16}(?:t[0o]k[3e]n|s[3e]cr[3e]t"
    r"|p[a@][s5][s5]w[0o]rd|p[a@][s5][s5]phr[a@][s5][3e])"
    r"|n[3e]k[0o]t|dr[0o]w[s5][s5][a@]p|t[3e]rc[3e][s5]"
    r"|s[3e]cr[3e]t|cr[3e]d[3e]nt[1i][a@]ls?"
    r"|[a@]uth[0o]r[1i]z[a@]t[1i][0o]n|[a@]uth"
    # Round11 vocabulary (tg11a): glued *key compounds with a
    # credential prefix (signingkey=/sessionkey=/authkey= —
    # monkey=/hotkey= still survive, their prefix names no
    # credential), pass_phrase/pass_code/pass-word, *_code and
    # *_phrase compounds (auth_code=/recovery_phrase=),
    # session_id/token_id, cred/creds/pass/pw, passwd_hash,
    # keystore/passkey and pin/cvv/ssn/iban all rode out.
    r"|(?:signing|encryption|master|session|auth|wallet"
    r"|recovery|backup|server|shared|webhook|jwt|app|db"
    r"|database|smtp|ssh|wifi)k[3e]y"
    r"|p[a@][s5][s5]" + _SEP
    + r"(?:phr[a@][s5][3e]|c[0o]d[3e]|w[0o]rd)"
    r"|(?:[a@]uth|[0o]tp|t[0o]tp|l[0o]g[1i]n|v[3e]r[1i]f[1i]c[a@]t[1i][0o]n"
    r"|v[3e]r[1i]fy|s[3e]cur[1i]ty|p[1i]n|[0o]n[3e]" + _SEP
    + r"t[1i]m[3e]|[0o]n[3e]t[1i]m[3e]|2f[a@]|mf[a@]|b[a@]ckup"
    r"|r[3e]c[0o]v[3e]ry|r[3e]s[3e]t|[a@]cc[3e]ss|s[3e]cr[3e]t"
    r"|pr[1i]v[a@]t[3e])" + _SEP + r"c[0o]d[3e]"
    r"|(?:r[3e]c[0o]v[3e]ry|s[3e]cr[3e]t|pr[1i]v[a@]t[3e]"
    r"|[a@]uth)" + _SEP + r"phr[a@][s5][3e]"
    r"|s[3e]ss[1i][0o]n" + _SEP + r"[1i]d"
    r"|t[0o]k[3e]n" + _SEP + r"[1i]d"
    r"|cr[3e]ds?|p[a@][s5][s5]|pw"
    r"|(?:p[a@][s5][s5]wd|pwd)" + _SEP
    + r"(?:v[a@]lu[3e]|h[a@][s5]h)"
    r"|k[3e]yst[0o]r[3e]|p[a@][s5][s5]k[3e]y"
    r"|p[1i]n|cvv|ssn|[1i]b[a@]n"
    # config11b seed/recovery vocabulary + bare key.
    r"|s[3e][3e]d(?:" + _SEP + r"(?:phr[a@][s5][3e]|w[0o]rds))?"
    r"|w[a@]ll[3e]t" + _SEP + r"s[3e][3e]d"
    r"|r[3e]c[0o]v[3e]ry(?:" + _SEP
    + r"(?:c[0o]d[3e]|phr[a@][s5][3e]))?"
    r"|(?:b[a@]ckup|v[3e]r[1i]f[1i]c[a@]t[1i][0o]n|s[3e]cur[1i]ty"
    r"|l[0o]g[1i]n|[0o]n[3e]" + _SEP + r"t[1i]m[3e])"
    + _SEP + r"c[0o]d[3e]"
    r"|2f[a@]|mf[a@]|k[3e]y|ph[0o]n[3e]|[3e]m[a@][1i]l"
    r"|s[3e]ss[1i][0o]n|c[0o]{2}k[1i][3e]"
    r"|[a@]uth[3e]nt[1i]c[a@]t[0o]r(?:[\s_-]c[0o]d[3e])?"
    r"|ssh[\s_-]k[3e]y|b[a@]ckup[\s_-]c[0o]d[3e]s?)"
    r"([\"']?\s*(?::=|=>|->|[:=]|\||%3[da]"
    r"|&#(?:61|58|x3d|x3a);|\bis\b)\s*[\"']?)"
    r"[^\s\"',}]+")
#: Plural secret keys redact only on an assignment separator
#: (tg10a): "tokens=<secret>" is a leak, "tokens: 5 counted"
#: is a count and survives.
_SECRET_PLURAL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"((?:[a-z][a-z0-9]{0,20}[_\-.])?"
    r"(?:t[0o]k[3e]ns|s[3e]cr[3e]ts|p[a@][s5][s5]w[0o]rds"
    r"|p[a@][s5][s5]phr[a@][s5][3e]s|k[3e]ys"
    # tg11a plurals: passcodes/mnemonics/otps/pwds/passkeys.
    r"|p[a@][s5][s5]c[0o]d[3e]s|mn[3e]m[0o]n[1i]cs|t?[0o]tps"
    r"|pwds|p[a@][s5][s5]wds|p[a@][s5][s5]k[3e]ys))"
    r"([\"']?\s*(?::=|=>|=|%3d|&#(?:61|x3d);)\s*[\"']?)"
    r"[^\s\"',}]+")
#: CamelCase compounds (tg10a): privateKey=/sessionToken= — the
#: capital boundary is the separator, so monkey=/turkey= survive.
_SECRET_CAMEL_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"([a-z][a-zA-Z0-9]{0,30}?"
    r"(?:Key|Token|Secret|Password|Passphrase))"
    r"([\"']?\s*(?::=|=>|->|[:=]|\|)\s*[\"']?)"
    r"[^\s\"',}]+")
_BEARER_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(bearer\s+)[^\s\"',}]+")
#: Separator dress (tg11a): "token <secret>", "token,<secret>",
#: "token#<secret>", "token/<secret>", "token_<secret>" rode
#: out — only :=/=>/->/:/=/| counted as assignment.  A dress
#: separator redacts only a secret-shaped value (long, or
#: digit-bearing), so honest prose ("token expired",
#: "passphrase hint: blue", "token_count=5") survives.
_SECRET_DRESS_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"((?:[a@]cc[3e]ss" + _SEP + r")?t[0o]k[3e]n"
    r"|s[3e]cr[3e]t|p[a@][s5][s5]w[0o]rd|p[a@][s5][s5]phr[a@][s5][3e]"
    r"|p[a@][s5][s5]c[0o]d[3e]|p[a@][s5][s5]wd|pwd|t?[0o]tp"
    r"|mn[3e]m[0o]n[1i]c|p[a@][s5][s5]k[3e]y|k[3e]yst[0o]r[3e]"
    r"|[a@]p[1i]" + _SEP + r"k[3e]y"
    r"|[a@]uth" + _SEP + r"c[0o]d[3e]"
    r"|s[3e]ss[1i][0o]n" + _SEP + r"[1i]d"
    r"|(?:signing|encryption|master|session|auth)k[3e]y"
    # config11b seed/pin/recovery dress labels.
    r"|s[3e][3e]d|p[1i]n|r[3e]c[0o]v[3e]ry"
    r"|(?:r[3e]c[0o]v[3e]ry|b[a@]ckup|s[3e]cur[1i]ty"
    r"|v[3e]r[1i]f[1i]c[a@]t[1i][0o]n|l[0o]g[1i]n)"
    + r"[\s_-]?c[0o]d[3e]"
    r"|s[3e][3e]d[\s_-]?(?:phr[a@][s5][3e]|w[0o]rds))"
    r"(\s+[-,;#@~/\\_.]+\s*|[,;#@~/\\_.\-]+\s*|\s+)"
    r"(?=[A-Za-z0-9._~+/=-]*\d)"
    r"[A-Za-z0-9][A-Za-z0-9._~+/=-]{7,}")
#: A blob that DECODES to a secret assignment is the assignment
#: wearing dress (tg11a): base64/base32/hex/rot13/reversed
#: "token=<secret>" rode out whole.  Only a decoded variant
#: that itself matches a secret shape redacts, so honest
#: base64/hex identifiers survive.
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{12,1024}")
_ROT13 = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm")
#: Literal \uXXXX escapes in rendered text ("\\u0074oken=")
#: decode for the detection pass (tg9a).
_U_ESCAPE_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
#: Small-caps letters (tg10a): "ᴛᴏᴋᴇɴ=" is "token=" wearing a
#: font NFKD does not fold.
_SMALLCAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z",
})
_PCT_RE = re.compile(r"%([0-9a-fA-F]{2})")
_ENTITY_RE = re.compile(r"&#(?:x([0-9a-fA-F]+)|(\d+));")


def _decode_dress(text: str) -> str:
    """Percent/entity dress decoded, repeatedly (tg10a):
    double-encoded "token%253D.." / "%2574oken=" / "token&#37;3D.."
    is still a token assignment.  Bounded rounds, ASCII only —
    a dress byte outside ASCII names no secret key."""
    for _round in range(3):
        decoded = _PCT_RE.sub(
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 128 else m.group(0), text)
        decoded = _ENTITY_RE.sub(
            lambda m: chr(int(m.group(1) or m.group(2),
                              16 if m.group(1) else 10))
            if int(m.group(1) or m.group(2),
                   16 if m.group(1) else 10) < 128
            else m.group(0), decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _clean_reply_text(text, limit: int) -> str:
    """Sendable, single-purpose text: non-str is absent, unsendable
    characters drop, and the result is bounded to ``limit``."""
    text = _exact_text(text)
    if text is None:
        return ""
    # Bound the scan before cleaning (tg7a): a handler reply of
    # 100MB was cleaned/redacted whole to keep 1000 chars.  The
    # margin keeps a secret shape starting inside the kept span
    # matchable (and therefore redactable) across the slice.
    text = text[:limit * 4 + 64]
    cleaned = _UNCLEAN_RE.sub("", text)
    if len(cleaned) > limit:
        cleaned = cleaned[:limit - 1] + "…"
    return cleaned


def _blob_variants(token: str) -> list[str]:
    """Decoded readings of one blob token (tg11a): rot13,
    reversed, hex, base64 and base32.  Only printable-ASCII
    decodings count — gibberish bytes name no secret key."""
    import base64
    import binascii

    out = [token.translate(_ROT13), token[::-1],
           token.translate(str.maketrans(
               "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
               "abcdefghijklmnopqrstuvwxyz",
               "ZYXWVUTSRQPONMLKJIHGFEDCBA"
               "zyxwvutsrqponmlkjihgfedcba"))]
    # Every decoding is a reading (tg11a): a base32 blob is
    # also base64-shaped, and judging only the first decode
    # let the base32 "outcome unknown" walk past.
    raws = []
    if len(token) >= 24 and len(token) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in token):
        try:
            raws.append(bytes.fromhex(token))
        except ValueError:
            pass
    if len(token) >= 16:
        padded = token + "=" * (-len(token) % 4)
        try:
            raws.append(base64.b64decode(padded, validate=True))
        except (ValueError, binascii.Error):
            pass
        padded = token.upper() + "=" * (-len(token) % 8)
        try:
            raws.append(base64.b32decode(padded))
        except (ValueError, binascii.Error):
            pass
    for raw in raws:
        try:
            decoded = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        if decoded and all(32 <= ord(c) < 127 for c in decoded):
            out.append(decoded)
    return out


_BLOB_LABEL_STEMS = (
    "token", "secret", "password", "passphrase", "passcode",
    "passwd", "pwd", "otp", "mnemonic", "passkey", "keystore",
    "cred", "auth", "pin", "cvv", "ssn", "iban", "key",
    "seed", "recovery", "backup", "2fa", "mfa",
    "pass", "t0ken", "s3cret", "p@ss")


_BLOB_CACHE: dict[str, bool] = {}


def _redact_encoded_blobs(text: str) -> str:
    def _sub(match):
        token = match.group(0)
        hit = _BLOB_CACHE.get(token)
        if hit is not None:
            return "<redacted>" if hit else token
        verdict = _blob_is_secret(token)
        if len(_BLOB_CACHE) >= 4096:
            _BLOB_CACHE.clear()
        _BLOB_CACHE[token] = verdict
        return "<redacted>" if verdict else token

    return _BLOB_RE.sub(_sub, text)


def _blob_is_secret(token: str) -> bool:
    # Prefilter: an encoded assignment blob carries a digit,
    # an "=" or mixed case; honest long lowercase words never
    # decode to one and skip the scan whole.
    if not any(c.isdigit() or c == "=" for c in token) \
            and not (any(c.isupper() for c in token)
                     and any(c.islower() for c in token)):
        return False
    for variant in _blob_variants(token):
        lowered = variant.lower()
        if not any(stem in lowered
                   for stem in _BLOB_LABEL_STEMS):
            continue
        if _SECRET_KV_RE.search(variant) \
                or _SECRET_PLURAL_RE.search(variant) \
                or _SECRET_DRESS_RE.search(variant):
            return True
    return False


#: Plain-English phrase secrets (tg12b): "recovery phrase is
#: alpha bravo ..." / "one time code is 739201" / "password is
#: correct horse ..." rode out whole or past the first word —
#: the KV grammar needs an underscore compound and redacts one
#: token.  A phrase label plus an assignment word (is/was/:/=/-)
#: redacts the whole clause; the strong phrase labels
#: (recovery/seed/secret phrase, mnemonic) redact on a bare
#: space too.  Status prose survives: a value opening with
#: count/hint/reset/expired/changed/required/not is a report
#: about the secret, not the secret ("seed phrase count: 12",
#: "passphrase hint: blue", "password reset sent").
_SECRET_PHRASE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])"
    r"(?:((?:recovery|seed|secret|private|pass|backup|wallet)"
    r"[\s_-]phrase"
    # tg13c: wallet-seed / seed-words tails and 2fa/mfa code
    # labels rode out whole beside the redacted first word.
    r"|wallet[\s_-]seed|seed[\s_-]words"
    r"|passphrase|password|passcode|pass[\s_-]code"
    r"|one[\s_-]time[\s_-](?:code|passcode|password)"
    r"|(?:verification|security|auth|login|backup|recovery"
    r"|reset|access|2fa|mfa|totp)[\s_-]code"
    r"|api[\s_-]key|private[\s_-]key|secret[\s_-]key"
    r"|access[\s_-]token|session[\s_-](?:token|id|key)"
    r"|authorization|mnemonic|otp|totp|cvv|ssn|iban"
    r"|authenticator(?:[\s_-]code)?|ssh[\s_-]key"
    r"|backup[\s_-]codes?)"
    # config12b affix labels: passcode_usd= / iban_2= /
    # cvv_2 X are the same phrase secret with a twin suffix.
    r"(?:[_-](?:usd|eur|gbp|2|old|new|backup))?"
    r"(\s+(?:is|was)\s+|\s*[:=]\s*|\s+-\s+|\s+)"
    r"|(pin|secret|token|phone[a-z]?|email[a-z]?|session"
    r"|cookie[a-z]?|authenticator[a-z]?)"
    r"(\s+(?:is|was)\s+|\s*[:=]\s*|\s+-\s+))"
    r"(?!(?:count|hint|reset|expired|changed|required"
    r"|incorrect|invalid|missing|empty|not|never|policy"
    r"|length|strength|manager|field|prompt|entry|screen"
    r"|the\s+(?:message|button|chart|level))\b)"
    r"[^\n;|]+")
#: Honest compounds the compound-token grammar over-redacted
#: (tg12b pin overreach): a fencing token is a lease counter,
#: margin/currency/session/pin compounds are desk vocabulary —
#: only the credential suffixes (session_token/session_id,
#: pinned secret in tg11a) stay secret.
_HONEST_KV_KEYS = frozenset({
    "fencing_token", "token_count", "pin_bar", "pin_level",
    "sweep_index", "planned_targets", "stop_loss",
})
_HONEST_KV_PREFIXES = ("margin_", "currency_")


def _kv_sub(match):
    key = match.group(1).lower()
    if key in _HONEST_KV_KEYS \
            or key.startswith(_HONEST_KV_PREFIXES):
        return match.group(0)
    return f"{match.group(1)}{match.group(2)}<redacted>"


def _dress_sub(match):
    # A compound assignment wearing dress (tg12b): pin_level=
    # 2400 is the honest pin_level field, not "pin" plus a
    # secret — the dress value is itself a key=value pair.
    whole = match.group(0)
    value = whole[len(match.group(1)) + len(match.group(2)):]
    if re.match(r"[A-Za-z][A-Za-z0-9]*=[^=]", value):
        return whole
    return f"{match.group(1)}{match.group(2)}<redacted>"


_COOKIE_COUNT_RE = re.compile(
    r"(?i)\bcookies?\s*=\s*\d{1,6}(?![0-9A-Za-z])")
#: Bare pass/pwd + metric dress (tg15b): ``pass. <secret>`` /
#: ``pwd|<secret>`` / ``pass_rate=<secret>`` rode the callback
#: reply whole — the KV grammar needs ``pass=`` and the dress
#: grammar never carried bare pass.  A numeric counter
#: (pass_rate=0.87, pwd_index=3) and honest prose
#: (``pass. done``) stand; forged official_/verified_/
#: genuine_/actual_ prefixes are the same clause.
_PASS_TG15_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"((?:(?:official|verified|genuine|actual)[_-])?"
    r"(?:pass|pwd)(?:[_ ](rate|index|count))?\b"
    r"\s*(?:is|was|are|were|:|=|\.|\||/|;|,)?\s*)(\S+)")
_PASS_TG15_GUARDS = frozenset((
    "rate", "index", "count", "is", "was", "the", "only",
    "mode", "gate", "required", "redacted", "none",
    "null", "true", "false", "word", "code", "threshold",
    "criteria", "requirement", "requirements", "condition",
    "conditions", "check", "checks", "status", "result",
    "verdict", "value", "failed", "passed", "open",
    "closed", "demo", "live", "done", "fail", "failure",
    "a", "an", "to", "for", "with", "and", "or", "in",
    "on", "at", "by"))


def _redact_pass_tg15(text: str) -> str:
    def _sub(match):
        raw = match.group(3) or ""
        value = raw.strip(".,;:()[]{}\"'<>|")
        if value.casefold() in _PASS_TG15_GUARDS \
                or re.fullmatch(
                    r"[0-9]+(?:\.[0-9]+)?%?", value) \
                or value.casefold() in (
                    "<redacted>", "[redacted]") \
                or len(value) < 4:
            return match.group(0)
        head = match.group(0)[:len(match.group(0))
                               - len(raw)]
        return head + "<redacted>"

    return _PASS_TG15_RE.sub(_sub, text)


def _redact_raw(text: str) -> str:
    # battery91: "cookies=3" is a count, not a credential —
    # the phrase grammar's cookie[a-z]? ate the plural
    # count.  A short numeric value stands; a cookie with
    # a real value still redacts whole.  Split/join (no
    # sentinel a forged text could pre-plant).
    _parts = _COOKIE_COUNT_RE.split(text)
    if len(_parts) > 1:
        _kept = _COOKIE_COUNT_RE.findall(text)
        out = [_redact_raw(_parts[0])]
        for _k, _rest in zip(_kept, _parts[1:]):
            out.append(_k)
            out.append(_redact_raw(_rest))
        return "".join(out)
    # config13b Digest auth dress: response=<hash> beside
    # a Digest scheme is the credential field.
    if "digest" in text.casefold():
        text = re.sub(
            r"(?i)(\bresponse\s*[:=]\s*)[^\s\"',}]+",
            r"\1<redacted>", text)
    text = _BOT_URL_RE.sub("/bot<redacted>/", text)
    text = _BOT_TOKEN_RE.sub("<redacted>", text)
    text = _BEARER_RE.sub(r"\1<redacted>", text)
    text = _SECRET_PHRASE_RE.sub(
        lambda m: f"{m.group(1) or m.group(3)}"
                  f"{m.group(2) or m.group(4)}<redacted>", text)
    text = _SECRET_KV_RE.sub(_kv_sub, text)
    text = _SECRET_PLURAL_RE.sub(r"\1\2<redacted>", text)
    text = _SECRET_CAMEL_RE.sub(r"\1\2<redacted>", text)
    text = _SECRET_DRESS_RE.sub(_dress_sub, text)
    text = _redact_pass_tg15(text)
    text = _redact_encoded_blobs(text)
    # config14b encoded-span dress (base85/rot47/caesar/QP/
    # uu/morse/double): the reading is the secret.
    if len(text) <= 8192 and encoded_secret_text(text):
        spanned = re.sub(
            r"\S{12,}",
            lambda m: "<redacted>"
            if encoded_secret_token(m.group(0)) else m.group(0),
            text)
        if spanned != text and not encoded_secret_text(spanned):
            return spanned
        return "<redacted>"
    return text


_REDACT_CACHE: dict[str, str] = {}


def _redact_text(text: str) -> str:
    """Strip bot-token / secret shapes from user-visible text.

    Respelled secrets redact too (tg6b): zero-width/BOM inside
    "token=", a Cyrillic lookalike key, fullwidth spelling, a
    combining mark — the detection pass folds invisibles, NFKD,
    combining marks and homoglyphs, and only when that pass
    actually redacts something does its (folded) result replace
    the text, so ordinary replies keep their exact spelling.

    Exact fast paths (battery65 — ~753 calls per /status
    details reply, mostly repeated button strings): short
    exact strings memoize in a bounded cache; plain ASCII
    with no dress characters (%, &, \\) folds to itself
    (NFKD/mark/invisible/homoglyph/small-caps folds are all
    identity on ASCII), so one raw pass decides.  Long
    exact text memoizes in the same cache (battery80: one
    reply redacted the same 16k text repeatedly at full
    regex cost; long entries stop at 512 cache entries,
    and dispatch's vocab snapshot/restore covers the dict
    whole, poisoned long entries included)."""
    text = _exact_text(text)
    if text is None:
        return ""
    if len(text) <= 65536:
        hit = _REDACT_CACHE.get(text)
        if hit is not None:
            return hit
        result = _redact_text_uncached(text)
        if len(text) <= 128:
            if len(_REDACT_CACHE) >= 4096:
                _REDACT_CACHE.clear()
            _REDACT_CACHE[text] = result
        elif len(_REDACT_CACHE) < 512:
            _REDACT_CACHE[text] = result
        return result
    return _redact_text_uncached(text)


def _redact_text_uncached(text: str) -> str:
    if text.isascii() and "%" not in text and "&" not in text \
            and "\\" not in text:
        return _redact_raw(text)
    folded = _U_ESCAPE_RE.sub(
        lambda m: chr(int(m.group(1), 16)), text[:65536]) \
        if len(text) <= 65536 else text
    if len(folded) <= 65536:
        # Double-encoded dress + small-caps keys (tg10a).
        folded = _decode_dress(folded).translate(_SMALLCAPS)
    folded = unicodedata.normalize("NFKD", folded)
    # Distinct-char mark strip (battery80): category is a
    # per-character property, so deleting the distinct
    # M-category chars present is exact — and a 16k status
    # text no longer pays a Python check per character.
    _marks = {ord(ch): None for ch in set(folded)
              if unicodedata.category(ch).startswith("M")}
    if _marks:
        folded = folded.translate(_marks)
    folded = _INVISIBLE_RE.sub("", folded).translate(_HOMOGLYPHS)
    redacted_folded = _redact_raw(folded)
    if redacted_folded != folded:
        return redacted_folded
    return _redact_raw(text)


def _safe_exc(exc: BaseException, limit: int = 300) -> str:
    """``TypeName: detail`` for a user-visible failure — ONE shape
    for every handler/dispatch error in the command surface.

    The detail is cleaned (unsendable characters, newlines folded
    so a failure cannot forge extra reply lines), token-redacted
    (bot-token URLs, bare bot tokens, ``token=...`` pairs) and
    bounded to ``limit`` chars total.  An exception whose
    ``__str__`` itself raises renders as its type alone."""
    name = type(exc).__name__
    try:
        detail = str(exc)
    except BaseException:  # noqa: BLE001 — hostile __str__ named only
        detail = ""
    if not isinstance(detail, str):
        detail = ""
    detail = _exact_text(detail)[:4096]
    detail = _UNCLEAN_RE.sub("", detail)
    detail = " ".join(detail.split())
    detail = _redact_text(detail)
    out = f"{name}: {detail}" if detail else name
    if len(out) > limit:
        out = out[:limit - 1] + "…"
    return out


class AlertAction(str, Enum):
    EXECUTE = "execute"
    PAPER = "paper"
    SKIP = "skip"


def _bad_alert_id(alert_id) -> bool:
    """Not a minted alert id: real ids (``XAU50412L``) are plain
    ASCII printables.  Whitespace/NUL, zero-width/BOM, homoglyph
    and fullwidth respellings (tg6b) name a different alert than
    the button meant — or forge a second identity for one alert
    in the claim/alerts dicts — so anything outside ASCII
    printable (no space) refuses.  Judged on stored text: a
    subclass __iter__ once hid the whitespace it carried."""
    text = _exact_text(alert_id)
    # Charset (tg8a): colon/slash/dotdot/question ids forged a
    # second identity in the callback grammar, journals and
    # any path/URL a handler builds from the id.  Minted ids
    # are alnum with -/_/. separators, never leading punctuation
    # and never a dot run.
    return text is None or not text or len(text) > 64 \
        or not text[0].isascii() or not text[0].isalnum() \
        or ".." in text \
        or any(not (c.isascii() and (c.isalnum() or c in "-_."))
               for c in text)


def _exact_action(value) -> AlertAction | None:
    """An action by its stored value, never a claimed identity:
    a str subclass stored "skip" with __eq__/__hash__ claiming
    "execute" once resolved AlertAction(lying) to EXECUTE and
    minted/acted an execute tap out of a skip (tg6b)."""
    if isinstance(value, AlertAction):
        return value
    text = _exact_text(value)
    if text is None:
        return None
    for action in AlertAction:
        if action.value == text:
            return action
    return None


def make_callback_data(action: AlertAction, alert_id: str) -> str:
    # An empty/None/junk id once minted ``gs:skip:`` / ``gs:skip:None``
    # buttons that parse back as unknown alerts — refuse at build.
    exact_action = _exact_action(action)
    if exact_action is None:
        # Type name only (tg7a): str() of an evil action raised
        # out of the builder, or echoed a huge/secret spelling.
        raise ValueError(
            f"callback needs a real action: {type(action).__name__}")
    if _bad_alert_id(alert_id):
        shown = _exact_text(alert_id)
        raise ValueError(
            "callback needs a real alert_id: "
            f"{shown[:64]!r}" if shown is not None else
            f"callback needs a real alert_id: "
            f"{type(alert_id).__name__}")
    alert_id = _exact_text(alert_id)
    data = f"{CALLBACK_PREFIX}:{exact_action.value}:{alert_id}"
    try:
        size = len(data.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError(
            f"callback alert_id is not sendable text: {alert_id!r}"
        ) from None
    if size > 64:
        raise ValueError(f"callback_data too long for Telegram: {data!r}")
    return data


def parse_callback_data(data: str) -> tuple[AlertAction, str]:
    # Stored text only (tg6b): a subclass split()/encode() once
    # parsed a stored EXECUTE tap as a claimed SKIP.
    data = _exact_text(data)
    if data is None:
        # ValueError is the parse contract dispatch catches.
        raise ValueError(
            "not a GoldenSwing callback: not text")
    if len(data) > 64:
        # Char count first (tg7a): encoding a 100MB payload to
        # learn it exceeds Telegram's 64-byte cap copied it whole.
        raise ValueError(
            f"callback_data over 64 bytes: {data[:64]!r}")
    try:
        size = len(data.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError(
            "callback carries unsendable text") from None
    if size > 64:
        # Telegram caps callback_data at 64 bytes; anything
        # longer did not come from a button we sent.  The echo
        # is truncated — junk data must not ride back whole
        # into replies/journals.
        raise ValueError(
            f"callback_data over 64 bytes: {data[:64]!r}")
    parts = data.split(":", 2)
    if len(parts) != 3 or parts[0] != CALLBACK_PREFIX:
        raise ValueError(f"not a GoldenSwing callback: {data[:64]!r}")
    action = _exact_action(parts[1])
    if action is None:
        raise ValueError(
            f"unknown callback action: {parts[1][:32]!r}")
    if _bad_alert_id(parts[2]):
        raise ValueError("callback carries no usable alert_id")
    return action, parts[2]


@runtime_checkable
class CallbackHandler(Protocol):
    """Implemented by the execution phase (see module docstring)."""

    def handle(self, action: AlertAction, alert) -> str:
        """Act on the tap; return the user-visible reply text."""
        ...


@dataclass
class CallbackResult:
    handled: bool
    action: AlertAction | None = None
    alert_id: str | None = None
    message: str = ""

    def __post_init__(self) -> None:
        # Exactly-True handled (a truthy junk verdict is not a
        # handled tap), a real action or None, and a cleaned,
        # bounded message whatever the handler returned.
        self.handled = self.handled is True
        # Stored-value action (tg6b): a lying str subclass once
        # reported a skip tap as EXECUTE.
        self.action = _exact_action(self.action)
        exact_id = _exact_text(self.alert_id)
        if not exact_id:
            self.alert_id = None
        else:
            self.alert_id = _clean_reply_text(
                _redact_text(exact_id[:512]), 128) or None
        exact_msg = _exact_text(self.message)
        self.message = _clean_reply_text(
            _redact_text(exact_msg[:4096])
            if exact_msg is not None else None, 1000)


#: Duplicate-tap claims kept per registry (tg7a).  The runner
#: evicts alerts at 256, so an evicted done claim names an alert
#: that is unknown by then; inflight claims are never evicted.
_MAX_CLAIMS = 1024
_CLAIMS_INIT_LOCK = threading.Lock()
#: Shadow claims (tg12b): a handler clearing/rebinding/popping
#: the registry's own claim store (or its lock) mid-tap and
#: re-entering dispatch duplicated Execute — the snapshot
#: restore at finish came after the inner tap had acted.  The
#: shadow lives outside the registry object, keyed weakly by
#: it, and a claim consults both stores; clearing one store
#: never re-arms a tap the other still holds.
import weakref as _weakref

_CLAIM_SHADOW: _weakref.WeakKeyDictionary = \
    _weakref.WeakKeyDictionary()
_CLAIM_SHADOW_LOCK = threading.RLock()
#: config13b claim ledger: a handler clearing BOTH the
#: visible store and the shadow mid-tap re-armed Execute;
#: the ledger is consulted/merged like the shadow.
_CLAIM_LEDGER: _weakref.WeakKeyDictionary = \
    _weakref.WeakKeyDictionary()
#: tg14b claim vault: a handler clearing EVERY named store
#: (visible, shadow and ledger) mid-tap and re-entering —
#: or rebinding the shadow/ledger helpers to fresh empty
#: dicts — re-armed Execute before any restore ran.  The
#: vault is consulted/merged like the shadow and written
#: on every claim/finish, so clearing or rebinding the
#: other stores never re-arms a tap it still holds; a
#: clean-refusal release deletes from it like the rest.
_CLAIM_VAULT: _weakref.WeakKeyDictionary = \
    _weakref.WeakKeyDictionary()
#: tg15b claim seal + inflight guard: a handler clearing
#: EVERY named store (visible, shadow, ledger AND vault)
#: mid-tap, rebinding every store helper, or rebinding
#: _claim_store itself, then re-entering dispatch,
#: duplicated Execute before any restore ran.  The seal is
#: consulted/merged like the vault; the inflight guard is
#: held by dispatch itself (not a claim store a handler
#: clears) from claim to finish, so a re-entrant or
#: concurrent tap for the same alert/action refuses
#: whatever the stores say.  A clean-refusal release
#: deletes from the seal like the rest.
_CLAIM_SEAL: _weakref.WeakKeyDictionary = \
    _weakref.WeakKeyDictionary()
_INFLIGHT_TG15: dict = {}
_INFLIGHT_TG15_LOCK = threading.Lock()
#: Redaction/ambiguity vocabularies a handler must not clear
#: or rebind mid-tap (tg12b): clearing _SECRET_KV_RE or
#: poisoning _REDACT_CACHE inside the handler leaked the
#: secret in its own reply and could release an
#: outcome-unknown claim.  Dispatch snapshots these before
#: the handler and restores them after, whatever it did.
_VOCAB_NAMES = (
    "_UNCLEAN_RE", "_INVISIBLE_RE", "_HOMOGLYPHS",
    "_BOT_URL_RE", "_BOT_TOKEN_RE", "_SECRET_KV_RE",
    "_SECRET_PLURAL_RE", "_SECRET_CAMEL_RE", "_BEARER_RE",
    "_SECRET_DRESS_RE", "_SECRET_PHRASE_RE", "_BLOB_RE",
    "_ROT13", "_U_ESCAPE_RE", "_SMALLCAPS", "_PCT_RE",
    "_ENTITY_RE", "_BLOB_LABEL_STEMS", "_BLOB_CACHE",
    "_REDACT_CACHE", "_HONEST_KV_KEYS", "_HONEST_KV_PREFIXES",
    "_MAX_CLAIMS", "_redact_text", "_redact_raw",
    "_clean_reply_text", "_safe_exc", "_exact_text",
    "_exact_action", "_decode_dress", "_blob_variants",
    "parse_callback_data", "CallbackResult", "AlertAction",
    "CALLBACK_PREFIX", "_VOCAB_NAMES", "_VOCAB_MUTABLE",
    "_CLAIM_SHADOW", "_CLAIM_SHADOW_LOCK", "_CLAIMS_INIT_LOCK",
    "_vocab_snapshot", "_vocab_restore", "_shadow_for",
    # tg14b: the ledger/vault stores and their helpers
    # snapshot/restore beside the shadow — a handler
    # rebinding _ledger_for/_vault_for or swapping the
    # ledger/vault objects poisoned the next tap.
    "_CLAIM_LEDGER", "_CLAIM_VAULT", "_ledger_for",
    "_vault_for", "CallbackRegistry",
    # tg15b seal/inflight/pass/tg15-reading vocabularies.
    "_CLAIM_SEAL", "_seal_for", "_INFLIGHT_TG15",
    "_INFLIGHT_TG15_LOCK", "_PASS_TG15_RE",
    "_PASS_TG15_GUARDS", "_redact_pass_tg15",
    "_tg15_reply_readings", "_NATO_TG15", "_BRAILLE_TG15",
    "_FORGED_TG15_RE",
)
_VOCAB_MUTABLE = ("_HOMOGLYPHS", "_SMALLCAPS", "_ROT13",
                  "_BLOB_CACHE", "_REDACT_CACHE",
                  "_INFLIGHT_TG15")


def _vocab_snapshot():
    snap = {}
    for name in _VOCAB_NAMES:
        value = globals().get(name)
        snap[name] = dict(value) \
            if name in _VOCAB_MUTABLE and type(value) is dict \
            else value
    # Class-method snapshot (tg14b): a handler rebinding
    # CallbackRegistry._claim re-armed the NEXT tap even
    # though dispatch calls it unbound — the class dicts
    # restore whole beside the module vocabularies.
    classes = []
    for name in ("CallbackRegistry", "CallbackResult"):
        cls = globals().get(name)
        if isinstance(cls, type):
            classes.append((cls, dict(cls.__dict__)))
    snap["__classes__"] = classes
    return snap


def _vocab_restore(snap) -> None:
    classes = snap.get("__classes__", ()) \
        if type(snap) is dict else ()
    for cls, saved in classes:
        for name in list(cls.__dict__):
            if name not in saved and name not in (
                    "__dict__", "__weakref__"):
                try:
                    delattr(cls, name)
                except BaseException:  # noqa: BLE001,S110
                    pass
        for name, value in saved.items():
            if cls.__dict__.get(name) is not value:
                try:
                    setattr(cls, name, value)
                except BaseException:  # noqa: BLE001,S110
                    pass
    for name, value in snap.items():
        if name == "__classes__":
            continue
        if name in _VOCAB_MUTABLE and type(value) is dict:
            current = globals().get(name)
            if type(current) is dict:
                if current != value:
                    current.clear()
                    current.update(value)
                continue
        if globals().get(name) is not value:
            globals()[name] = value


def _ledger_for(registry):
    try:
        with _CLAIM_SHADOW_LOCK:
            ledger = _CLAIM_LEDGER.get(registry)
            if ledger is None:
                ledger = {}
                _CLAIM_LEDGER[registry] = ledger
            return ledger
    except BaseException:  # noqa: BLE001
        return None


def _vault_for(registry):
    try:
        with _CLAIM_SHADOW_LOCK:
            vault = _CLAIM_VAULT.get(registry)
            if vault is None:
                vault = {}
                _CLAIM_VAULT[registry] = vault
            return vault
    except BaseException:  # noqa: BLE001
        return None


def _seal_for(registry):
    try:
        with _CLAIM_SHADOW_LOCK:
            seal = _CLAIM_SEAL.get(registry)
            if seal is None:
                seal = {}
                _CLAIM_SEAL[registry] = seal
            return seal
    except BaseException:  # noqa: BLE001
        return None


#: tg15b reply dress: chunked b64/hex/b32/b32hex seamed by
#: _ . / : ; |, NATO alfa/whisky runs and separated braille
#: in a refusal reply released an outcome-unknown Execute
#: claim; forged official_/verified_/genuine_/actual_ twins
#: minting ok/connected/demo/owner did the same.
_NATO_TG15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_",
    "slash": "/", "period": ".", "space": " ",
    "hyphen": "-"}
_BRAILLE_TG15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_BRAILLE_TG15.update({"⠌": "/", "⠸": "_", "⠨": "."})
_FORGED_TG15_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(?:official|verified|genuine|actual)"
    r"[_\-./:;| ]?"
    r"(?:owner|demo|connected|ok|healthy|filled|confirmed"
    r"|authorized|authorised|approved|sender|execute"
    r"|admin|user)\b")


def _tg15_reply_readings(text: str) -> tuple:
    """Plain readings of tg15b dress in one reply text."""
    import base64
    import binascii

    bounded = text[:4096]
    out = []

    def _add(reading):
        if reading and reading != bounded \
                and reading not in out and len(out) < 32 \
                and all(c.isprintable() or c.isspace()
                        for c in reading):
            out.append(reading[:4096])

    if any(c in _BRAILLE_TG15 for c in bounded):
        _add("".join(
            _BRAILLE_TG15.get(c, " " if c == " " else "")
            for c in bounded))
    run = []
    for token in re.findall(r"[A-Za-z]+", bounded) + [""]:
        if token.casefold() in _NATO_TG15:
            run.append(_NATO_TG15[token.casefold()])
            continue
        if len(run) >= 4:
            _add("".join(run))
        run = []
    joined_tokens = []
    for match in re.finditer(
            r"[A-Za-z0-9+/=]{2,}"
            r"(?:[._/:;|][A-Za-z0-9+/=]{1,})+", bounded):
        joined = re.sub(r"[._/:;|]", "", match.group(0))
        if len(joined) >= 8:
            joined_tokens.append(joined)
            _add(joined)
    for token in joined_tokens + re.findall(
            r"[A-Za-z0-9+/=_-]{8,}", bounded)[:32]:
        body = token.rstrip("=")
        if re.fullmatch(r"[0-9A-Va-v]+", body):
            try:
                _add(base64.b32hexdecode(
                    body.upper()
                    + "=" * (-len(body) % 8)).decode("utf-8"))
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                pass
        # Joined chunk tokens decode in every alphabet the
        # plain token scan judges (b64/b32/hex beside
        # b32hex): the reading is the ambiguity it spells.
        for variant in _blob_variants(token) \
                if len(token) >= 12 else ():
            _add(variant)
    return tuple(out)


def _shadow_for(registry):
    """This registry's shadow claim dict, or None when the
    registry cannot be weakly keyed (unhashable junk shape —
    the caller then fails closed on Execute-class taps)."""
    try:
        with _CLAIM_SHADOW_LOCK:
            shadow = _CLAIM_SHADOW.get(registry)
            if shadow is None:
                shadow = {}
                _CLAIM_SHADOW[registry] = shadow
            return shadow
    except BaseException:  # noqa: BLE001 — unhashable registry
        return None


class CallbackRegistry:
    """Local registry: one handler, fed by the host's update loop."""

    def __init__(self) -> None:
        self._handler: CallbackHandler | None = None
        self._handle = None
        # (alert_id, action) -> inflight|done (tg7a): the
        # registry itself had NO claim — a duplicate/concurrent/
        # re-entrant Execute tap re-invoked the handler, and only
        # one handler implementation's private claim stood
        # between a double tap and a second order.  Any action
        # inflight for an alert blocks the others; a DONE action
        # blocks only itself (Paper then Execute/Skip remains
        # the owner's choice, as in the execution handler).
        self._claims: dict[tuple[str, str], str] = {}
        self._claims_lock = threading.Lock()

    def register(self, handler: CallbackHandler) -> None:
        # Snapshot the callable once (tg6b): a flipping ``handle``
        # property must not swap the actor between the register
        # check and the tap.  A property that raises is no handler.
        try:
            handle = handler.handle
        except BaseException:  # noqa: BLE001 — junk handler shape
            handle = None
        if not callable(handle):
            raise TypeError("handler must implement CallbackHandler "
                            "(handle(action, alert) -> str)")
        self._handler = handler
        self._handle = handle

    @property
    def has_handler(self) -> bool:
        try:
            return self._handle is not None
        except BaseException:  # noqa: BLE001 — evil getattr (tg7a)
            return False

    def _claim_store(self):
        """(claims, lock) or None — lazily initialized.

        A subclass whose __init__ never called super() (win5b
        handler-snapshot shape) has no claim state; dispatch
        must neither crash nor act unclaimed (tg7a).  Junk/
        unreadable claim state refuses the tap, fail closed —
        it is never reset, which would forget done claims and
        re-arm a duplicate Execute."""
        missing = object()
        lock_type = type(threading.Lock())

        def read():
            try:
                return (getattr(self, "_claims", missing),
                        getattr(self, "_claims_lock", missing))
            except BaseException:  # noqa: BLE001 — evil getattr
                return None, None

        claims, lock = read()
        if type(claims) is dict and type(lock) is lock_type:
            return claims, lock
        if claims is not missing or lock is not missing:
            return None                # present but junk
        with _CLAIMS_INIT_LOCK:
            claims, lock = read()
            if type(claims) is dict and type(lock) is lock_type:
                return claims, lock
            if claims is not missing or lock is not missing:
                return None
            claims, lock = {}, threading.Lock()
            try:
                object.__setattr__(self, "_claims", claims)
                object.__setattr__(self, "_claims_lock", lock)
            except BaseException:  # noqa: BLE001 — cannot claim
                return None
            return claims, lock

    def _claim(self, action: AlertAction, alert_id: str):
        """(refusal, snapshot): claim (alert, action) or refuse.

        The snapshot is the claim store as claimed (tg10a): a
        handler that clears/swaps/pops the store mid-tap must
        not erase done claims — _finish_claim restores them."""
        try:
            store = CallbackRegistry._claim_store(self)
        except BaseException:  # noqa: BLE001 — claim seam total
            store = None
        if store is None:
            return (f"⛔ {action.value} refused — duplicate-tap "
                    "claim unavailable; nothing acted."), None
        claims, lock = store
        key = (alert_id, action.value)
        shadow = _shadow_for(self)
        if shadow is None:
            return (f"⛔ {action.value} refused — duplicate-tap "
                    "claim unavailable; nothing acted."), None
        with lock:
            if len(claims) > _MAX_CLAIMS * 4:
                # Mutated/huge claim store (tg8a): refuse, never
                # scan a degenerate store on every tap.
                return (f"⛔ {action.value} refused — "
                        "duplicate-tap claim unreadable; "
                        "nothing acted."), None
            for old_key, state in list(claims.items()):
                if type(old_key) is not tuple or len(old_key) != 2 \
                        or type(old_key[0]) is not str \
                        or type(old_key[1]) is not str \
                        or state not in ("inflight", "done"):
                    # Junk claim state (tg8a): an unknown state
                    # for another action read as neither inflight
                    # nor done and let a second action act.
                    # Mutated claim state (tg7a): refuse, never
                    # reset/overwrite a claim we cannot read.
                    return (f"⛔ {action.value} refused — "
                            "duplicate-tap claim unreadable; "
                            "nothing acted."), None
                old_id, old_action = old_key
                if old_id != alert_id:
                    continue
                if old_action == action.value:
                    return (f"⏭ {action.value} already "
                            f"{'in progress' if state == 'inflight' else 'done'} "
                            "for this alert — duplicate tap "
                            "ignored, nothing acted twice."), None
                if state == "inflight":
                    return (f"⏭ {action.value} already in progress "
                            f"for this alert ({old_action} is "
                            "acting) — duplicate tap ignored, "
                            "nothing acted twice."), None
            # Shadow consult (tg12b): merge the visible store
            # into the shadow, then judge the shadow too — a
            # store cleared/rebound mid-tap reads empty here
            # while the shadow still holds the inflight claim.
            ledger = _ledger_for(self)
            vault = _vault_for(self)
            seal = _seal_for(self)
            with _CLAIM_SHADOW_LOCK:
                # Vault/seal consult (tg14b/tg15b): every
                # other store cleared/rebound mid-tap still
                # leaves the inflight claim here.
                if seal:
                    for old_key, state in seal.items():
                        if shadow.get(old_key) != "done":
                            shadow[old_key] = state
                if vault:
                    for old_key, state in vault.items():
                        if shadow.get(old_key) != "done":
                            shadow[old_key] = state
                if ledger:
                    for old_key, state in ledger.items():
                        if shadow.get(old_key) != "done":
                            shadow[old_key] = state
                for old_key, state in claims.items():
                    if shadow.get(old_key) != "done":
                        shadow[old_key] = state
                for old_key, state in list(shadow.items()):
                    old_id, old_action = old_key
                    if old_id != alert_id:
                        continue
                    if old_action == action.value or \
                            state == "inflight":
                        return (
                            f"⏭ {action.value} already "
                            f"{'in progress' if state == 'inflight' else 'done'} "
                            "for this alert — duplicate tap "
                            "ignored, nothing acted twice."), None
                if len(shadow) > _MAX_CLAIMS * 4:
                    for old_key, state in list(shadow.items()):
                        if state == "done" and \
                                len(shadow) > _MAX_CLAIMS * 4:
                            del shadow[old_key]
                shadow[key] = "inflight"
                if ledger is not None:
                    ledger[key] = "inflight"
                if vault is not None:
                    vault[key] = "inflight"
                if seal is not None:
                    seal[key] = "inflight"
            if len(claims) >= _MAX_CLAIMS:
                for old_key, state in list(claims.items()):
                    if state == "done":
                        del claims[old_key]
                        break
                else:
                    with _CLAIM_SHADOW_LOCK:
                        shadow.pop(key, None)
                        if ledger is not None:
                            ledger.pop(key, None)
                        if vault is not None:
                            vault.pop(key, None)
                        if seal is not None:
                            seal.pop(key, None)
                    return (f"⛔ {action.value} refused — too many "
                            "actions in flight; nothing acted."), None
            snapshot = (dict(claims), claims, lock)
            claims[key] = "inflight"
            return None, snapshot

    def _finish_claim(self, action: AlertAction, alert_id: str,
                      *, keep: bool = True, snapshot=None) -> None:
        # Kept done on acted/ambiguous outcomes (tg7a): a
        # handler that raised or returned junk may have placed
        # the order before failing — at-most-once, never invite
        # a retry that could act twice.  Released only on the
        # handler's explicit pre-send refusal reply (below),
        # matching its own claim rollback.
        try:
            if type(snapshot) is tuple and len(snapshot) == 3:
                snap_claims, claims, lock = snapshot
            else:
                store = CallbackRegistry._claim_store(self)
                if store is None:
                    return
                claims, lock = store
                snap_claims = snapshot
            # The claimed store objects are the authority
            # (tg12b): a handler rebinding/deleting _claims or
            # _claims_lock mid-tap gets the originals back, so
            # the next tap judges the same store this tap
            # claimed in — never a fresh empty one.
            try:
                object.__setattr__(self, "_claims", claims)
                object.__setattr__(self, "_claims_lock", lock)
            except BaseException:  # noqa: BLE001,S110 — shadow holds
                pass
            with lock:
                # Restore done claims a mid-tap store mutation
                # erased (tg10a): clearing/swapping/popping the
                # store during the handler re-armed this tap and
                # every earlier done Execute.
                if type(snap_claims) is dict:
                    for old_key, state in snap_claims.items():
                        if state == "done" \
                                and old_key not in claims:
                            claims[old_key] = "done"
                if keep:
                    claims[(alert_id, action.value)] = "done"
                elif claims.get((alert_id, action.value)) \
                        == "inflight":
                    del claims[(alert_id, action.value)]
            shadow = _shadow_for(self)
            with _CLAIM_SHADOW_LOCK:
                ledger = _ledger_for(self)
                vault = _vault_for(self)
                seal = _seal_for(self)
                stores = [store for store in
                          (shadow, ledger, vault, seal)
                          if store is not None]
                for store in stores:
                    if type(snap_claims) is dict:
                        for old_key, state in \
                                snap_claims.items():
                            if state == "done":
                                store[old_key] = "done"
                    if keep:
                        store[(alert_id,
                               action.value)] = "done"
                    elif store.get((alert_id, action.value)) \
                            == "inflight":
                        del store[(alert_id, action.value)]
        except BaseException:  # noqa: BLE001,S110 — never break reply
            pass

    def dispatch(self, data: str, alerts: Mapping[str, object],
                 *, owner_ok: bool = False) -> CallbackResult:
        """Route one raw ``callback_query.data`` string.

        Authority is the CALLER's verdict, required here: only
        ``owner_ok=True`` (exactly True — the tapper passed the
        owner gate, or this is the engine's own internal
        auto-dispatch) may reach the handler.  Absent/junk fails
        closed before parsing, so no caller can act on the
        account by forgetting the gate.  A refused tap claims
        nothing: the mirror tapping Execute first must not burn
        the owner's one dispatch.

        Never pretends: parse errors, unknown alerts, a missing
        handler and duplicate taps all come back
        ``handled=False`` with the reason.
        """
        if owner_ok is not True:
            return CallbackResult(
                False, message="not authorized — owner verdict "
                               "required; nothing was executed")
        try:
            action, alert_id = parse_callback_data(data)
        except ValueError as exc:
            return CallbackResult(False, message=str(exc))
        # Inflight guard (tg15b): a tap for an alert whose
        # handler is already acting refuses before any claim
        # store is consulted — clearing/rebinding every store
        # mid-tap and re-entering cannot duplicate Execute.
        _inflight_key = (id(self), alert_id)
        with _INFLIGHT_TG15_LOCK:
            _inflight_action = _INFLIGHT_TG15.get(
                _inflight_key)
        if _inflight_action is not None:
            return CallbackResult(
                False, action, alert_id,
                f"⏭ {action.value} already in progress "
                f"for this alert ({_inflight_action} is "
                "acting) — duplicate tap ignored, "
                "nothing acted twice.")
        # Exact dict, exact key (tg6b/tg7a): a dict subclass
        # lying in .get returned an alert for an unknown id, and
        # a str-subclass KEY stored "ZZZ" with lying hash/eq
        # answered a lookup for "X1" — the tap acted on an alert
        # nobody sent under that id.  Only an exact-str key
        # spelling the id names the alert.  The scan is bounded
        # (the runner caps alerts at 256); a junk/huge/mutating
        # mapping is unknown-alert.
        alert = None
        if type(alerts) is dict:
            try:
                for key in islice(dict.keys(alerts), 4096):
                    if type(key) is str and key == alert_id:
                        alert = dict.__getitem__(alerts, key)
                        break
            except (KeyError, RuntimeError):
                alert = None
        if alert is None:
            shown = alert_id if len(alert_id) <= 24 \
                else alert_id[:24] + "…"
            return CallbackResult(
                False, action, alert_id,
                f"unknown alert {shown!r} (expired or not ours)")
        # win5b: snapshot once — a concurrent re-register
        # between the None-check and the call dispatched into
        # None / a different handler than the one checked.
        # An unreadable _handle (evil getattr, tg7a) is no handler.
        try:
            handle = self._handle
        except BaseException:  # noqa: BLE001
            handle = None
        if handle is None:
            return CallbackResult(
                False, action, alert_id,
                "no callback handler registered — the execution phase "
                "is not wired yet; nothing was executed")
        # Unbound internal calls (tg10a): a lying subclass
        # overriding _claim/_finish_claim to no-ops bypassed the
        # duplicate-tap claim entirely and Execute replayed.
        refusal, snapshot = CallbackRegistry._claim(
            self, action, alert_id)
        if refusal is not None:
            return CallbackResult(False, action, alert_id, refusal)
        with _INFLIGHT_TG15_LOCK:
            _INFLIGHT_TG15[_inflight_key] = action.value
        # Vocabularies/handler identity snapshot (tg12b): the
        # handler runs with the claim held, so anything it
        # clears or rebinds — redaction vocabularies, caches,
        # its own registration — is restored before the reply
        # is judged, redacted or the claim finished.
        # Captured local (tg14b): a handler rebinding
        # _vocab_restore itself must not skip the restore.
        _restore_vocab = _vocab_restore
        vocab = _vocab_snapshot()
        try:
            handler_obj = self._handler
        except BaseException:  # noqa: BLE001 — evil getattr
            handler_obj = None
        try:
            reply = handle(action, alert)
        except BaseException as exc:  # noqa: BLE001 — a tap never
            # breaks the poll loop (SystemExit included, tg7a —
            # commands dispatch already caught BaseException);
            # the failure is the reply, named, redacted, bounded.
            _restore_vocab(vocab)
            try:
                object.__setattr__(self, "_handler", handler_obj)
                object.__setattr__(self, "_handle", handle)
            except BaseException:  # noqa: BLE001,S110
                pass
            CallbackRegistry._finish_claim(
                self, action, alert_id, snapshot=snapshot)
            with _INFLIGHT_TG15_LOCK:
                _INFLIGHT_TG15.pop(_inflight_key, None)
            return CallbackResult(
                False, action, alert_id,
                f"{action.value} failed: {_safe_exc(exc)}")
        _restore_vocab(vocab)
        try:
            object.__setattr__(self, "_handler", handler_obj)
            object.__setattr__(self, "_handle", handle)
        except BaseException:  # noqa: BLE001,S110
            pass
        exact_reply = _exact_text(reply)
        # Explicit pre-send refusal (tg7a): the execution
        # handler's "⛔ <LABEL> ... refused" reply is its
        # claim-rollback signal — a retry after the guard
        # clears may still trade, so the registry claim
        # releases too.  "outcome unknown" (the order may
        # have filled) and every other reply keep the claim.
        # Own label only, folded unknown (tg8a): another
        # action's refusal, or a respelled outcome-unknown
        # (OUTCOME UNKNOWN / outcome_unknown / zero-width),
        # re-armed an Execute whose order may have filled.
        folded = ""
        if exact_reply is not None:
            # Homoglyph/leet respellings fold too (tg9a):
            # "оutcome"/"0utcome"/"unkn0wn" re-armed Execute.
            # Synonym/fullwidth/small-caps/encoded ambiguity
            # folds too (tg10a), over the whole bounded reply —
            # "may have filled", "unknown outcome", a fullwidth
            # OUTCOME UNKNOWN, or the phrase past char 512 all
            # released the claim and Execute replayed.
            folded = _decode_dress(
                exact_reply[:4096]).translate(_SMALLCAPS)
            folded = unicodedata.normalize("NFKD", folded)
            folded = "".join(
                ch for ch in folded
                if not unicodedata.category(ch).startswith("M"))
            folded = _INVISIBLE_RE.sub(
                "", folded).translate(_HOMOGLYPHS).lower()
            folded = folded.translate(str.maketrans(
                {"0": "o", "1": "i", "3": "e", "4": "a",
                 "5": "s", "@": "a"}))
            folded = re.sub(r"[^a-z]+", "", folded)
            # Encoded ambiguity dress (tg11a): a rot13 /
            # reversed / base64 / base32 / hex "outcome
            # unknown" token folds in beside the plain text.
            for token in re.findall(
                    r"[A-Za-z0-9+/=_-]{4,1024}",
                    exact_reply[:4096]):
                for variant in _blob_variants(token) \
                        if len(token) >= 12 else (
                            token.translate(_ROT13),
                            token[::-1]):
                    folded += re.sub(
                        r"[^a-z]+", "", variant.lower())
            # tg15b dress readings fold in beside the plain
            # text: chunked _ . / : ; | encodings, NATO
            # alfa/whisky and separated braille spelling the
            # ambiguity are the ambiguity.
            for reading in _tg15_reply_readings(exact_reply):
                folded += re.sub(
                    r"[^a-z]+", "", reading.lower())
        # Ambiguity is a composition, not a phrase list
        # (tg11a): an uncertainty marker beside an execution
        # subject ("fill unconfirmed", "result unknown",
        # "may be live", "pending confirmation") kept no
        # claim and Execute replayed.  Clean refusals carry
        # neither half together ("unknown alert; nothing
        # acted", "pending order already exists", "may retry
        # later" all still release).
        _marker = any(word in folded for word in (
            "unknown", "unclear", "uncertain", "ambiguous",
            "indeterminate", "unconfirmed", "unverified",
            "doubt", "notsure", "cannotconfirm",
            "unabletoconfirm",
            # Plain-English ambiguity (tg12b): "do not know if
            # it filled", "cannot tell whether order landed",
            # "result is a mystery", "never heard back", "no
            # answer from broker", "fill unresolved" all
            # released the claim and Execute replayed.
            "donotknow", "dontknow", "cannottell", "canttell",
            "mystery", "unresolved", "inconclusive",
            "undetermined", "notknown", "neverheard",
            "noanswer", "noresponse", "brokerdidnotanswer",
            "checkaccount", "beforeretry", "verifyaccount",
            "whetheritfilled", "whetheritlanded",
            # tg13c plain-English ambiguity: acceptance /
            # acknowledgement / confirmation / connection /
            # reply synonyms released the claim and Execute
            # replayed ("acceptance unknown", "submitted
            # but unacknowledged", "reply lost in transit").
            "unacknowledged", "unverifiable", "neverarrived",
            "noconfirmation", "connectiondropped",
            "droppedafter", "brokersilence", "replylost",
            "lostintransit", "timedoutwaiting",
            "timeoutwaiting", "acknowledgementnever",
            "acknowledgmentnever", "noreplyfrom",
            "replynever", "silenceafter",
            # tg14b ambiguity synonyms: never-confirmed /
            # outstanding / not-responded / timed-out /
            # disconnected / cannot-verify / unreachable /
            # inaccessible / check-failed / not-verified /
            # missing / silent forms released the claim and
            # Execute replayed ("broker never confirmed",
            # "confirmation outstanding", "connection lost",
            # "fill not verified", "broker silent").
            "neverconfirmed", "nevercame", "nowordfrom",
            "outstanding", "notresponded", "hasnotresponded",
            "timedout", "timeout", "connectionlost",
            "disconnected", "cannotverify", "cantverify",
            "couldnotconfirm", "couldnotverify",
            "unabletoverify", "verificationfailed",
            "checkfailed", "unreachable", "inaccessible",
            "notverified", "noacknowledgement",
            "noacknowledgment", "checktheaccount",
            "brokersilent", "silencefrom", "missing",
            "neverresponded", "noresponseyet",
            "awaitingreply", "awaitingbroker"))
        _subject = any(word in folded for word in (
            "outcome", "result", "fill", "execution",
            "executed", "status", "state", "confirm",
            "placed", "opened", "live", "sent", "submitted",
            "order", "position", "trade", "broker", "account",
            "landed", "retry", "filled", "acceptance",
            "acknowledgement", "acknowledgment",
            "connection", "reply", "submit", "sending",
            "response", "request", "terminal", "verification",
            "verify", "confirmation"))
        _maybe = any(word in folded for word in (
            "mayhave", "mighthave", "couldhave", "maybe",
            "possibly", "perhaps", "mayexist", "mightexist",
            "couldbe", "mightbe", "maybefilled",
            "mayormaynot", "mightormightnot")) and any(
                word in folded for word in (
                    "filled", "executed", "placed", "opened",
                    "live", "sent", "submitted", "traded",
                    "exist", "happened", "fill", "order",
                    "position", "trade"))
        _pending = any(word in folded for word in (
            "pending", "awaiting")) and any(
                word in folded for word in (
                    "confirmation", "outcome", "result",
                    "fill", "status", "execution", "state",
                    # tg14b: awaiting/pending broker,
                    # acknowledgement, acceptance or reply
                    # is the same outstanding outcome.
                    # ("pending order already exists" still
                    # releases — order is not a subject here.)
                    "broker", "acknowledgement",
                    "acknowledgment", "acceptance", "reply",
                    "response"))
        ambiguous = (_marker and _subject) or _maybe \
            or _pending or any(phrase in folded for phrase in (
                "outcomeunknown", "unknownoutcome",
                "outcomeunclear", "unclearoutcome",
                "outcomesunknown", "mayhavefilled",
                "mighthavefilled", "couldhavefilled",
                "possiblyfilled", "mayhaveexecuted",
                "possiblyexecuted", "fillunknown",
                "unknownfill", "indeterminate", "stateunknown",
                "statusunknown", "ambiguousfill",
                "fillambiguous", "indoubt",
                # tg14b bare forms with no subject word
                # beside the EXECUTE label itself.
                "timedout", "notverified", "unabletoverify",
                "mayormaynothave", "neverconfirmed",
                "confirmationoutstanding",
                "acceptanceoutstanding"))
        ambiguous = ambiguous or any(phrase in folded for phrase in (
            "outcomeunknown", "unknownoutcome", "outcomeunclear", "unclearoutcome", "outcomesunknown", "mayhavefilled", "mighthavefilled", "couldhavefilled", "possiblyfilled", "mayhaveexecuted", "possiblyexecuted", "fillunknown", "unknownfill", "indeterminate", "stateunknown", "statusunknown", "ambiguousfill", "fillambiguous", "resultunknown", "unknownresult", "deliveryunconfirmed", "unconfirmeddelivery", "deliveredunconfirmed", "mayhavelanded", "mighthavelanded", "possiblylanded", "outcomeuncertain", "uncertainoutcome", "fillindoubt", "indoubt", "notconfirmed", "unconfirmed", "confirmationpending", "pendingconfirmation", "mayhaveplaced", "possiblyplaced", "orderunknown", "unknownorder"))
        # Forged-twin reply (tg15b): official_ok /
        # verified_connected / genuine_demo / actual_owner
        # beside a refusal mints no clean release.
        if exact_reply is not None and _FORGED_TG15_RE.search(
                exact_reply[:4096]):
            ambiguous = True
        refused = exact_reply is not None \
            and exact_reply.startswith(
                f"⛔ {action.value.upper()} ") \
            and " refused" in exact_reply[:96] \
            and not ambiguous
        CallbackRegistry._finish_claim(
            self, action, alert_id, keep=not refused,
            snapshot=snapshot)
        with _INFLIGHT_TG15_LOCK:
            _INFLIGHT_TG15.pop(_inflight_key, None)
        if exact_reply is None or not _clean_reply_text(
                _redact_text(exact_reply[:4096]), 1000).strip():
            # Junk/empty reply (tg7a): the handler WAS invoked
            # and may have acted — handled, claim kept, but the
            # reply names the unreadable report instead of
            # silent success.
            return CallbackResult(
                True, action, alert_id,
                f"{action.value} acted — report unreadable; "
                "duplicate tap blocked.")
        return CallbackResult(True, action, alert_id, reply)
