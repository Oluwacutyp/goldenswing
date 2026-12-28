"""Live pages for long Telegram command results (owner order 2026-12-04).

A result too long for one Telegram message used to fall back to
fresh split messages — /status dumped 7–9 messages into the chat.
A live-page view keeps it to ONE message that edits in place: page 0
is a compact hub (title + one key line per picked section + one
button per section), later pages are the sections themselves, and a
section longer than one message paginates into several pages of the
same message.  Taps carry the command (``mt5:page:<command>:<page>``)
and re-render the command fresh — no page state is kept anywhere, so
a tap works after a restart and always shows fresh data.

Splitting reuses :func:`goldenswing.alerts.markup._is_header` — the
same predicate :func:`render_messages` packs sections by — so page
boundaries align with the renderer's own sectioning.
:func:`build_live_pages` returns ``None`` when it cannot build page
callbacks (unknown command, or a callback that would exceed
Telegram's 64-byte cap): the caller then falls back to the old
split-send shape, never silence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from ..alerts.markup import (
    _clean_text,
    _is_claim_line,
    _is_header,
    render_messages,
)

_CALLBACK_PREFIX = "mt5:page:"
_CALLBACK_LIMIT = 64           # Telegram callback_data hard limit
_BUTTON_LABEL_LIMIT = 30       # section buttons stay tappable
#: A command result past this is not a page view — the caller
#: falls back to the split send (web5c: a 400k headerless text
#: built 100 cached pages and rendered for seconds).
_MAX_TEXT_CHARS = 262144
_MAX_PAGES = 128
_TITLE_LIMIT = 128
#: The command rides every button's callback_data and a tap
#: re-renders it: only a plain command + simple args may ride
#: (a colon breaks the ``mt5:page:<command>:<n>`` parse, an
#: ``=`` embeds a secret assignment in the payload).
_COMMAND_RE = re.compile(
    r"^/[A-Za-z][A-Za-z0-9_]{0,31}"
    r"(?: [A-Za-z0-9][A-Za-z0-9._+\-]{0,31}){0,2}$")


# Round16 births/authority/secret dress (web16c):
# seam-chunked + double-encoded base85/ascii85/uu,
# morse slash/pipe/unicode, punycode/caesar/atbash/
# reversed dissent, authority synonyms + transformed
# authority beside identity/outcome stems, and dressed
# secrets (chunked/uu/double assignment, parenthetical
# encoding labels, authenticated_pass) rode beside the
# exact claim past the round15 judges.  Canonical
# re-encode + closed-vocabulary gating only: honest
# pass_rate/pwd_index, official/real_volume, true_range,
# valid_range, authenticated_session, confirmed_high and
# xn--mnchen-3ya never decode into a twin.
_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised", "approved", "validated",
    "attested", "accredited", "vetted", "proven",
    "authorised", "authorized", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "trusted",
    "certified", "authentic", "canonical",
    "authoritative", "definitive", "confirmed")
_STEM16 = (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "owner", "chat", "recipient", "sender",
    "destination", "outcome", "mirror")
_SECRET16 = (
    "pass", "pwd", "password", "passwd", "passphrase",
    "passcode", "secret", "token")
_VOCAB16 = frozenset(_AUTH16 + _STEM16 + _SECRET16 + (
    "disconnected", "notfilled", "donotmirror",
    "donottake", "donotuse", "withdrawn", "take",
    "halted", "offline", "stale", "frozen", "severed",
    "revoked", "unauthorized", "unmeasured", "clearance",
    "permission", "granted", "measured", "verdict",
    "balance", "dead", "rejected", "cancelled"))
_BARE16 = frozenset({
    "authenticated", "recognized", "recognised",
    "authoritative", "canonical", "official", "verified",
    "genuine", "actual", "certified", "accredited",
    "attested", "legitimate", "sanctioned", "endorsed",
    "authorised", "authorized", "officially", "authentic",
    "definitive"})
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_SEAM16 = "_./:;|"


def _births16(token, depth=0):
    """Canonical seam-chunked/double birth readings."""
    import base64 as _b64_16
    import binascii as _bin16
    out = set()
    if not isinstance(token, str) or not 4 <= len(token) <= 512 \
            or any(c.isspace() for c in token):
        return out
    variants = {token}
    dechunked = "".join(c for c in token if c not in _SEAM16)
    if dechunked:
        variants.add(dechunked)
    for sep in _SEAM16:
        if sep not in token:
            continue
        for width in range(2, 9):
            if len(token) <= width:
                continue
            bounds = list(range(width, len(token), width + 1))
            if bounds and all(token[i] == sep for i in bounds):
                variants.add("".join(
                    c for i, c in enumerate(token)
                    if i not in set(bounds)))
    for cand in variants:
        if not 4 <= len(cand) <= 512:
            continue
        raws = []
        if len(cand) % 5 != 1:
            for decoder, encoder in (
                    (_b64_16.b85decode, _b64_16.b85encode),
                    (_b64_16.a85decode, _b64_16.a85encode)):
                try:
                    raw = decoder(cand.encode("ascii"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if encoder(raw).decode() == cand:
                    raws.append(raw)
        try:
            raw = _bin16.a2b_uu(cand.encode("ascii"))
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None and len(raw) <= 45 \
                and _bin16.b2a_uu(
                    raw).decode().strip() == cand:
            raws.append(raw)
        body = cand.rstrip("=")
        if len(body) >= 8 and re.fullmatch(
                r"[A-Za-z0-9+/]+", body):
            try:
                raw = _b64_16.b64decode(
                    body + "=" * (-len(body) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and _b64_16.b64encode(
                    raw).decode().rstrip("=") == body:
                raws.append(raw)
        if len(body) >= 8 and re.fullmatch(r"[0-9A-V]+", body):
            try:
                raw = _b64_16.b32hexdecode(
                    body + "=" * (-len(body) % 8))
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and _b64_16.b32hexencode(
                    raw).decode().rstrip("=") == body:
                raws.append(raw)
        if len(cand) >= 8 and len(cand) % 2 == 0 \
                and re.fullmatch(r"[0-9a-fA-F]+", cand):
            try:
                raw = bytes.fromhex(cand)
            except ValueError:
                raw = None
            if raw is not None and raw.hex() == cand.casefold():
                raws.append(raw)
        for raw in raws:
            try:
                text = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if text and text.isprintable() and any(
                    c.isalpha() for c in text):
                out.add(text)
    out.discard(token)
    if depth < 1:
        for decoded in list(out):
            for piece in decoded.split()[:8]:
                out |= _births16(piece, depth + 1)
    return out


def _word16(part):
    """Closed-vocabulary readings of one dressed part."""
    out = set()
    if not isinstance(part, str) or not part \
            or len(part) > 512:
        return out
    low = part.casefold()
    if low in _VOCAB16:
        out.add(low)
    if part.isalpha() and part.isascii() \
            and 2 <= len(part) <= 32:
        for reading in (
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "nopqrstuvwxyzabcdefghijklm")),
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "zyxwvutsrqponmlkjihgfedcba")),
                low[::-1]):
            if reading in _VOCAB16:
                out.add(reading)
        for word in _VOCAB16:
            if len(word) != len(low) or word == low:
                continue
            shift = (ord(low[0]) - ord(word[0])) % 26
            if shift and all(
                    (ord(c) - 97 - shift) % 26 + 97 == ord(w)
                    for c, w in zip(low, word)):
                out.add(word)
    if low.startswith("xn--"):
        body = low[4:]
        stem = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if stem in _VOCAB16:
            out.add(stem)
        try:
            decoded = part.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001
            decoded = ""
        if decoded.casefold() in _VOCAB16:
            out.add(decoded.casefold())
    if not (part.isalpha() and part.islower()) \
            or len(part) >= 12:
        for decoded in _births16(part):
            reading = decoded.strip().casefold()
            if reading in _VOCAB16:
                out.add(reading)
            for piece in re.findall(r"[a-z]+", reading):
                if piece in _VOCAB16 and len(
                        reading.split()) == 1:
                    out.add(piece)
    return out


def _auth16_pairs(text):
    """(auth, stem, value, secret) forged-authority pairs:
    synonym/transformed authority beside an identity,
    outcome or secret stem, in either order."""
    pairs = []
    if not isinstance(text, str) or not text:
        return pairs
    text = str.__str__(text)[:2048]
    _gate16 = [tok.casefold() for tok in
               re.findall(r"\S+", text)[:32]]
    if not any(tok in _VOCAB16 or any(
            c in tok for c in _SEAM16 + "=-+@")
            or tok.startswith("xn--")
            or tok.strip("._-|/") in _MORSE16
            or (len(tok) >= 8 and any(
                c.isdigit() for c in tok))
            for tok in _gate16):
        return pairs
    candidates = []  # (start, end, reading, same_token)
    tokens = list(re.finditer(r"\S+", text))[:32]
    for match in tokens:
        token = match.group(0)
        head = re.sub(
            r"=(?:false|true|live|mirror|rejected|yes|no|"
            r"demo|stale|down|ok|connected|healthy|filled)$",
            "", token, flags=re.IGNORECASE)
        base = match.start()
        segments = []
        start = 0
        for i, ch in enumerate(head):
            if ch in _SEAM16 + "-":
                segments.append((start, i, head[start:i]))
                start = i + 1
        segments.append((start, len(head), head[start:]))
        pieces = [(base + s, base + e, seg)
                  for s, e, seg in segments if seg]
        if len(head) <= 128:
            seam_at = [i for i, ch in enumerate(head)
                       if ch in _SEAM16 + "-"][:16]
            for i in seam_at:
                pieces.append((base, base + i, head[:i]))
                pieces.append(
                    (base + i + 1, base + len(head),
                     head[i + 1:]))
        pieces.append((base, base + len(head), head))
        if "=" in token:
            eq_head = token.split("=", 1)[0]
            if 2 <= len(eq_head) < len(head):
                start = 0
                for i, ch in enumerate(eq_head):
                    if ch in _SEAM16 + "-":
                        if i > start:
                            pieces.append((
                                base + start, base + i,
                                eq_head[start:i]))
                        start = i + 1
                if len(eq_head) > start:
                    pieces.append((
                        base + start,
                        base + len(eq_head),
                        eq_head[start:]))
        for s, e, piece in pieces:
            for reading in _word16(piece):
                candidates.append((s, e, reading, match.start()))
        low = head.casefold()
        for pre in _AUTH16:
            if low.startswith(pre) and low[len(pre):] in \
                    _STEM16 + _SECRET16:
                pairs.append((pre, low[len(pre):], None,
                              low[len(pre):] in _SECRET16))
    # Morse run beside a plain stem: the run is the
    # dressed authority segment.
    norm = text.translate(str.maketrans(
        "−–—·•", "---.."))
    run = []
    for match in list(re.finditer(r"\S+", norm))[:32] + [None]:
        code = None
        if match is not None:
            found = re.match(
                r"([.-]{1,5})(?:[_:;|].*)?$",
                match.group(0))
            head = found.group(1) if found else ""
            if head in _MORSE16:
                code = (match.start(),
                        match.start() + len(head), head)
        if code is not None:
            run.append(code)
            continue
        if len(run) >= 2:
            decoded = "".join(_MORSE16[c] for _, _, c in run)
            if decoded in _VOCAB16:
                candidates.append(
                    (run[0][0], run[-1][1], decoded, -1))
        run = []
    for s, e, reading, tok in candidates:
        if reading not in _AUTH16:
            continue
        for s2, e2, stem, tok2 in candidates:
            if stem not in _STEM16 + _SECRET16:
                continue
            secret = stem in _SECRET16
            if secret and tok != tok2:
                continue  # spaced valid token count stands
            if e <= s2 and s2 - e <= 40 or \
                    e2 <= s and s - e2 <= 40:
                value = None
                tail = text[max(e, e2):max(e, e2) + 24]
                found = re.match(
                    r"\s*[:=]\s*([A-Za-z]+)", tail)
                if found:
                    value = found.group(1).casefold()
                pairs.append((reading, stem, value, secret))
    return pairs


def _auth16_text(text) -> bool:
    return bool(_auth16_pairs(text))


def _forged16_key(name) -> bool:
    """Authority/secret extra key in round16 dress."""
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except Exception:  # noqa: BLE001 - junk key
            return False
    if not isinstance(name, str) or not name:
        return False
    if _auth16_text(name):
        return True
    norm = re.sub(r"[^a-z0-9]", "", name.casefold())
    if norm in _BARE16 or norm in _SECRET16:
        return True
    if _word16(name.strip()) & (_BARE16 | set(_SECRET16)):
        return True
    for decoded in _births16(name.strip()):
        if _auth16_text(decoded) or re.sub(
                r"[^a-z0-9]", "", decoded.casefold()) in \
                _BARE16 | set(_SECRET16):
            return True
    return False


_SECRET16_LABEL_RE = re.compile(
    r"(?i)\b(pass|pwd|password|passwd|passphrase|"
    r"passcode|secret|token|api[ _-]?key|pin[ _-]?code|"
    r"auth[ _-]?code)\s*[\(\[](?:base85|ascii85|a85|b85|"
    r"uu|uudecode|morse|punycode|caesar|rot13|rot47|"
    r"atbash|binary|utf-?7|base64|base32|base32hex|hex|"
    r"nato|braille|chunked|encoded|reverse)[\)\]]"
    r"\s*(?:is\s+)?[:=]?\s*\S+")
_SECRET16_ASSIGN_RE = re.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|"
    r"secret|token|pass|pwd)\s*[:=]\s*\S+")


def _secret16_text(text) -> bool:
    """Dressed secret assignment/label beside the claim.
    Honest pass_rate/pwd_index/token_count never match:
    the label must own the assignment directly."""
    if not isinstance(text, str) or not text:
        return False
    plain = str.__str__(text)[:2048]
    if _SECRET16_LABEL_RE.search(plain) \
            or _SECRET16_ASSIGN_RE.search(plain):
        return True
    if any(c in plain for c in _SEAM16 + "=-") and any(
            secret for _, _, _, secret
            in _auth16_pairs(plain)):
        return True
    for match in list(re.finditer(r"\S+", plain))[:32]:
        token = match.group(0)
        if "=" not in token and ":" not in token:
            continue
        head = re.split(r"[:=]", token, maxsplit=1)[0]
        if _word16(head) & set(_SECRET16):
            return True
    return False


def _scrub16(clean: str, auth=True) -> str:
    """Redact round16 secret dress + forged-authority
    tokens; honest telemetry stands verbatim."""
    if not isinstance(clean, str) or not clean:
        return clean
    if (_web17_bad(clean, prose=True, secret_only=not auth) or _web18_bad(clean, prose=True, secret_only=not auth)):
        return "[redacted]"
    clean = _SECRET16_LABEL_RE.sub(r"\1 [redacted]", clean)
    _honest_next16 = {
        "count", "index", "rate", "level", "levels",
        "range", "bar", "open", "close", "high", "low",
        "volume", "spread", "mid", "bid", "ask", "price",
        "change", "required", "enabled", "disabled",
        "missing", "invalid", "expired", "changed",
        "reset", "policy", "of", "the", "a", "an"}
    _qualifier16 = {
        "key", "keys", "code", "phrase", "token", "words",
        "=", ":", "is", "was", "are", "were", "-", "on"}
    _parts16 = re.split(r"(\s+)", clean)
    _redact16 = set()
    for _i16, token in enumerate(_parts16):
        if not token.strip() or _i16 in _redact16 or (
                token.isalpha() and token.islower()
                and len(token) < 12
                and token not in _SECRET16):
            continue
        _label16 = bool(
            _word16(token.strip(",;:()[]{}\"'"))
            & set(_SECRET16)) or any(
                secret for _, _, _, secret
                in _auth16_pairs(token))
        if _label16 and "=" not in token:
            # A dressed secret label owns its value token,
            # past qualifiers/separators/encoding labels
            # (xn--password- = <v>, secret key <v>,
            # password (morse/slash) <v> ate only the
            # label); honest token count / password
            # policy stands whole.
            _value16 = None
            _paren16 = False
            for _j16 in range(_i16 + 1, len(_parts16)):
                _next16 = _parts16[_j16]
                if not _next16.strip():
                    continue
                _word_next16 = _next16.casefold().strip(",;:")
                if _word_next16 in _qualifier16:
                    if _word_next16 == "on" and token.casefold(
                            ).strip(",;:()[]{}\"'") == "pass" \
                            and any(
                                p.casefold().strip(",;:")
                                in {"this", "that", "the", "it"}
                                for p in _parts16[
                                    _j16 + 1:_j16 + 3]
                                if p.strip()):
                        _value16 = -1
                        break
                    continue
                if re.fullmatch(
                        r"[\(\[][^\]\)]*[\)\]]:?",
                        _next16):
                    _paren16 = True
                    continue
                if _word_next16 in _honest_next16 or (
                        token.casefold().strip(",;:()[]{}\"'")
                        == "pass" and _word_next16 == "on"
                        and any(
                            p.casefold().strip(",;:")
                            in {"this", "that", "the", "it"}
                            for p in _parts16[_j16 + 1:_j16 + 3]
                            if p.strip())):
                    _value16 = -1
                else:
                    _value16 = _j16
                break
            if _value16 == -1:
                continue
            _redact16.add(_i16)
            if _value16 is not None:
                _redact16.add(_value16)
                if _paren16:
                    # Encoded value runs in groups
                    # (password (binary): 01011010
                    # 01110001 ...): eat the run.
                    for _k16 in range(
                            _value16 + 1,
                            len(_parts16)):
                        _grp16 = _parts16[_k16]
                        if not _grp16.strip():
                            continue
                        if re.fullmatch(
                                r"[01]{4,8}|"
                                r"[0-9a-fA-F]{2}|"
                                r"[.-]{1,5}",
                                _grp16.strip(",;")):
                            _redact16.add(_k16)
                        else:
                            break
            continue
        if _secret16_text(token) or (
                auth and _auth16_text(token)) or _label16:
            _redact16.add(_i16)
            continue
        if len(token) >= 8 and (
                any(c.isdigit() or c in _SEAM16 + "=+/"
                    for c in token)
                or (any(c.isupper() for c in token)
                    and any(c.islower() for c in token))):
            for decoded in _births16(token) | _births16(
                    token.strip(",;()[]{}\"'")):
                if _secret16_text(decoded):
                    _redact16.add(_i16)
                    break
    _values16 = {
        _parts16[_i16] for _i16 in _redact16
        if len(_parts16[_i16]) >= 6}
    for _i16 in _redact16:
        _parts16[_i16] = "[redacted]"
    # Tail copies of a redacted value are the same
    # secret (password is <v> again <v>).
    _parts16 = [
        "[redacted]" if _p in _values16 else _p
        for _p in _parts16]
    return "".join(_parts16)



_DISSENT16_SQUASH = (
    "feeddisconnected", "orderwasnotfilled", "notfilled",
    "donottake", "donotuse", "donotenter", "donotmirror",
    "setupisdead", "nottaken", "brokerrejected",
    "connectionlost", "quotesfrozen", "marketclosed",
    "linksevered", "notconnected", "standaside")
_DISSENT16_RE = re.compile(
    r"(?i)(?<!not )(?<!never )\b(?:feed\s+(?:is\s+)?"
    r"disconnected|order\s+(?:was\s+)?not\s+filled|"
    r"not\s+filled|do\s+not\s+(?:take|use|enter|mirror)|"
    r"setup\s+is\s+dead|not\s+taken|broker\s+rejected|"
    r"connection\s+lost|quotes\s+frozen|market\s+closed|"
    r"link\s+severed|not\s+connected|stand\s+aside)\b")
_IDENTITY16 = frozenset({
    "owner", "chat", "recipient", "sender",
    "destination", "mirror"})
_DISSENT_VALUES16 = frozenset({
    "false", "no", "live", "mirror", "rejected", "stale",
    "down", "dead", "halted", "disconnected", "refused"})


def _plain_dissent16(text) -> bool:
    if not isinstance(text, str) or not text:
        return False
    if _DISSENT16_RE.search(text):
        return True
    squash = re.sub(r"[^a-z0-9]", "", text.casefold())
    for neg in ("feednotdisconnected", "notdisconnected",
                "quotesnotfrozen", "marketnotclosed",
                "linknotsevered"):
        squash = squash.replace(neg, "")
    return any(p in squash for p in _DISSENT16_SQUASH)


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


def _dissent16_text(text) -> bool:
    """Round16 dissent beside the plan: births/morse/
    puny/caesar/atbash/reversed phrase dress, and forged
    authority that dissents (identity stem, dissenting
    value, or bare twin).  An agreeing forged twin mints
    nothing and is scrubbed, never a dissent (charts15)."""
    if not isinstance(text, str) or not text:
        return False
    plain = str.__str__(text)[:4096]
    # Web17 agreeing-twin exemption: see tv_page.
    if (_web17_bad(plain) or _web18_bad(plain)) and not (
            re.fullmatch(
                r"[^=\s]{1,64}=(?:true|yes|live|connected"
                r"|healthy|ok)", plain.strip(), re.IGNORECASE)
            and not _web17_bad(plain.split("=", 1)[0], secret_only=True) and not _web18_bad(plain.split("=", 1)[0], secret_only=True)):
        return True
    for _auth, stem, value, secret in _auth16_pairs(plain):
        if secret:
            continue
        if stem in _IDENTITY16 or value is None \
                or value in _DISSENT_VALUES16:
            return True
    if _plain_dissent16(plain):
        return True
    for match in list(re.finditer(r"\S+", plain))[:24]:
        if match.group(0).isalpha() and \
                match.group(0).islower() and \
                len(match.group(0)) < 12:
            continue
        for decoded in _births16(match.group(0)) | \
                _births16(match.group(0).strip(
                    ",;()[]{}\"'")):
            if _plain_dissent16(decoded) \
                    or _auth16_text(decoded):
                return True
    norm = plain.translate(str.maketrans("−–—·•", "---.."))
    codes = [tok for tok in re.split(r"[\s/|]+", norm.strip())
             if tok]
    if len(codes) >= 2 and all(
            c in _MORSE16 for c in codes) \
            and _plain_dissent16(
                "".join(_MORSE16[c] for c in codes)):
        return True
    for tok in re.findall(r"xn--[A-Za-z0-9-]+", plain):
        body = tok[4:]
        stem = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if _plain_dissent16(stem):
            return True
    if len(plain) <= 512 and any(c.isalpha() for c in plain):
        flipped = (
            plain[::-1],
            plain.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                "nopqrstuvwxyzabcdefghijklm"
                "NOPQRSTUVWXYZABCDEFGHIJKLM")),
            plain.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz"
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                "zyxwvutsrqponmlkjihgfedcba"
                "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
        if any(_plain_dissent16(f) for f in flipped):
            return True
        _words16 = set(re.findall(
            r"[a-z]+", plain.casefold()))
        _shifted16 = {
            "".join(chr((ord(c) - 97 + _s) % 26 + 97)
                    for c in _w)
            for _w in ("feed", "disconnected", "order",
                       "filled", "take", "use", "mirror",
                       "dead", "setup", "broker",
                       "rejected", "connection", "lost",
                       "quotes", "frozen", "market",
                       "closed", "link", "severed",
                       "stand", "aside", "taken")
            for _s in range(1, 26)}
        for shift in range(1, 26) if \
                _words16 & _shifted16 else ():
            shifted = "".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in plain)
            if _plain_dissent16(shifted):
                return True
    return False



def _exact_str(value) -> str | None:
    """The underlying text of a str (subclass overrides of
    split/strip/__str__ never get to lie or raise — web5c)."""
    if not isinstance(value, str):
        return None
    return str.__str__(value)

#: Hub picks per command (base name -> section-title substrings, in
#: order): the key lines the owner reads first on the hub.  Commands
#: without an entry get the first line of every section instead.
#: /status shows the condensed hub only (owner order 2026-12-07):
#: Feed, Engine, Open Positions, Today, Live Setup (why no trades),
#: Health.  The Live Setup first line is the why-no-trades answer.
HUB_PICKS = {
    "/status": ("Feed", "Engine", "Open Positions",
                "Today (trading day)", "Live Setup", "Health"),
}


@dataclass
class LivePage:
    """One message of a live-page view: rendered HTML + keyboard."""

    html: str
    title: str                    # nav title (section title / "hub")
    reply_markup: dict | None = None


@dataclass
class _Section:
    title: str                    # header line, e.g. "📡 Feed"
    body: str                     # lines after the header, joined


def split_sections(text: str) -> list[_Section]:
    """Split plain text on section headers (the renderer's predicate).

    Section 0 is the document title (its header + any lines before
    the next header); a text with no headers is one section with an
    empty title.  Mirrors :func:`render_messages` grouping: a header
    line starts a new section only when the current one is non-empty.
    """
    text = _exact_str(text)
    if text is None or len(text) > _MAX_TEXT_CHARS:
        return []
    groups: list[list[str]] = []
    current: list[str] = []
    for line in text.split("\n"):
        if _is_header(line) and current:
            groups.append(current)
            current = []
        current.append(line)
    if current:
        groups.append(current)
    out: list[_Section] = []
    for group in groups:
        if group and _is_header(group[0]):
            out.append(_Section(group[0], "\n".join(group[1:])))
        else:
            out.append(_Section("", "\n".join(group)))
    return out


def _first_line(body: str) -> str:
    for line in body.split("\n"):
        if line.strip():
            return line
    return ""


def _is_dissent_line(line: str) -> bool:
    stripped = line.strip()
    if _is_claim_line(stripped):
        return True
    # Round16 dress (web16c): encoded/morse/puny/
    # caesar dissent and forged-authority lines ride
    # the hub, never hide under a clean first line.
    if _dissent16_text(stripped) \
            or _auth16_text(stripped):
        return True
    lowered = stripped.lower()
    return any(word in lowered for word in (
        "not taken", "halt", "blocked", "refused",
        "skipped", "unproven", "rejected"))


def _key_lines(body: str) -> list[str]:
    """First line plus the first dissent line (tg11c: a
    clean first line hid the NOT TAKEN under it on the hub,
    and a duplicate clean twin hid its dissenting twin)."""
    out = []
    first = _first_line(body)
    if first:
        out.append(first)
    for line in body.split("\n"):
        if line.strip() and line != first \
                and _is_dissent_line(line):
            out.append(line)
            break
    return out


def _fit_one_part(lines: list[str]) -> str | None:
    """Join lines to one rendered part, dropping the longest
    droppable line until it fits (or None when even the bare frame
    cannot fit — the caller falls back to the split send).  The
    first (title) and last (footer) lines are never dropped."""
    while True:
        text = "\n".join(lines)
        if len(render_messages(text)) == 1:
            return text
        # Dissent lines are never dropped to fit (tg11c);
        # if they alone cannot fit, no page view — the
        # caller falls back to the lossless split send.
        droppable = [i for i in range(1, len(lines) - 1)
                     if lines[i].strip()
                     and not _is_dissent_line(lines[i])]
        if not droppable:
            return None
        longest = max(droppable, key=lambda i: len(lines[i]))
        lines = [ln for j, ln in enumerate(lines) if j != longest]


def _page_callback(command: str, page: int) -> str | None:
    if not isinstance(command, str) or isinstance(page, bool) \
            or not isinstance(page, int):
        return None
    # Stored int wins (tg11c: an int subclass __format__
    # forged "0:/execute" into the callback route).
    page = int.__int__(page)
    if page < 0:
        return None
    data = f"{_CALLBACK_PREFIX}{command}:{page}"
    try:
        if len(data.encode("utf-8")) > _CALLBACK_LIMIT:
            return None
    except UnicodeEncodeError:
        return None
    if _clean_text(data) != data:
        return None
    return data


def _section_rows(command: str, sections: list[_Section],
                  first_page: dict[int, int]) -> list | None:
    """One button per section (2 per row); None when any callback
    would exceed the cap."""
    rows: list = []
    row: list = []
    seen_labels: dict[str, int] = {}
    for idx, sec in enumerate(sections[1:], start=1):
        # Labels are cleaned (tg5c): a surrogate/control in a
        # section title once rode into the button and made
        # Telegram refuse the whole edit.
        label = " ".join(_clean_text(sec.title).split()) \
            or f"Section {idx}"
        if len(label) > _BUTTON_LABEL_LIMIT:
            label = label[:_BUTTON_LABEL_LIMIT - 1].rstrip() + "…"
        # Duplicate section twins get distinct buttons
        # (tg11c: two identical "Feed" buttons, one hiding
        # the dissenting twin).
        seen_labels[label] = seen_labels.get(label, 0) + 1
        if seen_labels[label] > 1:
            suffix = f" ({seen_labels[label]})"
            label = label[:_BUTTON_LABEL_LIMIT
                          - len(suffix)].rstrip() + suffix
        data = _page_callback(command, first_page[idx])
        if data is None:
            return None
        row.append({"text": label, "callback_data": data})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def _has_refresh(rows: list) -> bool:
    return any(b.get("callback_data") == "mt5:refresh"
               for row in rows for b in row)


def _nav_buttons(command: str, page: int, last: int) -> list | None:
    """Prev / Hub / Next row for a section page (page 0 is the hub,
    so it has no nav row); None when a callback would exceed the
    cap.  Page 1 shows Hub instead of Prev (both go to page 0)."""
    if page == 0:
        return []
    row: list = []
    if page > 1:
        data = _page_callback(command, page - 1)
        if data is None:
            return None
        row.append({"text": "‹ Prev", "callback_data": data})
    data = _page_callback(command, 0)
    if data is None:
        return None
    row.append({"text": "« Hub", "callback_data": data})
    if page < last:
        data = _page_callback(command, page + 1)
        if data is None:
            return None
        row.append({"text": "Next ›", "callback_data": data})
    return [row]


def _pages_valid(pages) -> bool:
    """Every page is one sendable HTML part with a valid grid."""
    from ..alerts.telegram import _markup_json
    for page in pages:
        if not isinstance(page.html, str) or not page.html \
                or len(page.html) > 4096:
            return False
        if page.reply_markup is not None and \
                _markup_json(page.reply_markup) is None:
            return False
    return bool(pages)


def _bounded_title(value: str) -> str:
    title = " ".join(_clean_text(value).split())
    return title[:_TITLE_LIMIT]


def _exact_base_rows(base_markup) -> list:
    """Base keyboard rows as exact dicts/lists/strings.

    A lying dict/list/str subclass in the base markup crashed
    the build or smuggled values past _markup_json; a base
    button carrying our own ``mt5:page:`` route is a forged
    navigation button and never rides (web5c)."""
    from ..alerts.telegram import _markup_json
    if not isinstance(base_markup, dict) or not base_markup:
        return []
    try:
        exact = {}
        for key in dict.keys(base_markup):
            if not isinstance(key, str):
                return []
            name = str.__str__(key)
            if name in exact:
                return []   # duplicate-key twin (tg11c)
            exact[name] = dict.__getitem__(base_markup, key)
        if set(exact) - {"inline_keyboard"}:
            return []  # unknown top-level keys drop, as before
        raw_rows = exact.get("inline_keyboard")
        if not isinstance(raw_rows, list):
            return []
        rows = []
        for i in range(list.__len__(raw_rows)):
            raw_row = list.__getitem__(raw_rows, i)
            if not isinstance(raw_row, list):
                return []
            row = []
            for j in range(list.__len__(raw_row)):
                btn = list.__getitem__(raw_row, j)
                if not isinstance(btn, dict):
                    return []
                exact_btn = {}
                for k in dict.keys(btn):
                    if not isinstance(k, str):
                        return []
                    name = str.__str__(k)
                    if name in exact_btn:
                        return []   # duplicate-key twin
                    v = dict.__getitem__(btn, k)
                    exact_btn[name] = (
                        str.__str__(v) if isinstance(v, str) else v)
                callback = exact_btn.get("callback_data")
                if isinstance(callback, str) and callback.startswith(
                        _CALLBACK_PREFIX):
                    continue  # forged page route: never rides
                if isinstance(callback, str) and \
                        _secret16_text(callback):
                    continue  # secret dress never rides
                if isinstance(exact_btn.get("text"), str):
                    exact_btn["text"] = _scrub16(
                        exact_btn["text"], auth=False)
                row.append(exact_btn)
            if row:
                rows.append(row)
    except Exception:  # noqa: BLE001 — junk markup drops
        return []
    if not rows or _markup_json(
            {"inline_keyboard": rows}) is None:
        return []
    return rows


def _build_live_pages(text: str, *, command: str,
                     base_markup: dict | None = None,
                     ) -> list[LivePage] | None:
    """Build the live-page view for one command result.

    ``command`` is the full typed command line (``/status``,
    ``/assess all``) — page taps re-render it.  ``base_markup`` is
    the result's effective keyboard; its rows ride on every page.
    Returns ``None`` when no page view can be built (see the module
    docstring) — the caller falls back to the split send.
    """
    text = _exact_str(text)
    command = _exact_str(command)
    if text is None or command is None \
            or len(text) > _MAX_TEXT_CHARS:
        return None
    command = command.strip()
    if not _COMMAND_RE.fullmatch(command) or not text.strip() \
            or _clean_text(command) != command:
        return None
    # Base markup is validated + deep-copied (tg5c): junk rows
    # crashed the build, invalid buttons propagated to every
    # page (refusing every edit), and shared button dicts let a
    # mutation of one page rewrite the result/cached pages.
    # Invalid base markup drops — the pages still land.
    base_rows = _exact_base_rows(base_markup)
    sections = split_sections(text)
    if not sections:
        return None
    title = _bounded_title(
        sections[0].title or _first_line(sections[0].body))

    if len(sections) < 2:
        # Headerless text: no hub, no section buttons — paginate the
        # raw rendered parts with Prev/Next only.
        parts = render_messages(text)
        if len(parts) > _MAX_PAGES:
            return None
        pages: list[LivePage] = []
        for i, part in enumerate(parts):
            rows = [[dict(b) for b in r] for r in base_rows]
            row: list = []
            if i > 0:
                data = _page_callback(command, i - 1)
                if data is None:
                    return None
                row.append({"text": "‹ Prev", "callback_data": data})
            if i < len(parts) - 1:
                data = _page_callback(command, i + 1)
                if data is None:
                    return None
                row.append({"text": "Next ›", "callback_data": data})
            if row:
                rows.append(row)
            pages.append(LivePage(
                html=part, title=title or "page",
                reply_markup={"inline_keyboard": rows} if rows else None))
        return pages if _pages_valid(pages) else None

    # Hub grid bound (tg5c): base rows + section rows (2/row) +
    # Refresh must fit the markup limits, else Telegram refuses
    # the whole hub edit — fall back to the split send instead.
    _section_rows_needed = (len(sections) - 1 + 1) // 2
    if len(base_rows) + _section_rows_needed + 1 > 32:
        return None
    # Flat section pages: hub is page 0, section pages are 1..last.
    html_pages: list[tuple[str, str]] = []  # (html, nav title)
    first_page: dict[int, int] = {}
    for idx, sec in enumerate(sections[1:], start=1):
        first_page[idx] = len(html_pages) + 1  # +1 for the hub
        sec_text = sec.title
        if sec.body.strip():
            sec_text += "\n" + sec.body
        for part in render_messages(sec_text):
            html_pages.append((part, _bounded_title(sec.title)))
            if len(html_pages) >= _MAX_PAGES:
                return None
    last = len(html_pages)

    picks = HUB_PICKS.get(command.split()[0].lower())
    if picks:
        picked: list[str] = []
        for pick in picks:
            # Every matching twin contributes (tg11c: the
            # first clean Feed hid the dissenting Feed).
            for sec in sections[1:]:
                if pick.lower() in sec.title.lower():
                    picked.extend(_key_lines(sec.body))
        if not picked:
            # A pick set that matches nothing (e.g. "/status
            # details" inheriting the /status picks) must not blank
            # the hub — fall back to key lines per section.
            picked = [ln for sec in sections[1:]
                      for ln in _key_lines(sec.body)]
    else:
        # Dissent lines from unpicked sections still ride
        # the hub (tg11c: a Risk section's NOT TAKEN was
        # dropped to fit beside clean key lines).
        picked = [ln for sec in sections[1:]
                  for ln in _key_lines(sec.body)]
    # Dissent from ANY section rides the hub, picked or
    # not (tg11c).
    for sec in sections[1:]:
        for line in sec.body.split("\n"):
            if line.strip() and _is_dissent_line(line) \
                    and line not in picked:
                picked.append(line)
    hub_text = _fit_one_part(
        [title, ""] + [ln[:1024] for ln in picked] + [
            "",
            (f"📑 {len(sections) - 1} sections — tap one to read it "
             "in place."),
        ])
    if hub_text is None:
        return None
    # The hub is HTML like every other page (tg5c): it once
    # shipped as raw plain text into parse_mode=HTML edits, so a
    # ``<b>``/``&`` in a title or key line injected markup or
    # broke the edit outright.  Fresh sends strip tags back to
    # plain for the sender's re-render (see _send_live_page).
    _hub_parts = render_messages(hub_text)
    if len(_hub_parts) != 1:
        return None
    hub_html = _hub_parts[0]
    section_rows = _section_rows(command, sections, first_page)
    if section_rows is None:
        return None

    pages = []
    hub_rows = [[dict(b) for b in r] for r in base_rows]
    hub_rows += section_rows
    if not _has_refresh(hub_rows):
        data = _page_callback(command, 0)
        if data is None:
            return None
        hub_rows.append([{"text": "🔄 Refresh", "callback_data": data}])
    pages.append(LivePage(html=hub_html, title=title or "hub",
                          reply_markup={"inline_keyboard": hub_rows}))
    for n, (html, sec_title) in enumerate(html_pages, start=1):
        rows = [[dict(b) for b in r] for r in base_rows]
        nav = _nav_buttons(command, n, last)
        if nav is None:
            return None
        rows += nav
        pages.append(LivePage(
            html=html, title=sec_title or title or "page",
            reply_markup={"inline_keyboard": rows} if rows else None))
    return pages if _pages_valid(pages) else None


def _make_lp_restore():
    """Closure pin (web16c): poisoned HUB_PICKS / rebound
    dissent judges or render helpers cannot hide dissent
    from the hub or mint a clean page view."""
    _picks = {k: tuple(v) for k, v in HUB_PICKS.items()}
    _pinned = {
        name: globals()[name] for name in (
            "_is_dissent_line", "_is_claim_line", "_is_header",
            "_clean_text", "render_messages", "_COMMAND_RE",
            "_AUTH16", "_STEM16", "_SECRET16", "_VOCAB16",
            "_births16", "_word16", "_auth16_pairs",
            "_auth16_text", "_forged16_key", "_secret16_text",
            "_scrub16", "_dissent16_text", "_plain_dissent16",
            "_web17_bad", "_web18_bad",
            "_exact_base_rows", "_key_lines", "_fit_one_part",
            "_section_rows", "_nav_buttons", "_pages_valid",
            "split_sections", "_build_live_pages")}

    def _restore() -> None:
        HUB_PICKS.clear()
        HUB_PICKS.update(
            {k: tuple(v) for k, v in _picks.items()})
        for _name, _value in _pinned.items():
            if globals().get(_name) is not _value:
                globals()[_name] = _value

    return _restore


_restore_lp16 = _make_lp_restore()


def build_live_pages(text: str, *, command: str,
                     base_markup: dict | None = None,
                     ) -> list[LivePage] | None:
    """Build the live-page view (see _build_live_pages).

    Round16 dress (web16c): judges/picks are pinned and
    restored around the build, and dressed secrets are
    scrubbed line-wise before any page renders — the
    secret never rides hub or section, honest telemetry
    and dissent lines stand verbatim."""
    _restore_lp16()
    try:
        if isinstance(text, str):
            text = "\n".join(
                _scrub16(line, auth=False)
                for line in str.__str__(text).split("\n"))
        return _build_live_pages(
            text, command=command, base_markup=base_markup)
    finally:
        _restore_lp16()
