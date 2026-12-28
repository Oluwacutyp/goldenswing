"""AlertService — signal -> chart -> alert -> senders, with dedup.

Dedup rule: the same (instrument, direction) does not re-alert within
``cooldown_bars`` bars of the last alert, and the same alert identity
(full instrument + bar + direction — never the 3-char alert_id
prefix, which collides across instruments) never alerts twice.  This
is the spam guard that stands between a detector that can fire on
consecutive bars and a phone that would buzz all day.

Dispatch contract: the identity is CLAIMED under a lock before
rendering (concurrent identical signals cannot both send), rolled
back if rendering/building fails so a retry can still alert, and
kept once dispatch begins — a retry never duplicates a sender that
delivered.  Each sender is isolated: one sender raising (including
raising ``channel``/``mode``/``send`` properties) never blocks the
others and never propagates.
"""
from __future__ import annotations

import hashlib
import itertools
import re
import threading
import weakref
from collections import ChainMap, deque
from types import MappingProxyType, SimpleNamespace

from .. import charts
from ..live.preflight import _canon
from .model import (
    MAX_CHART_BYTES,
    Alert,
    SendResult,
    build_alert,
    direction_value,
    exact_dict,
    exact_int,
    exact_sequence,
    exact_str,
    make_alert_id,
    phrase_dissent,
    redact_alert_secrets,
    single_line_text,
    snapshot_bytes,
)
from .outbox import _redact_secret_shapes
from .telegram import (
    _seam_variants,
    _tg16_text_dissent,
    _tg16_twin_name,
)


def _safe_attr(obj, name, default=None):
    """getattr that survives a raising property on a duck-typed
    sender/result/signal — junk attrs read as missing, never crash
    the dispatch (which once left dedupe recorded with no send)."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


def _sender_channel(sender) -> str:
    channel = single_line_text(_safe_attr(sender, "channel"),
                               "", 64)
    if channel:
        return channel
    name = type(sender).__name__
    lowered = name.lower()
    for known in ("telegram", "email"):
        if known in lowered:
            return known
    return single_line_text(name, "sender", 64) or "sender"


_DETAIL_CAP = 1000
_MAX_SENDERS = 16


def _clean_detail(detail, _redact=redact_alert_secrets,
                  _shape_fn=_redact_secret_shapes) -> str:
    """Sender detail as journal-safe text: bot-token segments
    redacted (a junk sender's exception once carried the full
    ``/bot<token>/`` URL into the result), controls dropped,
    length capped (a 5MB detail once rode the alert forever)."""
    detail = exact_str(detail)
    if detail is None:
        return ""
    if (_tel17_bad(detail, secret_only=True) or _tel18_bad(detail, secret_only=True)):
        return "[redacted]"
    out = re.sub(r"/bot[^/\s\"']+", "/bot<redacted>",
                 detail[:4000])
    out = re.sub(r"\bbot\d+:[A-Za-z0-9_\-]+", "bot<redacted>", out)
    # tg8b: punctuation/whitespace-threaded token shape.
    out = re.sub(
        r"\b\d(?:[.\-_\s]\d){4,}[.\-_\s]*:[.\-_\s]*"
        r"(?:[A-Za-z0-9][.\-_\s]*){16,}", "<redacted>", out)
    # tg9b: an encoded blob that DECODES to a token shape
    # (base64/hex, twice over) is the token in the journal.
    import base64 as _b64

    def _blob_redact(match):
        blob = match.group()
        layer = blob
        for _ in range(3):
            decoded = None
            if len(layer) % 2 == 0 and re.fullmatch(
                    r"[0-9a-fA-F]+", layer):
                try:
                    decoded = bytes.fromhex(layer).decode(
                        "utf-8", "replace")
                except ValueError:
                    decoded = None
            if decoded is None:
                # tg10b: base32/base85/ascii85 blobs decode
                # to the token the same way base64 does.
                import binascii as _bin16
                for _decoder in (
                        lambda v: _b64.b64decode(
                            v + "=" * (-len(v) % 4),
                            validate=False),
                        lambda v: _b64.b32decode(
                            v.upper()
                            + "=" * (-len(v) % 8)),
                        _b64.b85decode, _b64.a85decode,
                        # tg16a uu birth decodes the same.
                        lambda v: _bin16.a2b_uu(
                            v.encode("ascii"))):
                    try:
                        _raw = _decoder(layer)
                    except Exception:  # noqa: BLE001,S112 — junk blob
                        continue
                    _text = _raw.decode("utf-8", "replace")
                    if re.search(
                            r"\d{5,}:[A-Za-z0-9_\-]{8,}",
                            _text):
                        return "<redacted>"
                    if decoded is None:
                        decoded = _text
                if decoded is None:
                    return blob
            if re.search(r"\d{5,}:[A-Za-z0-9_\-]{8,}", decoded):
                return "<redacted>"
            if decoded == layer or not re.fullmatch(
                    r"[\x21-\x7e]+", decoded.strip()):
                return blob
            layer = decoded.strip()
        return blob

    out = re.sub(r"\S{20,}", _blob_redact, out)
    # tg15a chunked encoded token (b64/hex/b32/b32hex
    # with _ . / : ; | separators, plain b32hex too):
    # stripping the separators restores the blob a
    # journal reader decodes.
    def _chunked_token(match):
        # tg16a seam-chunked base85/ascii85/uu and double
        # dress: stripping the separators restores the
        # blob, and a second layer decodes the same way.
        import binascii as _bin16
        token = match.group().strip("\"'()[]{}<>,")
        if len(token) < 16:
            return match.group()
        layers = [v.rstrip("=")
                  for v in _seam_variants(token)]
        for _depth in range(2):
            nxt = []
            for core in layers:
                for _decoder in (
                        lambda v: _b64.b64decode(
                            v + "=" * (-len(v) % 4),
                            validate=False),
                        lambda v: _b64.b32decode(
                            v.upper()
                            + "=" * (-len(v) % 8)),
                        lambda v: _b64.b32hexdecode(
                            v.upper()
                            + "=" * (-len(v) % 8)),
                        _b64.b85decode, _b64.a85decode,
                        lambda v: _bin16.a2b_uu(
                            v.encode("ascii"))):
                    try:
                        _text = _decoder(core).decode(
                            "utf-8", "replace")
                    except Exception:  # noqa: BLE001,S112
                        continue
                    if re.search(
                            r"\d{5,}:[A-Za-z0-9_\-]{8,}",
                            _text):
                        return "<redacted>"
                    if _text.strip() and all(
                            " " <= c <= "~" for c in _text):
                        nxt.append(_text.strip())
                if len(core) % 2 == 0 and re.fullmatch(
                        r"[0-9a-fA-F]+", core):
                    try:
                        _text = bytes.fromhex(core).decode(
                            "utf-8", "replace")
                    except ValueError:
                        _text = ""
                    if re.search(
                            r"\d{5,}:[A-Za-z0-9_\-]{8,}",
                            _text):
                        return "<redacted>"
            layers = list(dict.fromkeys(nxt))[:16]
            if not layers:
                break
        return match.group()

    # Whole-token candidates: seam punctuation rides
    # inside ascii85/uu chunks themselves (tg16a).
    out = re.sub(r"\S+", _chunked_token, out)
    # tg16a parenthetical encoding label dress.
    out = re.sub(
        r"(?i)\b(?:pass|pwd|password|passwd|passphrase|"
        r"passcode|secret|token|credential|credentials|"
        r"apikey|api[ _\-]?key)\s*"
        r"\((?:uu|morse|punycode|base85|ascii85|base64|"
        r"rot13|nato|braille|caesar|atbash)\)\s*[:=]?\s*"
        r"[^\s,;]{4,}",
        "<redacted>", out)
    # tg10b: reversed / rot13 / percent / entity /
    # separator-threaded token shapes are the token to a
    # journal reader; redact the chunk carrying one (and
    # a run of single-char chunks spelling one spaced).
    import html as _html
    import urllib.parse as _urlparse
    _rot13 = str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "abcdefghijklmnopqrstuvwxyz",
        "NOPQRSTUVWXYZABCDEFGHIJKLM"
        "nopqrstuvwxyzabcdefghijklm")
    _shape = re.compile(r"\d{5,}:[A-Za-z0-9_\-]{8,}")

    def _chunk_is_token(chunk):
        forms = (
            chunk, chunk[::-1], chunk.translate(_rot13),
            _urlparse.unquote(chunk), _html.unescape(chunk),
            re.sub(r"[^A-Za-z0-9:_\-]", "", chunk))
        return any(_shape.search(form) for form in forms)

    _chunks = out.split(" ")
    _spaced = "".join(
        chunk for chunk in _chunks if len(chunk) == 1)
    if _shape.search(_spaced):
        _chunks = [
            "<redacted>" if len(chunk) == 1 else chunk
            for chunk in _chunks]
    out = " ".join(
        "<redacted>" if _chunk_is_token(chunk) else chunk
        for chunk in _chunks)
    # config13b invisible dress joins, never splits, a
    # secret label (ph<ZWSP>one= rode out as "ph one=").
    import unicodedata as _ud
    out = "".join(
        "" if _ud.category(ch) == "Cf" or ch == "\ufe0f"
        else ch if ch.isprintable() or ch in "\n\t" else " "
        for ch in out)
    # Plain-phrase/affix secrets (tg12c: passcode/iban/cvv/
    # seed phrase in a sender detail rode the journal
    # verbatim) and a partial bot-token half (split-secret:
    # the labelled/first half never rides out to be
    # completed by a later detail).
    out = re.sub(r"\b\d{5,}:[A-Za-z0-9_\-]{4,}",
                 "<redacted>", out)
    # tg15a honest telemetry stands: pass_rate=0.87 /
    # pwd_index=3 are numbers, not credentials; a
    # secret-shaped value under the same label redacts.
    _honest = []

    def _protect(match):
        _honest.append(match.group())
        return f"honestvocab{len(_honest) - 1}zz"

    out = re.sub(
        r"\b(?:pass_rate|pwd_index)\s*=\s*"
        r"[0-9]+(?:\.[0-9]+)?%?", _protect, out)
    out = _redact(_shape_fn(out))
    for _i, _original in enumerate(_honest):
        out = out.replace(f"honestvocab{_i}zz", _original)
    return out[:_DETAIL_CAP]


def _normalize_result(sender, result, channel=None) -> SendResult:
    """A sender's answer as a strict SendResult: only
    ``delivered is True`` delivered; junk answers are failures."""
    if channel is None:
        channel = _sender_channel(sender)
    if result is None:
        return SendResult(channel, False, "error",
                          "sender returned no result")
    if isinstance(result, SendResult):
        # Stored fields win (tg9b): a SendResult subclass
        # whose delivered property claims True over a stored
        # False once booked a refused send as delivered.
        try:
            stored = exact_dict(vars(result)) or {}
        except TypeError:
            stored = {}
        delivered = stored.get("delivered", False)
        detail = stored.get("detail", "")
        mode = stored.get("mode", "")
    else:
        delivered = _safe_attr(result, "delivered", False)
        detail = _safe_attr(result, "detail", "")
        mode = _safe_attr(result, "mode", "")
    # A raising delivered/detail/mode property reads as
    # missing above; delivered missing is not True, so the
    # result is an honest failure, never a crash.  The
    # channel is the SENDER's (tg9b): a result claiming a
    # different channel relabelled which leg delivered.
    return SendResult(
        channel,
        delivered is True,
        single_line_text(mode, "", 32) or "error",
        _clean_detail(detail))


def _exc_detail(exc) -> str:
    try:
        text = str(exc)
    except Exception:  # noqa: BLE001 — junk __str__ must not crash
        text = ""
    return _clean_detail(
        f"send failed: {type(exc).__name__}: {text}")


#: Signal fields identity/render/build all read.  Read ONCE into
#: a snapshot (tg6a): a flipping direction property once made
#: the dedup identity LONG while the built/mirrored alert was
#: SHORT, and the chart a third read again.
_SIGNAL_FIELDS = ("index", "kind", "entry_zone", "targets",
                  "factors", "direction", "entry_ref",
                  "invalidation", "score", "atr", "timestamp",
                  "is_golden")


def _snapshot_signal(signal):
    snap = SimpleNamespace()
    try:
        stored = exact_dict(vars(signal))
    except TypeError:
        stored = None
    if stored:
        for key, value in stored.items():
            if isinstance(key, str) and key.isidentifier():
                setattr(snap, key, value)
    missing = object()
    for name in _SIGNAL_FIELDS:
        value = _safe_attr(signal, name, missing)
        if value is not missing:
            setattr(snap, name, value)
    # tg8b: nested lists are copied (bounded) — the renderer
    # receives the snapshot, and mutating its targets/zone/
    # factors in place once forged the built alert's geometry
    # and thesis after the identity claim, or broke geometry
    # so every retry of the same signal failed with it.
    for name in ("entry_zone", "targets", "factors"):
        value = getattr(snap, name, None)
        if isinstance(value, list):
            setattr(snap, name,
                    list.__getitem__(value, slice(None, 1024)))
        elif isinstance(value, tuple):
            setattr(snap, name, list(
                tuple.__getitem__(value, slice(None, 1024))))
    return snap


_TWIN_FALSE_STEMS = frozenset({
    "filled", "taken", "placed", "executed", "valid",
    "alive", "active", "connected", "healthy", "ok",
    "confirmed", "demo", "send", "mirror", "shouldsend",
    "shouldmirror", "isfilled", "isconnected",
    "ishealthy", "isok", "isconfirmed", "isdemo"})
_TWIN_FALSE_VALUES = frozenset({
    "false", "no", "0", "off", "disabled", "none",
    "offline", "disconnected", "down", "unhealthy"})
_TWIN_AUTHORITY = (
    "official", "verified", "genuine", "actual",
    "authoritative", "certified", "canonical",
    "trusted", "definitive", "authentic",
    # tg16a authority synonyms beside the exact fields.
    "authenticated", "real", "true", "valid",
    "recognized", "recognised", "accredited",
    "vetted", "proven", "approved", "validated",
    "attested", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "authorised", "authorized")


def _twin_stem(name):
    squashed = re.sub(r"[^a-z0-9]", "", name.casefold())
    changed = True
    while changed:
        changed = False
        for auth in _TWIN_AUTHORITY:
            if squashed.startswith(auth) \
                    and len(squashed) > len(auth):
                squashed = squashed[len(auth):]
                changed = True
    return squashed


def _twin_dissent(name, value) -> bool:
    """Forged-authority twin denying the claim (tg15a):
    official_filled=False / verified_connected=False /
    genuine_demo='live' beside exact signal fields.
    tg16a: authority synonyms and transformed authority
    beside a stem are a second voice agreeing or denying;
    real_volume/true_range telemetry names no stem."""
    if not isinstance(name, str):
        return False
    if value is not None and _tg16_twin_name(name):
        return True
    stem = _twin_stem(name)
    if stem not in _TWIN_FALSE_STEMS:
        return False
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0
    word = exact_str(value)
    if word is None:
        return False
    word = word.strip().casefold()
    if word in _TWIN_FALSE_VALUES:
        return True
    return stem in ("demo", "isdemo") and word in (
        "live", "real", "production", "prod", "funded")


_BRAILLE15_SVC = {
    chr(0x2800 + _o): _c for _c, _o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}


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


def _round15_text_dissent(text, _phrase) -> bool:
    """Chunked-encoded / separated-braille / twin-field
    dissent in one signal string (tg15a); tg16a round16
    births and authority synonyms judge the same way."""
    if type(text) is str and (_tel17_bad(text) or _tel18_bad(text)):
        return True
    if _tg16_text_dissent(text):
        return True
    for match in re.finditer(
            r"(?i)\b(official|verified|genuine|actual|"
            r"authoritative|certified|canonical|trusted|"
            r"definitive|authentic|authenticated|real|"
            r"true|valid|recognized|recognised|"
            r"accredited|vetted|proven)?[._/|:;\- ]?"
            r"(filled|connected|healthy|ok|confirmed|"
            r"demo)\s*[:=]\s*([a-z0-9]+)", text[:8192]):
        _name = (match.group(1) or "") + match.group(2)
        if _twin_dissent(_name, match.group(3)):
            return True
    if any("\u2800" <= ch <= "\u28ff"
           for ch in text[:8192]):
        for match in re.finditer(
                r"(?:[\u2800-\u28ff][ ._/|:;\-]?){4,}",
                text[:8192]):
            reading = "".join(
                _BRAILLE15_SVC.get(ch, "")
                for ch in match.group())
            if len(reading) >= 4 and _phrase(reading):
                return True
    import base64 as _b64
    candidates = []
    for match in itertools.islice(re.finditer(
            r"[A-Za-z0-9+/=]{4,}(?:[_./:;|]"
            r"[A-Za-z0-9+/=]{2,})+", text[:65536]), 64):
        stripped = re.sub(r"[_./:;|]", "", match.group())
        if len(stripped) >= 16:
            candidates.append(stripped)
    for match in itertools.islice(re.finditer(
            r"[A-Za-z0-9+/=]{16,}", text[:65536]), 64):
        candidates.append(match.group())
    for blob in dict.fromkeys(candidates):
        if len(blob) > 4096:
            continue
        core = blob.rstrip("=")
        raws = []
        if len(core) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", core):
            try:
                raws.append(bytes.fromhex(core))
            except ValueError:
                pass
        for decoder in (
                lambda v: _b64.b64decode(
                    v + "=" * (-len(v) % 4), validate=False),
                lambda v: _b64.b32decode(
                    v.upper() + "=" * (-len(v) % 8)),
                lambda v: _b64.b32hexdecode(
                    v.upper() + "=" * (-len(v) % 8))):
            try:
                raws.append(decoder(core))
            except Exception:  # noqa: BLE001,S110 -- junk blob
                pass
        for raw in raws:
            if not raw or len(raw) > 4096:
                continue
            reading = raw.decode("utf-8", "ignore")
            if len(reading) >= 4 and all(
                    ch in "\t\n\r" or " " <= ch <= "~"
                    for ch in reading) \
                    and _phrase(reading):
                return True
    return False


def _signal_dissent(signal, forecast_line,
                    _phrase=phrase_dissent) -> str | None:
    """Phrase/authority dissent beside the exact signal
    fields (tg12c): an outcome/verdict/authority/note field
    -- or any extra stored field, a factor, or the forecast
    line -- saying "order was not filled" / "broker
    rejected it" / "mirror only" / "do not send", or a
    do_not_send/mirror_only/not_filled flag, is a second
    truth about this signal.  Dispatching it as a LONG/
    SHORT signal mints mirror delivery over a refusal.
    Returns the dissent text, named, or None.

    Container dress (tg14c): dissent in a dict KEY, a
    deque, a __slots__ field, a class attribute, a
    memoryview, or an object that is both attributed and
    iterable (flipping between reads) dispatched as a
    clean signal -- every readable container shape is
    judged, bounded, and an unreadable shape withholds."""
    try:
        stored = exact_dict(vars(signal)) or {}
    except TypeError:
        stored = {}
    stack = [forecast_line]
    for key, value in stored.items():
        key_text = exact_str(key) if isinstance(key, str) \
            else None
        if key_text is not None:
            squashed = re.sub(r"[^a-z0-9]", "",
                              key_text.casefold())
            if squashed in ("donotsend", "mirroronly",
                            "owneronly", "notfilled",
                            "unfilled", "rejected",
                            "refused") and value not in (
                    None, False, 0, ""):
                return key_text.replace("_", " ")
            if _twin_dissent(key_text, value):
                return key_text.replace("_", " ")
            stack.append(key_text)
        stack.append(value)
    # tg15a descriptor/property second read on the
    # signal itself (extra fields only; exact signal
    # fields were snapshotted by the caller).
    for _klass in type(signal).__mro__:
        for _name, _value in list(
                vars(_klass).items())[:256]:
            if not isinstance(_name, str) \
                    or _name.startswith("_") \
                    or _name in _SIGNAL_FIELDS:
                continue
            if isinstance(_value, property) or (
                    hasattr(_value, "__get__")
                    and not callable(_value)
                    and type(_value).__module__ != "builtins"
                    and not isinstance(
                        _value, (classmethod,
                                 staticmethod, type))):
                _read = _safe_attr(signal, _name)
                if _twin_dissent(_name, _read):
                    return _name.replace("_", " ")
                if isinstance(_read, (
                        str, bytes, bytearray, bool, int,
                        float, dict, list, tuple, set,
                        frozenset, deque, MappingProxyType,
                        ChainMap)) or _read is None:
                    stack.append(_read)
    seen = 0
    while stack:
        seen += 1
        if seen > 10000 or len(stack) > 20000:
            return "unreadable dissent shape"
        current = stack.pop()
        if isinstance(current, str):
            text = exact_str(current) or ""
            if _phrase(text) \
                    or _round15_text_dissent(text, _phrase):
                return text
        elif isinstance(current, (bytes, bytearray,
                                  memoryview)):
            # tg13c: bytes dress dissent named nobody.
            try:
                raw = bytes(current[:65536])
            except BaseException:  # noqa: BLE001
                return "unreadable dissent shape"
            text = raw.decode("utf-8", "ignore")
            if _phrase(text):
                return text
        elif isinstance(current, (dict, MappingProxyType,
                                  ChainMap)):
            # tg14c: a dissent dict KEY is the claim,
            # exactly like a dissent value.  tg15a:
            # mappingproxy/ChainMap stored items decide --
            # iterating them yields keys only, so the
            # dissent value never reached the judge.
            try:
                if isinstance(current, ChainMap):
                    items = []
                    for _map in list(current.maps)[:64]:
                        if isinstance(_map, dict):
                            items.extend(dict.items(_map))
                        elif isinstance(_map,
                                        MappingProxyType):
                            items.extend(_map.items())
                        else:
                            return "unreadable dissent shape"
                    items = items[:1025]
                elif isinstance(current, MappingProxyType):
                    items = list(current.items())[:1025]
                else:
                    items = list(dict.items(current))[:1025]
            except BaseException:  # noqa: BLE001
                return "unreadable dissent shape"
            if len(items) > 1024:
                return "unreadable dissent shape"
            for key, value in items:
                if isinstance(key, str) \
                        and _twin_dissent(key, value):
                    return key.replace("_", " ")
                stack.append(key)
                stack.append(value)
        elif isinstance(current, deque):
            # tg15a stored deque items, not a lying
            # subclass __iter__.
            try:
                items = list(itertools.islice(
                    deque.__iter__(current), 1025))
            except BaseException:  # noqa: BLE001
                return "unreadable dissent shape"
            if len(items) > 1024:
                return "unreadable dissent shape"
            stack.extend(items)
        elif isinstance(current, (list, tuple, set,
                                  frozenset)):
            if isinstance(current, list):
                stack.extend(
                    list.__getitem__(current, slice(None, 1024)))
            elif isinstance(current, tuple):
                stack.extend(list(tuple.__getitem__(
                    current, slice(None, 1024))))
            else:
                stack.extend(list(current)[:1024])
        elif current is None or isinstance(
                current, (bool, int, float)):
            continue
        else:
            # tg13c nested-object / generator dress, tg14c
            # slots / class-attribute / property / deque /
            # vars-plus-iterable dress: judge every
            # readable shape, not only the first found.
            try:
                nested = exact_dict(vars(current))
            except TypeError:
                nested = None
            if nested:
                stack.extend(nested.keys())
                stack.extend(nested.values())
            for klass in type(current).__mro__:
                class_vars = vars(klass)
                slots = class_vars.get("__slots__") or ()
                if isinstance(slots, str):
                    slots = (slots,)
                for name in slots:
                    if isinstance(name, str):
                        stack.append(
                            _safe_attr(current, name))
                for name, value in class_vars.items():
                    if isinstance(value, property) or (
                            hasattr(value, "__get__")
                            and not callable(value)
                            and type(value).__module__ != "builtins"
                            and not isinstance(
                                value, (classmethod,
                                        staticmethod, type))):
                        # tg15a descriptor second read,
                        # judged with its field name.
                        _read = _safe_attr(current, name)
                        if isinstance(name, str) \
                                and _twin_dissent(name, _read):
                            return name.replace("_", " ")
                        if isinstance(_read, (
                                str, bytes, bytearray, bool,
                                int, float, dict, list,
                                tuple, set, frozenset, deque,
                                MappingProxyType, ChainMap)) \
                                or _read is None:
                            stack.append(_read)
                    elif isinstance(value, (
                            str, bytes, bytearray, dict,
                            list, tuple, set, frozenset)):
                        stack.append(value)
            try:
                iterator = iter(current)
            except BaseException:  # noqa: BLE001,S112
                continue
            # Two bounded reads: a flipping iterable whose
            # first read is honest and second dissents is
            # two truths; a generator's second read is
            # empty and costs nothing.
            for _read in range(2):
                try:
                    items = list(itertools.islice(
                        iterator, 65))
                except BaseException:  # noqa: BLE001
                    return "unreadable dissent shape"
                if len(items) > 64:
                    return "unreadable dissent shape"
                stack.extend(items)
                if _read == 0:
                    try:
                        iterator = iter(current)
                    except BaseException:  # noqa: BLE001
                        break
    return None


#: Shadow claims (tg13c): a sender/renderer clearing or
#: rebinding the service's own claim stores mid-dispatch
#: and re-entering process() duplicated the mirror send --
#: the visible stores were the only authority.  The shadow
#: lives outside the service object, keyed weakly by it;
#: a claim consults and restores from both.
_CLAIM_SHADOW: weakref.WeakKeyDictionary = \
    weakref.WeakKeyDictionary()
_CLAIM_SHADOW_LOCK = threading.RLock()
#: config13b claim ledger behind the shadow: clearing
#: visible stores AND the shadow mid-dispatch re-sent.
_CLAIM_LEDGER: weakref.WeakKeyDictionary = \
    weakref.WeakKeyDictionary()
#: tg14c in-flight claims: clearing visible stores, the
#: shadow AND the ledger mid-dispatch and re-entering
#: process() for the same identity duplicated the send.
#: The in-flight set lives in thread-local storage for
#: the duration of one process() call -- a re-entrant
#: same-identity call is a duplicate whatever stores a
#: sender/renderer cleared on the way in.
_INFLIGHT = threading.local()


def _shadow_for(service):
    try:
        with _CLAIM_SHADOW_LOCK:
            shadow = _CLAIM_SHADOW.get(service)
            if shadow is None:
                shadow = {"seen": {}, "last": {}, "owner": {}}
                _CLAIM_SHADOW[service] = shadow
            return shadow
    except BaseException:  # noqa: BLE001 -- unhashable service
        try:
            shadow = service.__dict__.get("_claim_shadow")
            if type(shadow) is not dict:
                shadow = {"seen": {}, "last": {}, "owner": {}}
                object.__setattr__(
                    service, "_claim_shadow", shadow)
            return shadow
        except BaseException:  # noqa: BLE001
            return None


class AlertService:
    #: Hard bound on remembered identities (oldest evicted first;
    #: the cooldown clock in _last_alert_bar still suppresses a
    #: repeat inside the cooldown after eviction).
    _MAX_SEEN = 4096

    def __init__(self, senders: list, cooldown_bars: int = 24,
                 chart_style: str = "signal",
                 chart_renderer=None):
        # Canonical style member (tg6a): a str subclass whose
        # __eq__/__hash__ claim "signal" over a stored junk style
        # once passed validation and reached the renderer stored.
        chart_style = next(
            (style for style in charts.STYLES
             if style == exact_str(chart_style)), None)
        if chart_style is None:
            raise ValueError("unknown chart style")
        if isinstance(senders, (str, bytes, dict)) or senders is None:
            raise TypeError("senders is not a list of senders")
        sender_list = exact_sequence(senders)
        if sender_list is None:
            try:
                sender_list = []
                for sender in senders:
                    sender_list.append(sender)
                    if len(sender_list) > _MAX_SENDERS:
                        break
            except TypeError:
                raise TypeError(
                    "senders is not a list of senders") from None
        if len(sender_list) > _MAX_SENDERS:
            # A runaway sender list is a flood, not a config:
            # every sender gets every alert.
            raise TypeError(
                f"too many senders ({len(sender_list)} > "
                f"{_MAX_SENDERS})")
        # The same sender OBJECT listed twice sends once — dedupe
        # by identity, order preserved.
        deduped: list = []
        seen_obj_ids: set[int] = set()
        for sender in sender_list:
            if id(sender) in seen_obj_ids:
                continue
            seen_obj_ids.add(id(sender))
            if not callable(_safe_attr(sender, "send")):
                raise TypeError(
                    f"sender {type(sender).__name__} has no callable "
                    "send(alert)")
            deduped.append(sender)
        cooldown = exact_int(cooldown_bars)
        if cooldown is None or cooldown <= 0:
            raise ValueError(
                "cooldown_bars is not a strict positive integer")
        if chart_renderer is not None and not callable(chart_renderer):
            raise TypeError("chart_renderer is not callable")
        self.senders = deduped
        self.cooldown_bars = cooldown
        self.chart_style = chart_style
        # Private snapshots: a mutated public cooldown_bars
        # ("junk") once crashed the duplicate check, and a
        # mutated chart_style broke rendering mid-claim.
        self._cooldown_bars = cooldown
        self._chart_style = chart_style
        # injectable for tests; default is the real chart engine
        self._render = chart_renderer or charts.render
        self._lock = threading.Lock()
        self._last_alert_bar: dict[tuple[str, int], int] = {}
        # identity -> claimed alert_id, insertion-ordered for
        # bounded eviction.  ``in``/``len`` keep the old set shape.
        self._seen: dict[tuple[str, int, int], str] = {}
        # Back-compat alias: ids seen (identity is _seen above).
        self._seen_ids: set[str] = set()
        self._id_owner: dict[str, tuple[str, int, int]] = {}

    @staticmethod
    def _identity(instrument, direction, bar_index):
        raw = single_line_text(instrument, "")
        # Canonical identity (tg7c): separators/punctuation,
        # fullwidth and homoglyph respellings are spelling, not
        # a new instrument — "XAUUSD." / "XAU USD" / fullwidth /
        # Cyrillic-ХAUUSD each re-alerted inside the cooldown.
        name = re.sub(r"[^a-z0-9]", "", _canon(raw)).upper()
        side = direction_value(direction)
        index = exact_int(bar_index)
        # Negative (or absurd) bars are not real bars — refuse,
        # never mint an alert identity for them.  An over-long
        # instrument name is junk config, not an identity key.
        if not name or len(raw) > 256 or side is None \
                or index is None or index < 0 or index > 2 ** 63 - 1:
            return None
        return (name, index, side)

    def _sync_shadow_locked(self):
        """Merge visible stores into the shadow and rebuild
        the visible stores from it (tg13c): cleared/rebound/
        junk visible state never re-arms a claimed identity.
        Caller holds _CLAIM_SHADOW_LOCK."""
        shadow = _shadow_for(self)
        if shadow is None:
            return None
        try:
            ledger = _CLAIM_LEDGER.get(self)
            if ledger is None:
                ledger = {"seen": {}, "last": {}, "owner": {}}
                _CLAIM_LEDGER[self] = ledger
        except BaseException:  # noqa: BLE001
            ledger = None
        if ledger is not None:
            for _slot in ("seen", "owner"):
                for _k, _v in list(ledger[_slot].items())[:8192]:
                    shadow[_slot].setdefault(_k, _v)
            for _k, _v in list(ledger["last"].items())[:8192]:
                if _k not in shadow["last"] \
                        or _v > shadow["last"][_k]:
                    shadow["last"][_k] = _v
        seen = _safe_attr(self, "_seen")
        if type(seen) is dict:
            for key, value in list(seen.items())[:8192]:
                shadow["seen"].setdefault(key, value)
        last = _safe_attr(self, "_last_alert_bar")
        if type(last) is dict:
            for key, value in list(last.items())[:8192]:
                if type(value) is int and (
                        key not in shadow["last"]
                        or value > shadow["last"][key]):
                    shadow["last"][key] = value
        owner = _safe_attr(self, "_id_owner")
        if type(owner) is dict:
            for key, value in list(owner.items())[:8192]:
                shadow["owner"].setdefault(key, value)
        if ledger is not None:
            for _slot in ("seen", "last", "owner"):
                ledger[_slot].clear()
                ledger[_slot].update(shadow[_slot])
        try:
            object.__setattr__(
                self, "_seen", dict(shadow["seen"]))
            object.__setattr__(
                self, "_last_alert_bar", dict(shadow["last"]))
            object.__setattr__(
                self, "_id_owner", dict(shadow["owner"]))
            object.__setattr__(
                self, "_seen_ids", set(shadow["seen"].values()))
        except BaseException:  # noqa: BLE001,S110 -- shadow holds
            pass
        return shadow

    def _is_duplicate_locked(self, identity, shadow=None) -> bool:
        seen = shadow["seen"] if shadow else self._seen
        if identity in seen:
            return True
        last_map = shadow["last"] if shadow \
            else self._last_alert_bar
        last = last_map.get((identity[0], identity[2]))
        # Absolute distance (tg7c): replaying bars just BEFORE
        # the last alert (499, 498, ... after 500) each alerted
        # again — the signed diff read as outside cooldown.
        return last is not None and \
            abs(identity[1] - last) < self._cooldown_bars

    def is_duplicate(self, instrument: str, direction: int,
                     bar_index: int, alert_id: str = "") -> bool:
        identity = self._identity(instrument, direction, bar_index)
        if identity is None:
            return True     # unidentifiable: suppress, never spam
        with _CLAIM_SHADOW_LOCK:
            shadow = self._sync_shadow_locked()
            return self._is_duplicate_locked(identity, shadow)

    def _claim(self, identity, base_alert_id):
        """Atomically claim ``identity`` before rendering.

        Returns (alert_id, prev_last_bar) or None when duplicate.
        The claimed alert_id is disambiguated when the 3-char
        prefix id already belongs to a DIFFERENT identity
        (XAUUSD vs XAUJPY on the same bar both mint XAU500L —
        callbacks/outbox files keyed by that id would collide)."""
        with _CLAIM_SHADOW_LOCK:
            shadow = self._sync_shadow_locked()
            if self._is_duplicate_locked(identity, shadow):
                return None
            alert_id = base_alert_id
            owner = self._id_owner.get(alert_id)
            if owner is not None and owner != identity:
                digest = hashlib.sha256(
                    repr(identity).encode("utf-8")).hexdigest()
                for width in (10, 20, 40):
                    candidate = f"{base_alert_id[:40]}-{digest[:width]}"
                    if self._id_owner.get(candidate) in (None, identity):
                        alert_id = candidate
                        break
                else:
                    n = 2
                    while f"{base_alert_id[:40]}-{digest[:10]}-{n}" \
                            in self._id_owner:
                        n += 1
                    alert_id = f"{base_alert_id[:40]}-{digest[:10]}-{n}"
            key = (identity[0], identity[2])
            prev_last = self._last_alert_bar.get(key)
            self._seen[identity] = alert_id
            self._seen_ids.add(alert_id)
            self._id_owner[alert_id] = identity
            # Out-of-order bars never rewind the cooldown clock.
            self._last_alert_bar[key] = identity[1] \
                if prev_last is None else max(prev_last, identity[1])
            if shadow is not None:
                shadow["seen"][identity] = alert_id
                shadow["owner"][alert_id] = identity
                shadow["last"][key] = self._last_alert_bar[key]
            _led = _CLAIM_LEDGER.get(self)
            if _led is not None:
                _led["seen"][identity] = alert_id
                _led["owner"][alert_id] = identity
                _led["last"][key] = self._last_alert_bar[key]
            self._prune_locked(keep=identity, shadow=shadow)
            return alert_id, prev_last

    def _prune_locked(self, keep, shadow=None) -> None:
        cap = self._MAX_SEEN
        if not isinstance(cap, int) or isinstance(cap, bool) or cap < 1:
            cap = 4096
        while len(self._seen) > cap:
            oldest = next(iter(self._seen))
            if oldest == keep and len(self._seen) > 1:
                # Never evict the claim just made.
                items = list(self._seen.items())
                oldest = items[1][0]
            old_id = self._seen.pop(oldest)
            if shadow is not None:
                shadow["seen"].pop(oldest, None)
            if self._id_owner.get(old_id) == oldest:
                del self._id_owner[old_id]
                self._seen_ids.discard(old_id)
                if shadow is not None:
                    shadow["owner"].pop(old_id, None)
        while len(self._last_alert_bar) > cap:
            oldest_key = next(iter(self._last_alert_bar))
            if oldest_key == (keep[0], keep[2]) \
                    and len(self._last_alert_bar) > 1:
                oldest_key = list(self._last_alert_bar)[1]
            del self._last_alert_bar[oldest_key]
            if shadow is not None:
                shadow["last"].pop(oldest_key, None)
        _led = _CLAIM_LEDGER.get(self)
        if _led is not None and shadow is not None:
            for _slot in ("seen", "last", "owner"):
                _led[_slot].clear()
                _led[_slot].update(shadow[_slot])

    def _rollback(self, identity, alert_id, prev_last) -> None:
        """Undo a claim whose render/build failed, so the same
        signal can alert on retry.  The cooldown clock is restored
        only if no later claim advanced it meanwhile."""
        with _CLAIM_SHADOW_LOCK:
            shadow = self._sync_shadow_locked()
            if self._seen.get(identity) == alert_id:
                del self._seen[identity]
                if shadow is not None:
                    shadow["seen"].pop(identity, None)
                _led = _CLAIM_LEDGER.get(self)
                if _led is not None:
                    _led["seen"].pop(identity, None)
            if self._id_owner.get(alert_id) == identity:
                del self._id_owner[alert_id]
                self._seen_ids.discard(alert_id)
                if shadow is not None:
                    shadow["owner"].pop(alert_id, None)
                _led = _CLAIM_LEDGER.get(self)
                if _led is not None:
                    _led["owner"].pop(alert_id, None)
            key = (identity[0], identity[2])
            claimed_last = identity[1] if prev_last is None \
                else max(prev_last, identity[1])
            if self._last_alert_bar.get(key) == claimed_last:
                _led = _CLAIM_LEDGER.get(self)
                if prev_last is None:
                    self._last_alert_bar.pop(key, None)
                    if shadow is not None:
                        shadow["last"].pop(key, None)
                    if _led is not None:
                        _led["last"].pop(key, None)
                else:
                    self._last_alert_bar[key] = prev_last
                    if shadow is not None:
                        shadow["last"][key] = prev_last
                    if _led is not None:
                        _led["last"][key] = prev_last

    def process(self, df, state, signal, *, instrument: str = "XAUUSD",
                mode: str = "swing", features=None,
                forecast=None, chart_style: str | None = None,
                _build=build_alert, _make_id=make_alert_id,
                _dissent=_signal_dissent) -> Alert | None:
        """Build and dispatch an alert for ``signal`` at ``state``.

        Returns None when the dedup/cooldown suppresses it.  The
        cooldown is checked before any rendering, so a suppressed
        signal costs nothing.
        """
        signal = _snapshot_signal(signal)
        instrument = exact_str(instrument)
        if instrument is None:
            raise ValueError("instrument is not a string")
        identity = self._identity(
            instrument, _safe_attr(signal, "direction"),
            _safe_attr(signal, "index"))
        if identity is None:
            raise ValueError(
                "signal identity is not (instrument, exact bar "
                "index, direction +/-1)")
        inflight = getattr(_INFLIGHT, "keys", None)
        if inflight is None:
            inflight = _INFLIGHT.keys = set()
        key = (id(self), identity)
        if key in inflight:
            return None     # re-entrant duplicate: exactly once
        inflight.add(key)
        try:
            return self._process_claimed(
                df, state, signal, instrument, mode, features,
                forecast, chart_style, identity, _build,
                _make_id, _dissent)
        finally:
            inflight.discard(key)

    def _process_claimed(self, df, state, signal, instrument,
                         mode, features, forecast, chart_style,
                         identity, _build, _make_id, _dissent):
        if chart_style is not None:
            chart_style = next(
                (style for style in charts.STYLES
                 if style == exact_str(chart_style)), None)
            if chart_style is None:
                raise ValueError("unknown chart style")
        mode = exact_str(mode)
        if mode is None or not mode.strip() \
                or len(mode) > 32 or any(
                    not ch.isprintable() for ch in mode):
            raise ValueError("mode is not a short printable string")
        base_alert_id = _make_id(
            instrument, identity[1], identity[2])
        claim = self._claim(identity, base_alert_id)
        if claim is None:
            return None
        alert_id, prev_last = claim

        def _collect_dissent(forecast_line):
            found = _dissent(signal, forecast_line)
            if found is None:
                # tg13c: dissent beside the signal in mode /
                # instrument / features / forecast attributes
                # dispatched to every sender (mirror
                # included) as a clean signal.
                for _value in (mode, instrument):
                    if phrase_dissent(_value):
                        found = _value
                        break
            if found is None and features is not None:
                found = _dissent(
                    SimpleNamespace(features=features), None)
            if found is None and forecast is not None:
                found = _dissent(
                    SimpleNamespace(forecast=forecast), None)
            return found

        # tg14c generator TOCTOU: capture the forecast line
        # and the dissent verdict BEFORE rendering -- a
        # renderer exhausting a generator note/features
        # (or flipping the forecast) once erased the
        # dissent the post-render scan then judged clean.
        # The post-render scan still runs, so dissent a
        # renderer ADDS by mutation withholds too.
        forecast_line = None
        if forecast is not None:
            try:
                forecast_line = forecast.line()
            except Exception:  # noqa: BLE001 — note is optional
                forecast_line = None
        dissent = _collect_dissent(forecast_line)
        try:
            # The renderer gets its own snapshot (tg8b): it
            # must not mutate the signal the alert builds from.
            png = self._render(df, state,
                               _snapshot_signal(signal),
                               style=chart_style or self._chart_style,
                               features=features, forecast=forecast,
                               instrument=instrument, mode=mode)
            png = snapshot_bytes(png, MAX_CHART_BYTES)
            if png is None:
                raise TypeError("chart renderer did not return bytes")
            alert = _build(signal, instrument=instrument,
                           mode=mode, chart_png=png,
                           forecast_note=forecast_line)
        except BaseException:
            self._rollback(identity, alert_id, prev_last)
            raise
        alert.alert_id = alert_id
        if dissent is None:
            dissent = _collect_dissent(forecast_line)
        if dissent is not None:
            # Refused/mirror-only signal (tg12c): renders
            # NOT TAKEN named for the owner, mirrors nothing
            # -- no sender is called at all.
            note = single_line_text(dissent, "", 200)
            alert.text = (
                f"⛔ NOT TAKEN — {alert.instrument} "
                f"{alert.direction_label}: {note}\n\n"
                + alert.text)
            alert.is_golden = False
            alert.send_results = [SendResult(
                "sender", False, "error",
                "dispatch withheld: phrase dissent beside "
                "signal fields")]
            return alert
        # Dispatch begins: the claim is kept whatever senders do —
        # a sender that delivered is never duplicated by a retry.
        results: list[SendResult] = []
        dispatched: set[int] = set()
        # Snapshot EVERY send-facing field (tg5a text/chart/id,
        # tg6a the rest): a sender mutating alert.direction/
        # instrument/score/factors once made every later sender
        # dispatch the mutated (forged or owner-only) alert —
        # the email subject and the telegram UNKNOWN gate read
        # direction/instrument, not only the text.  Restored
        # before each sender and at the end.
        _fields = ("alert_id", "instrument", "mode", "direction",
                   "kind", "score", "is_golden", "entry_ref",
                   "entry_zone", "invalidation", "targets",
                   "factors", "timestamp", "bar_index", "atr",
                   "forecast_note", "chart_png", "text")
        _snap = {}
        for _name in _fields:
            _value = getattr(alert, _name, None)
            if _name in ("targets", "factors"):
                _value = list(_value) \
                    if isinstance(_value, (list, tuple)) else _value
            elif _name == "chart_png":
                _value = snapshot_bytes(_value)
                if _value is None:
                    _value = b""
            elif _name in ("text", "alert_id", "instrument",
                           "mode", "kind"):
                _value = exact_str(_value)
            _snap[_name] = _value

        def _restore():
            for _name, _value in _snap.items():
                if _name in ("targets", "factors") and \
                        isinstance(_value, list):
                    _value = list(_value)
                setattr(alert, _name, _value)

        # A senders attribute mutated to a string/dict/huge list
        # after construction must not flood dispatch: only a
        # bounded exact list/tuple of senders dispatches at all.
        _senders = _safe_attr(self, "senders")
        _sender_list = exact_sequence(_senders)
        if _sender_list is None:
            results.append(SendResult(
                "sender", False, "error",
                "senders is not a list — nothing dispatched"))
            _restore()
            alert.send_results = results
            return alert
        for sender in _sender_list[:_MAX_SENDERS]:
            if id(sender) in dispatched:
                continue
            dispatched.add(id(sender))
            _restore()
            # Channel/mode read once per sender (tg6a): a
            # flipping property must not report one channel on
            # success and another on failure.
            _channel = _sender_channel(sender)
            _mode = single_line_text(
                _safe_attr(sender, "mode"), "", 32)
            send = _safe_attr(sender, "send")
            if not callable(send):
                results.append(SendResult(
                    _channel, False, "error",
                    "sender has no callable send(alert)"))
                continue
            try:
                result = send(alert)
            except KeyboardInterrupt:
                raise  # the owner's stop stays a stop
            except BaseException as exc:  # noqa: BLE001 — isolation:
                # a sender raising SystemExit (conc4b) blocked
                # every later sender while the claim stayed
                # recorded, so no retry could ever deliver.
                results.append(SendResult(
                    _channel, False,
                    _mode if _mode in ("live", "outbox", "skill")
                    else "error",
                    _exc_detail(exc)))
                continue
            results.append(_normalize_result(sender, result,
                                             _channel))
        _restore()
        alert.send_results = results
        return alert
