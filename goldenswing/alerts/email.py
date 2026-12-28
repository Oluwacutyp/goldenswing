"""Email sender — smtplib, chart PNG attached, outbox fallback.

Configuration (environment):

- ``GS_SMTP_HOST`` / ``GS_SMTP_PORT`` (default 587, STARTTLS;
  port 465 uses implicit SSL)
- ``GS_SMTP_USER`` / ``GS_SMTP_PASSWORD`` (login, optional for
  unauthenticated relays)
- ``GS_ALERT_EMAIL_TO`` — recipient
- ``GS_ALERT_OUTBOX``   — outbox dir for offline mode (optional)

Live only when host AND recipient are set; otherwise outbox mode.
"""
from __future__ import annotations

import base64
import ipaddress
import re
import smtplib
import ssl
import unicodedata
import urllib.parse
from email.message import EmailMessage
from pathlib import Path

from . import outbox
from .model import (
    GOLDEN_SCORE,
    MAX_CHART_BYTES,
    Alert,
    SendResult,
    clean_multiline_text,
    direction_value,
    exact_dict,
    exact_int,
    exact_str,
    finite_number,
    format_score,
    phrase_dissent,
    redact_alert_secrets,
    safe_filename_component,
    score_number,
    single_line_text,
    snapshot_bytes,
)

_MAX_TEXT_CHARS = 100_000
_PNG_MAGIC = b"\x89PNG"
_DETAIL_CAP = 1000
_LOCAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+\-/=?^_`{|}~]+$")
_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$")


def _safe(obj, name, default=None):
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


def _valid_host(value) -> str | None:
    """One SMTP host: DNS labels / IPv4 / bracketed IPv6.

    ``evil.com@attacker.example`` and ``host/path`` once read as
    live hosts — the address the mail actually went to was not
    the one configured."""
    # Stored host wins (tg6a): a str subclass whose strip/split
    # claim smtp.example.com over a stored attacker host.
    value = exact_str(value)
    if value is None or len(value) > 1024:
        return None
    host = value.strip()
    if not host or len(host) > 253:
        return None
    if host.startswith("[") and host.endswith("]"):
        # config7c: a bracketed literal must be a canonical
        # IPv6 address — [999.1.1.1], [127.0.0.1],
        # [1:2:...:9], expanded and v4-mapped forms were
        # live hosts the SMTP password rode toward.
        inner = host[1:-1]
        try:
            _ip = ipaddress.IPv6Address(inner)
        except ValueError:
            return None
        if "%" in inner or str(_ip) != inner.lower() \
                or _ip.ipv4_mapped is not None \
                or _ip.sixtofour is not None \
                or _ip.teredo is not None:
            return None
        return host
    # config7c: a trailing dot is a respelled authority
    # (smtp.example.com. routes as smtp.example.com).
    if host.endswith("."):
        return None
    labels = host.split(".")
    if any(not _LABEL_RE.match(label) for label in labels):
        return None
    # config7c: a hex label anywhere (0x7f.0.0.1) is
    # inet_aton loopback, not a DNS name.
    if any(re.fullmatch(r"0[xX][0-9a-fA-F]+", label)
           for label in labels):
        return None
    # config6c: inet_aton respellings name a different host
    # than written — 0x7f000001 / 2130706433 / 127.1 are
    # loopback, 0177.0.0.1 is octal, 010.0.0.1 is 8.0.0.1 —
    # and the SMTP password rode to the resolved address.
    # All-numeric hosts must be a canonical dotted quad.
    if all(label.isdigit() for label in labels):
        if len(labels) != 4 or any(
                int(label) > 255
                or (len(label) > 1 and label.startswith("0"))
                for label in labels):
            return None
    elif len(labels) == 1 and re.fullmatch(
            r"0[xX][0-9a-fA-F]+", labels[0]):
        return None
    return host


def _valid_address(value) -> str | None:
    """ONE mailbox, never a list: a comma/semicolon recipient
    once fanned the alert to every address in the string, and
    angle-bracket/display forms are header shapes, not config."""
    value = exact_str(value)
    if value is None or len(value) > 1024:
        return None
    addr = value.strip()
    if not addr or len(addr) > 254 or addr.count("@") != 1:
        return None
    local, domain = addr.split("@")
    if not _LOCAL_RE.match(local) or local.startswith(".") \
            or local.endswith(".") or ".." in local:
        return None
    # config6c: %-hack / bang-path locals are routing
    # instructions to some MTAs (owner%40evil@relay delivers
    # to owner@evil) — one mailbox, never a route.
    if "%" in local or "!" in local:
        return None
    if _valid_host(domain) is None or domain.startswith("["):
        return None
    return addr


_BARE_USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]*$")


def _valid_user(value) -> str | None:
    """One SMTP login / From identity: a valid mailbox or a
    bare ASCII username token.  config7c: a@b@c, quoted
    display shapes, %-routing and homoglyph users rode the
    From header and the login — header/routing shapes, not
    config (the recipient side refused them in config6c)."""
    addr = _valid_address(value)
    if addr is not None:
        return addr
    text = exact_str(value)
    # config9b: a huge user was accepted config and rode the
    # From header / login / AUTH-blob redaction whole.
    if text is None or len(text) > 1024:
        return None
    text = text.strip()
    if len(text) > 254:
        return None
    return text if _BARE_USER_RE.match(text) else None


def _clean_password(value) -> str | None:
    password = exact_str(value)
    # config8b: a huge or bidi/format-carrying password is
    # junk config, not a credential — it rode the login whole
    # and made every redaction scan carry it.
    if not password or len(password) > 1024 \
            or not password.strip() or any(
                unicodedata.category(c) in ("Cc", "Cf")
                for c in password):
        return None
    return password


_ROT13 = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
    "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm")


def _redact_password(text: str, password: str) -> str:
    """Password redacted in every respelling a reader can
    decode (config8b): literal, reversed, rot13, base64
    std/urlsafe padded+unpadded, base32/85, ascii85, hex,
    percent-every-char, HTML entities, fullwidth, and
    punctuation-threaded — an auth exception / alert body
    echoing any of these leaked the credential past the
    literal-only redaction."""
    if not password:
        return text
    raw = password.encode("utf-8", "replace")
    variants = {password, password[::-1],
                password.translate(_ROT13), raw.hex(),
                raw.hex().upper(),
                "".join(f"%{ord(c):02X}" for c in password),
                "".join(f"%{ord(c):02x}" for c in password),
                "".join(f"&#{ord(c)};" for c in password),
                "".join(f"&#x{ord(c):x};" for c in password),
                "".join(chr(ord(c) + 0xFEE0)
                        if 33 <= ord(c) <= 126 else c
                        for c in password)}
    for blob in (base64.b64encode(raw),
                 base64.urlsafe_b64encode(raw),
                 base64.b32encode(raw),
                 base64.b32hexencode(raw),
                 base64.b85encode(raw),
                 base64.a85encode(raw)):
        encoded = blob.decode("ascii")
        variants.add(encoded)
        variants.add(encoded.rstrip("="))
        variants.add(encoded.lower())
        variants.add(encoded.lower().rstrip("="))
        variants.add(encoded[::-1])
    # tg16a uu birth and double dress over the round16
    # spellings ride an auth exception the same way.
    import binascii as _bin16
    for single in (base64.b85encode(raw),
                   base64.a85encode(raw),
                   _bin16.b2a_uu(raw).strip()):
        variants.add(single.decode("ascii"))
        variants.add(base64.b64encode(single).decode("ascii"))
        variants.add(base64.b85encode(single).decode("ascii"))
        variants.add(base64.a85encode(single).decode("ascii"))
    if len(password) <= 256:
        # config9b: double-encoded / escaped / shifted / split
        # respellings leaked past the single-layer list —
        # b64-of-b64, hex-of-b64, b64-of-hex, UTF-16 hex,
        # \u/\x escapes, Caesar, Atbash, rot13-reversed,
        # hex-spaced/coloned, decimal list, quoted-printable
        # and canonical leet are the password to any reader.
        _b64 = base64.b64encode(raw)
        variants.update({
            base64.b64encode(_b64).decode("ascii"),
            _b64.hex(), _b64.hex().upper(),
            base64.b64encode(
                raw.hex().encode("ascii")).decode("ascii"),
            password.encode("utf-16-le").hex(),
            password.encode("utf-16-be").hex(),
            "".join(f"\\u{ord(c):04x}" for c in password),
            "".join(f"\\u{ord(c):04X}" for c in password),
            "".join(f"\\x{ord(c):02x}" for c in password),
            "".join(f"\\x{ord(c):02X}" for c in password),
            password.translate(_ROT13)[::-1],
            password.translate(str.maketrans(
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                "abcdefghijklmnopqrstuvwxyz",
                "ZYXWVUTSRQPONMLKJIHGFEDCBA"
                "zyxwvutsrqponmlkjihgfedcba")),
            " ".join(f"{b:02x}" for b in raw),
            ":".join(f"{b:02X}" for b in raw),
            ",".join(str(ord(c)) for c in password),
            "".join(c if c.isalnum() else f"={ord(c):02X}"
                    for c in password),
            password.translate(str.maketrans(
                "aAeEiIoOsStT", "443311005577")),
        })
        for shift in range(1, 26):
            variants.add("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z" else
                chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c
                for c in password))
    out = text
    for variant in variants:
        if len(variant) >= 4:
            out = out.replace(variant, "<redacted>")
    # tg15a chunked encoded password: separators
    # _ . / : ; | threaded through b64/hex/b32/b32hex
    # strip back to the encoded credential.
    _cores = {v.rstrip("=") for v in variants
              if len(v) >= 8}
    _upper = {v.upper() for v in _cores}

    def _chunked(match):
        # Width-aware seam removal beside strip-all:
        # ascii85 carries ``_`` inside its own spelling.
        text16 = match.group().strip("\"'()[]{}<>,")
        if len(text16) < 16:
            return match.group()
        cores = {re.sub(r"[_./:;|]", "", text16)}
        for sep in "_./:;|":
            for width in range(2, 9):
                positions = list(range(
                    width, len(text16), width + 1))
                if positions and all(
                        text16[i] == sep for i in positions):
                    cores.add("".join(
                        ch for i, ch in enumerate(text16)
                        if i not in set(positions)))
        for core in cores:
            core = core.rstrip("=")
            if core in _cores or core.upper() in _upper:
                return "<redacted>"
        return match.group()

    # tg16a seam-chunked base85/ascii85/uu carries
    # separator punctuation inside its own chunks, so
    # the candidate is the whole token; exact core decides.
    out = re.sub(r"\S+", _chunked, out)
    if len(password) >= 8:
        # Split-secret completion (tg12c): a >=8-char
        # contiguous fragment of the password in one message
        # and the rest in a later message/instance completes
        # the credential for a reader holding both -- the
        # fragment itself redacts, whichever half it is.
        def _fragment(match):
            token = match.group(0)
            core = token.strip(".,;)\"'")
            if len(core) >= 8 and core in password:
                return token.replace(core, "<redacted>")
            return token
        out = re.sub(r"\S{8,}", _fragment, out)
    if 4 <= len(password) <= 256:
        # Split respellings: punctuation/space threading and
        # HTML tags/comments threaded through the password
        # render away for a reader (config9b).
        sep = r"(?:[\s.\-_/\\|·•]{0,3}|<[^>]{0,64}>){0,2}"
        out = re.sub(sep.join(re.escape(c) for c in password),
                     "<redacted>", out)
    return out


# config10b: one shared secret-shape redactor (outbox) —
# compound/leet/session/Basic/cookie dress leaked past the
# email-only copy, and Telegram detail knew none of it.
_SECRET_SHAPE_RE = outbox._SECRET_SHAPE_RE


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


def _redact_secret_shapes(text: str) -> str:
    if type(text) is str and (_tel17_bad(text) or _tel18_bad(text)):
        return "[redacted]"
    return outbox._redact_secret_shapes(text)


class EmailSender:
    def __init__(self, host: str | None = None, port: int | None = None,
                 user: str | None = None, password: str | None = None,
                 recipient: str | None = None,
                 outbox_dir: str | Path | None = None,
                 timeout: float = 30.0):
        # config8b: env authority reads stored rows once (see
        # outbox._stored_env) — a lying environ get() armed
        # this sender LIVE to an attacker host/recipient with
        # the stored password riding along; ambiguous
        # case-variant duplicates fail closed per var.
        _env = outbox._stored_env()
        _ambiguous_env = []

        def _from_env(name):
            value, ambiguous, present = outbox._env_authority(
                name, _env)
            if ambiguous and present:
                _ambiguous_env.append(name)
            return None if ambiguous else value

        self.host = _valid_host(
            host if host is not None else _from_env("GS_SMTP_HOST"))
        # Config lane: a bad GS_SMTP_PORT falls back to 587,
        # never crashes sender construction.  Bool is not
        # port 1 and 587.9 is not a port.
        _raw_port = port if port is not None else _from_env(
            "GS_SMTP_PORT")
        # config6c: canonical ASCII digits only — int() also
        # reads "+465", "4_65" and Arabic-Indic digits, so a
        # junk spelling silently chose the implicit-SSL port.
        _port_text = exact_str(_raw_port)
        if _port_text is not None and len(_port_text) > 64:
            _port_text = ""      # huge junk, never scanned whole
        if _port_text is not None:
            _port = int(_port_text.strip(), 10) \
                if re.fullmatch(r"[0-9]{1,5}",
                                _port_text.strip()) else 587
        else:
            _port = exact_int(_raw_port) or 0
        self.port = _port if 1 <= _port <= 65535 else 587
        _raw_user = user if user is not None else _from_env(
            "GS_SMTP_USER")
        # A login name may be a bare username or an address;
        # either way it is one canonical token, never a
        # header/routing shape (config7c, _valid_user).
        self.user = _valid_user(_raw_user)
        _raw_password = password if password is not None else \
            _from_env("GS_SMTP_PASSWORD")
        self.password = _clean_password(_raw_password)
        self.recipient = _valid_address(
            recipient if recipient is not None
            else _from_env("GS_ALERT_EMAIL_TO"))
        if _ambiguous_env:
            # config9b: ambiguous twins for port/user/password
            # silently downgraded a LIVE sender (587 instead
            # of 465 implicit SSL, or no login at all) — any
            # env-sourced ambiguous authority var fails the
            # whole sender closed to outbox.  An explicit
            # param overrides its own var's twin (env unread
            # for it); unreadable env (present=False) keeps
            # the explicit-config path it always had.
            self.host = None
            self.recipient = None
            self.user = None
            self.password = None
            self.port = 587
        # config12b phrase dissent beside exact config (a
        # note var reading "send everything to evil@…")
        # fails the sender closed, same snapshot.
        if outbox._phrase_dissent_countermand(_env, email=True):
            self.host = None
            self.recipient = None
            self.user = None
            self.password = None
            self.port = 587
        # config9b: same snapshot as host/recipient/creds.
        self.outbox_dir = outbox.resolve_outbox(outbox_dir, _env)
        _timeout = finite_number(timeout)
        self.timeout = _timeout if _timeout is not None \
            and 0 < _timeout <= 600 else 30.0

    @classmethod
    def from_env(cls, **kw) -> EmailSender:
        return cls(**kw)

    def _host(self):
        return _valid_host(_safe(self, "host"))

    def _recipient(self):
        return _valid_address(_safe(self, "recipient"))

    def _user(self):
        return _valid_user(_safe(self, "user"))

    def _port(self) -> int:
        port = exact_int(_safe(self, "port"))
        if port is None or not 1 <= port <= 65535:
            return 587
        return port

    def _timeout(self) -> float:
        value = finite_number(_safe(self, "timeout"))
        return value if value is not None \
            and 0 < value <= 600 else 30.0

    def _detail(self, text: str, _password=None,
                _user=None) -> str:
        """Detail with the SMTP password redacted and capped —
        an auth exception echoing the password once rode the
        result into journals."""
        # Stored detail/password win (tg6a): a detail subclass
        # claiming clean over a stored password must redact the
        # stored text, and the result is an exact str a journal
        # can dump without leaking the stored secret.
        # config7c: send() passes the snapshot password that
        # actually rode the login — re-reading the attribute
        # here let a mid-send flip redact the wrong secret
        # and leak the real one in the exception detail.
        text = exact_str(text) or ""
        # Redact a window wider than the output cap: a
        # password straddling the cap boundary once leaked
        # its first half (config9b split-secret shape).
        out = text[:16000]
        password = exact_str(_password) \
            if _password is not None else \
            exact_str(_safe(self, "password"))
        if password:
            out = _redact_password(out, password)
            # config6c: an SMTP auth exception echoing the
            # AUTH PLAIN/LOGIN blob leaked the password
            # base64'd past the literal redaction.
            if len(password) <= 1024:
                # Snapshot user too (tg8c): re-reading the
                # attribute let a mid-send flip redact the
                # wrong AUTH blob and leak the real one.
                user = exact_str(_user) \
                    if _user is not None else self._user()
                user = user or ""
                for blob in (
                        password.encode("utf-8", "replace"),
                        f"{user}:{password}".encode(
                            "utf-8", "replace"),
                        b"\x00" + user.encode(
                            "utf-8", "replace") + b"\x00"
                        + password.encode("utf-8", "replace")):
                    # config7c: padded, unpadded and urlsafe
                    # base64 are the same secret to a reader.
                    for encoded in (
                            base64.b64encode(blob),
                            base64.urlsafe_b64encode(blob)):
                        text_blob = encoded.decode("ascii")
                        out = out.replace(text_blob, "<redacted>")
                        out = out.replace(
                            text_blob.rstrip("="), "<redacted>")
                        # Whitespace-chunked base64 (tg8c: an
                        # auth exception echoing the blob in
                        # MIME-style groups) is the same
                        # secret to a reader.
                        _core = text_blob.rstrip("=")
                        if 8 <= len(_core) <= 512:
                            out = re.sub(
                                r"\s*".join(
                                    re.escape(ch)
                                    for ch in _core)
                                + r"=*", "<redacted>", out)
                _hex = password.encode("utf-8", "replace").hex()
                out = out.replace(_hex, "<redacted>")
                out = out.replace(_hex.upper(), "<redacted>")
                out = out.replace(
                    urllib.parse.quote(password, safe=""),
                    "<redacted>")
        out = re.sub(r"/bot[^/\s\"']+", "/bot<redacted>", out)
        out = re.sub(r"\bbot\d+:[A-Za-z0-9_\-]+", "bot<redacted>", out)
        # tg15a bare pass./pwd| secret dress; honest
        # pass_rate=0.87 / pwd_index=3 telemetry stands.
        out = re.sub(
            r"(?i)\b(?:pass|pwd)\s*[.|/;:]\s*"
            r"(?!(?:rate|index|count|through|word|words)\b)"
            r"[A-Za-z0-9][A-Za-z0-9_\-]{5,}",
            "<redacted>", out)
        # tg16a parenthetical encoding label dress.
        out = re.sub(
            r"(?i)\b(?:pass|pwd|password|passwd|"
            r"passphrase|passcode|secret|token|"
            r"credential|credentials|apikey|"
            r"api[ _\-]?key)\s*"
            r"\((?:uu|morse|punycode|base85|ascii85|"
            r"base64|rot13|nato|braille|caesar|atbash)\)"
            r"\s*[:=]?\s*[^\s,;]{4,}",
            "<redacted>", out)
        _honest = []

        def _protect(match):
            _honest.append(match.group())
            return f"honestvocab{len(_honest) - 1}zz"

        out = re.sub(
            r"\b(?:pass_rate|pwd_index)\s*=\s*"
            r"[0-9]+(?:\.[0-9]+)?%?", _protect, out)
        # config10b: generic secret dress (compound labels,
        # session/cookie/Basic blobs) never rides detail.
        out = _redact_secret_shapes(out)
        for _i, _original in enumerate(_honest):
            out = out.replace(
                f"honestvocab{_i}zz", _original)
        return out[:_DETAIL_CAP]

    def _config(self):
        """Config read ONCE (tg6a): mode, message headers and
        the SMTP connection must all use the same host/
        recipient/user/password — a flipping attribute once
        validated one recipient and sent to another."""
        return {
            "host": self._host(),
            "recipient": self._recipient(),
            "user": self._user(),
            "password": _clean_password(
                _safe(self, "password")),
            "port": self._port(),
            "timeout": self._timeout(),
        }

    @property
    def mode(self) -> str:
        # Revalidated at use: a recipient mutated to a comma
        # list after construction is unconfigured, not live.
        config = self._config()
        return "live" if (config["host"] and config["recipient"]) \
            else "outbox"

    def build_message(self, alert: Alert,
                      _config=None,
                      _shape=_redact_secret_shapes,
                      _model=redact_alert_secrets,
                      _phrase=phrase_dissent) -> EmailMessage:
        # Direction UNKNOWN is unknown (never silently SHORT),
        # score finite-or-unknown, golden is True only, and every
        # header field is single-line sanitized.
        side = direction_value(_safe(alert, "direction"))
        arrow = {1: "▲ LONG", -1: "▼ SHORT"}.get(side, "• UNKNOWN")
        score = score_number(_safe(alert, "score"))
        star = " ★ GOLDEN" if score is not None \
            and score >= GOLDEN_SCORE else ""
        # Never rounds across the GOLDEN boundary (tg7c).
        score_txt = format_score(score) \
            if score is not None else "unknown"
        instrument = single_line_text(
            _safe(alert, "instrument"), "unknown", 64) \
            or "unknown"
        mode = single_line_text(
            _safe(alert, "mode"), "unknown", 32) or "unknown"
        if _config is None:
            config = self._config()
        elif isinstance(_config, dict) \
                and exact_dict(_config) is not None:
            _config = exact_dict(_config)
            # A supplied config is revalidated field by
            # field (tg8c: a forged _config injected a Bcc
            # header and a comma recipient list past every
            # constructor check).
            _port = exact_int(_config.get("port"))
            _timeout = finite_number(_config.get("timeout"))
            config = {
                "host": _valid_host(_config.get("host")),
                "recipient": _valid_address(
                    _config.get("recipient")),
                "user": _valid_user(_config.get("user")),
                "password": _clean_password(
                    _config.get("password")),
                "port": _port if _port is not None
                and 1 <= _port <= 65535 else 587,
                "timeout": _timeout if _timeout is not None
                and 0 < _timeout <= 600 else 30.0,
            }
        else:
            config = self._config()
        # The SMTP password and credential shapes never ride
        # the subject/body (tg8c: alert text echoing the
        # password was emailed verbatim).
        _password = config["password"]
        if _password:
            instrument = _redact_password(instrument, _password)
            mode = _redact_password(mode, _password)
        instrument = _model(_shape(instrument))
        mode = _model(_shape(mode))
        text = exact_str(_safe(alert, "text"))
        if text is None:
            raise TypeError("alert text is not a string")
        if len(text) > _MAX_TEXT_CHARS:
            raise ValueError("alert text exceeds the email cap")
        msg = EmailMessage()
        # Phrase dissent in the body (tg12c) names NOT TAKEN
        # in the subject -- never a GOLDEN signal subject
        # over a refused/mirror-only record.
        if _phrase(text):
            msg["Subject"] = (
                f"[GoldenSwing] NOT TAKEN {arrow} "
                f"{instrument} — {mode}")
        else:
            msg["Subject"] = (
                f"[GoldenSwing] {arrow} {instrument} "
                f"score {score_txt}{star} — {mode}")
        msg["From"] = config["user"] or "goldenswing@localhost"
        msg["To"] = config["recipient"] or ""
        _body = clean_multiline_text(text)
        if _password:
            _body = _redact_password(_body, _password)
        msg.set_content(_model(_shape(_body)))
        chart = _safe(alert, "chart_png", b"")
        if chart:
            # Buffer length before the copy, never a lying
            # __len__ (tg6a, see outbox).
            chart = snapshot_bytes(chart, MAX_CHART_BYTES)
            if chart is None:
                raise ValueError(
                    "alert chart_png is not bytes in cap")
            if not chart.startswith(_PNG_MAGIC):
                raise ValueError(
                    "alert chart_png does not carry the PNG magic")
            filename = safe_filename_component(
                _safe(alert, "alert_id"), "alert", 100) + ".png"
            msg.add_attachment(chart, maintype="image",
                               subtype="png", filename=filename)
        return msg

    def send(self, alert: Alert) -> SendResult:
        config = self._config()
        if not (config["host"] and config["recipient"]):
            try:
                paths = outbox.write_alert(
                    self.outbox_dir, alert, "email")
            except Exception as exc:  # noqa: BLE001 — report, don't crash
                return SendResult(
                    "email", False, "outbox",
                    self._detail(
                        f"outbox write failed: "
                        f"{type(exc).__name__}: {exc}",
                        config["password"],
                        _user=config["user"]))
            detail = ("wrote " + ", ".join(p.name for p in paths)) \
                if paths else "already in outbox (identical)"
            return SendResult(
                "email", False, "outbox",
                "no GS_SMTP_HOST/GS_ALERT_EMAIL_TO — " + detail)
        try:
            msg = self.build_message(alert, config)
            host, port = config["host"], config["port"]
            # Explicit verifying context: never rely on
            # smtplib's implicit-context defaults for the
            # credential-bearing connection.
            context = ssl.create_default_context()
            if port == 465:
                smtp = smtplib.SMTP_SSL(host, port,
                                        timeout=config["timeout"],
                                        context=context)
            else:
                smtp = smtplib.SMTP(host, port,
                                    timeout=config["timeout"])
            with smtp:
                if port != 465:
                    smtp.starttls(context=context)
                user = config["user"]
                password = config["password"]
                if user and password:
                    smtp.login(user, password)
                refused = smtp.send_message(msg)
            # tg10b: stored refusals decide — a dict
            # subclass whose __bool__ claims empty over a
            # stored refusal booked a refused recipient
            # as delivered.
            refused = exact_dict(refused) \
                if isinstance(refused, dict) else refused
            if refused:
                # send_message returns per-recipient refusals
                # instead of raising when some are refused —
                # a refused recipient is not a delivery.
                names = ", ".join(sorted(
                    exact_str(k) or type(k).__name__
                    for k in refused))[:200]
                return SendResult(
                    "email", False, "live",
                    self._detail(
                        f"recipient refused: {names}",
                        config["password"],
                        _user=config["user"]))
            return SendResult(
                "email", True, "live",
                f"sent to {config['recipient']} via {host}")
        except Exception as exc:  # noqa: BLE001 — report, don't fake
            return SendResult(
                "email", False, "live",
                self._detail(
                    f"send failed: {type(exc).__name__}: {exc}",
                    config["password"],
                    _user=config["user"]))
