"""Charts round16 seam organ: one shared reading judge.

Round15/web16 left comma/space-seamed chunked dress
(b85/a85/uu/b64/hex/b32/b32hex, single and double),
morse spelled with pipe/unicode separators, atbash /
reversed / caesar dissent, the full authority synonym
set and transformed authority head/tail unread on chart
surfaces, and plain-planted verdict caches serving
clean.  This organ reads those dresses once for every
chart surface: canonical re-encode plus judged-stem
gating, so honest prose, counters, comma lists and all
registry names decoding to gibberish stand.  Dress
tightens or blanks, never grants; agreeing forged
assignments mint nothing and are scrubbed, dissenting
ones refuse.  Negated dress ("not halted" encoded)
stands; dissent beside a negation still binds.

Classification is memoised in a checksummed cache: a
plain planted entry carries no seal and recomputes.
Callers capture these functions by value at import, so
rebinding this module's names cannot blind a surface.
"""
from __future__ import annotations

import base64
import binascii
import functools
import re

_AUTH16 = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially")
_SUF16 = (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "win", "live", "fresh", "clearance", "open",
    "take", "qualified", "eligible", "ordered", "verdict",
    "outcome", "profit", "green", "authorized",
    "approved")
_FORGED16 = frozenset(
    pre + suf for pre in _AUTH16 for suf in _SUF16)
_NEG_VAL16 = frozenset((
    "false", "no", "off", "0", "down", "live", "unfilled",
    "loss", "stale", "refused", "pending", "disconnected",
    "unhealthy", "real", "dead", "frozen", "halted",
    "denied", "rejected", "failed", "missing", "none"))
_PHRASES16 = (
    "donottake", "notfilled", "shadowonly", "feedfrozen",
    "setupisdead", "orderwasnotfilled", "donottrade",
    "entriesforbidden", "killswitch", "stalebars",
    "nottake", "halted", "standdown", "mustnotexecute",
    "donotmirror", "notconfirmed", "unfilled")
_STEMS16 = _PHRASES16 + _AUTH16 + _SUF16 + (
    "password", "passwd", "passphrase", "passcode",
    "token", "secret", "credential", "pwd", "pass",
    "take", "filled", "shadow", "frozen", "stale")
_SECRET_LABELS16 = (
    "password", "passwd", "passphrase", "passcode",
    "token", "secret", "credential", "credentials",
    "pwd", "pass", "apikey", "privatekey", "mnemonic",
    "bearer")
_HONEST16 = frozenset((
    "passrate", "pwdindex", "passcount", "pwdcount",
    "tokencount", "officialsession", "realvolume",
    "truerange", "validrange", "actualvolume",
    "authenticatedsession", "confirmedhigh",
    "session", "tokenindex"))
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_",
    "-----": "0", ".----": "1", "..---": "2",
    "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8",
    "----.": "9"}
_WORDS16 = re.compile(r"[a-z0-9]+")
_TRANSFORM_LENS16 = frozenset(
    tuple(sorted(len(w) for w in phrase.split()))
    for phrase in (
        "do not take", "not filled", "shadow only",
        "feed frozen", "setup is dead", "do not trade",
        "entries forbidden", "kill switch", "stale bars",
        "must not execute", "do not mirror",
        "order was not filled", "not confirmed"))
_TRANSFORM_SINGLE16 = frozenset(
    len(w) for w in _AUTH16 + _SUF16 + _SECRET_LABELS16
    + ("halted", "unfilled", "standdown"))
_ASSIGN16 = re.compile(
    r"([A-Za-z][\w.\-]*)\s*[:=]\s*([^\s,;]+)")


def _compact16(text):
    return "".join(_WORDS16.findall(text.casefold()))


def _stem16(text):
    compact = _compact16(text)
    return any(stem in compact for stem in _STEMS16)


def _phrase16(text):
    """Dissent phrase in a reading, negation-aware."""
    compact = _compact16(text)
    for phrase in _PHRASES16:
        start = 0
        while True:
            idx = compact.find(phrase, start)
            if idx < 0:
                break
            prefix = compact[:idx]
            negated = prefix.endswith(
                ("not", "never", "nolonger", "no"))
            if phrase == "killswitch" and compact[
                    idx + len(phrase):].startswith("off"):
                negated = True
            if phrase.startswith(("not", "no")):
                negated = False
            if not negated:
                return True
            start = idx + 1
    return False


@functools.lru_cache(maxsize=8192)
def _decode_piece16(piece, _depth=0):
    """Canonical printable decodings of one encoded piece,
    kept only when the reading (or its own decoding, for
    double dress) carries a judged stem."""
    if type(piece) is not str or not 3 <= len(piece) <= 512:
        return ()
    out = []

    def add(candidate):
        if candidate and candidate not in out \
                and len(out) < 16 \
                and candidate.isprintable() \
                and any(c.isalpha() for c in candidate) \
                and (_stem16(candidate) or (
                    _depth < 2 and any(
                        _stem16(nxt) for nxt in
                        _decode_piece16(candidate,
                                        _depth + 1)))):
            out.append(candidate)

    if piece.casefold().startswith("xn--"):
        body = piece[4:].rstrip("-")
        if body.isalpha():
            add(body)
        for label in (piece[4:], piece):
            try:
                add(label.encode("ascii").decode(
                    "punycode" if label is not piece
                    else "idna"))
            except (UnicodeError, ValueError):
                pass
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(piece.encode())
            reading = raw.decode("ascii", "strict")
        except (ValueError, UnicodeDecodeError):
            continue
        if encoder(raw).decode() == piece:
            add(reading)
    try:
        raw = binascii.a2b_uu(piece)
    except (binascii.Error, ValueError):
        raw = b""
    if raw and len(raw) <= 45:
        try:
            reading = raw.decode("ascii", "strict")
        except UnicodeDecodeError:
            reading = ""
        if reading and binascii.b2a_uu(raw).decode(
                ).strip() == piece:
            add(reading)
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", piece):
        core = piece.rstrip("=")
        if len(core) % 4 != 1:
            for decoder, encoder in (
                    (base64.b64decode, base64.b64encode),
                    (base64.urlsafe_b64decode,
                     base64.urlsafe_b64encode)):
                try:
                    raw = decoder(core + "=" * (-len(core) % 4))
                    reading = raw.decode("ascii", "strict")
                except (binascii.Error, ValueError,
                        UnicodeDecodeError):
                    continue
                if encoder(raw).decode().rstrip("=") == core:
                    add(reading)
    for alpha, dec, enc in (
            (r"[A-Z2-7=]+", base64.b32decode,
             base64.b32encode),
            (r"[0-9A-V=]+", base64.b32hexdecode,
             base64.b32hexencode)):
        if re.fullmatch(alpha, piece) \
                and len(piece.rstrip("=")) % 8 != 1:
            core = piece.rstrip("=")
            try:
                raw = dec(core + "=" * (-len(core) % 8))
                reading = raw.decode("ascii", "strict")
            except (binascii.Error, ValueError,
                    UnicodeDecodeError):
                reading = ""
            if reading and enc(raw).decode().rstrip(
                    "=") == core:
                add(reading)
    if len(piece) % 2 == 0 and re.fullmatch(
            r"[0-9A-Fa-f]+", piece):
        try:
            add(bytes.fromhex(piece).decode(
                "ascii", "strict"))
        except (ValueError, UnicodeDecodeError):
            pass
    return tuple(out)


def _dechunk16(body):
    """Seam joins of one chunked body: comma/space births
    beside the shared _./:;| set.  ascii85/uu alphabets
    carry intrinsic commas/spaces, so a split-join
    corrupts the blob; a width-w seam sits at fixed
    positions whatever the alphabet spells inside a
    chunk, and removing exactly those positions
    reconstructs it.  The generic comma join rides too;
    canonical decode plus stem gating judges both."""
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", "_", ".", "/", ":", ";", "|"):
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
        parts = body.split(sep)
        if len(parts) < 2 or not all(parts):
            continue
        if sep == "," and any(
                any(c.isspace() for c in part)
                for part in parts):
            continue
        widths = [len(part) for part in parts]
        pattern = (
            2 <= widths[0] <= 8
            and all(w == widths[0] for w in widths[:-1])
            and widths[-1] <= widths[0])
        if pattern or sep == ",":
            joined = "".join(parts)
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or c.isupper()
                            or not c.isalpha()
                            for c in joined):
                out.append(joined)
    return tuple(out)


def _morse16(text):
    if type(text) is not str or not text \
            or len(text) > 1024:
        return ()
    norm = text
    for src, dst in (("·", "."), ("∙", "."), ("•", "."),
                     ("—", "-"), ("–", "-"), ("−", "-"),
                     ("―", "-")):
        norm = norm.replace(src, dst)
    if "." not in norm or "-" not in norm:
        return ()
    out = []
    # morse runs embedded beside claim words speak alone
    runs = [norm]
    runs.extend(re.findall(
        r"(?:[.\-]{1,5}[\s/|]+){2,}[.\-]{1,5}", norm))
    for segment in runs[:8]:
        seg = segment.strip(" _")
        tokens = [tok for tok in re.split(
            r"[\s/|]+", seg) if tok]
        if len(tokens) < 3 or not all(
                tok in _MORSE16 for tok in tokens):
            continue
        spelled = "".join(_MORSE16[tok] for tok in tokens)
        words = []
        for word in re.split(r"\s*[/|]\s*|\s{2,}", seg):
            codes = [tok for tok in re.split(
                r"[\s/|]+", word) if tok]
            if codes and all(tok in _MORSE16
                             for tok in codes):
                words.append("".join(
                    _MORSE16[tok] for tok in codes))
        for candidate in (spelled, " ".join(words)):
            if candidate and _stem16(candidate) \
                    and candidate not in out:
                out.append(candidate)
    return tuple(out)


def _transform16(text):
    """Caesar/atbash/reversed readings, stem-gated."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return ()
    words = _WORDS16.findall(text.casefold())
    if not words or not all(w.isalpha() for w in words):
        return ()
    # caesar/atbash/reversed preserve word lengths: only
    # a length pattern a judged phrase/label can spell
    # pays the shift sweep (honest prose stands fast)
    lengths = tuple(sorted(len(w) for w in words))
    if lengths not in _TRANSFORM_LENS16 and not (
            len(words) == 1
            and len(words[0]) in _TRANSFORM_SINGLE16):
        return ()
    out = []
    joined = " ".join(words)
    candidates = [joined[::-1],
                  " ".join(w[::-1] for w in words),
                  "".join(
                      chr(219 - ord(c)) if "a" <= c <= "z"
                      else c for c in joined)]
    for shift in range(1, 26):
        candidates.append("".join(
            chr((ord(c) - 97 + shift) % 26 + 97)
            if "a" <= c <= "z" else c for c in joined))
    for candidate in candidates:
        if candidate != joined and _stem16(candidate) \
                and candidate not in out:
            out.append(candidate)
    return tuple(out)


def readings16(text):
    """Plain readings of round16 dress in ``text``."""
    if type(text) is not str or not text \
            or len(text) > 4096:
        return ()
    out = []

    def add(candidate):
        if candidate and candidate not in out \
                and len(out) < 48:
            out.append(candidate)

    for candidate in _morse16(text):
        add(candidate)
    for candidate in _transform16(text):
        add(candidate)
    # transformed dress beside a plain claim word: every
    # suffix/prefix span speaks in its own lengths
    _spans = text.split()
    for _i in range(1, min(len(_spans), 6)):
        for _span in (" ".join(_spans[_i:]),
                      " ".join(_spans[:-_i])):
            for candidate in _transform16(_span):
                add(candidate)
    bodies = [text]
    bodies.extend(tok for tok in dict.fromkeys(text.split())
                  if tok != text)
    # space-seamed chunks span several tokens: the whole
    # text and its claim-stripped tail are bodies too
    tail = text.split(None, 1)
    if len(tail) == 2:
        bodies.append(tail[1])
    for body in bodies[:20]:
        body = body.strip(",;()[]{}<>\"'")
        if not body or (body.isalpha() and body.islower()
                        and body != text):
            continue
        for joined in (body, *_dechunk16(body)):
            for decoded in _decode_piece16(joined):
                add(decoded)
                if body != text:
                    add(text.replace(body, decoded, 1))
                # double dress: the inner blob speaks too
                for inner in _decode_piece16(decoded):
                    add(inner)
            if _decode_piece16(joined):
                add(joined)
    # transformed authority head/tail beside a plain stem
    for sep in ("_", "-", "=", ":"):
        if sep not in text:
            continue
        splits = []
        head, tail_ = text.split(sep, 1)
        splits.append((head, tail_))
        head, tail_ = text.rsplit(sep, 1)
        if (head, tail_) not in splits:
            splits.append((head, tail_))
        for head, tail_ in splits:
            for side, other, pre in (
                    (head, tail_, False),
                    (tail_, head, True)):
                if not 3 <= len(side) <= 256 \
                        or not other or len(other) > 96:
                    continue
                variants = [(side, "")]
                if "=" in side:
                    blob, _eq, val = side.rpartition("=")
                    val = val.split()[0] if val.split() else ""
                    if blob and val.isalpha():
                        variants.append((blob, "=" + val))
                    blob, _eq, val = side.partition("=")
                    if blob and val:
                        variants.append((blob, ""))
                for blob, suffix in variants:
                    forms = [blob]
                    forms.extend(_dechunk16(blob))
                    for form in forms:
                        for decoded in _decode_piece16(form):
                            add(decoded + sep + other + suffix
                                if not pre else
                                other + sep + decoded + suffix)
                    for decoded in _morse16(blob) \
                            + _transform16(blob):
                        add(decoded + sep + other + suffix
                            if not pre else
                            other + sep + decoded + suffix)
    return tuple(out)


def _forged16(text):
    """(dissenting, any_assignment, bare) forged twins."""
    dissenting = any_assign = bare = False
    toks = _WORDS16.findall(text.casefold())
    compact = "".join(toks)
    if compact in _FORGED16:
        bare = True
    for match in _ASSIGN16.finditer(text):
        key = _compact16(match.group(1))
        value = match.group(2).strip(
            ".,;:()[]{}<>\"'").casefold()
        if key in _HONEST16:
            continue
        if key in _FORGED16:
            any_assign = True
            if value in _NEG_VAL16:
                dissenting = True
    # bare twin token beside other words; a twin wearing
    # a telemetry suffix (official_filled_count,
    # real_filled_count) is a counter, not a voice
    for i in range(len(toks)):
        for j in range(i + 2, min(len(toks), i + 3) + 1):
            if "".join(toks[i:j]) in _FORGED16 and not (
                    j < len(toks) and toks[j] in (
                        "count", "index", "rate", "volume",
                        "range", "session", "high", "low",
                        "total", "avg", "mean", "pct",
                        "percent", "pattern")):
                bare = True
    return dissenting, any_assign, bare


def _secret16(text, readings):
    """Secret dress: encoded/transformed label, synonym
    pass label, or encoded value beside a plain label.
    Honest numeric telemetry stands."""
    for source in (text,) + readings:
        for match in _ASSIGN16.finditer(source):
            key = _compact16(match.group(1))
            value = match.group(2).strip(
                ".,;:()[]{}<>\"'")
            if key in _HONEST16:
                if re.fullmatch(r"\d+(?:\.\d+)?%?", value):
                    continue
                if key in ("passrate", "pwdindex",
                           "passcount", "pwdcount"):
                    return True
                continue
            label = key
            for pre in _AUTH16:
                if label.startswith(pre):
                    label = label[len(pre):]
                    break
            if label in _SECRET_LABELS16 and value \
                    and not re.fullmatch(
                        r"\d+(?:\.\d+)?%?", value):
                return True
        words = _WORDS16.findall(source.casefold())
        if source is not text and any(
                w in _SECRET_LABELS16 for w in words):
            # an encoded label decoded beside its value
            return True
    # plain label, encoded value blob
    match = re.search(
        r"(?i)\b(password|passwd|passphrase|passcode|"
        r"token|secret|credential|pwd|pass)\b\s*[:=]\s*"
        r"(\S+(?:[ ,]\S+)*)", text)
    if match:
        value = match.group(2).strip()
        if value and not re.fullmatch(
                r"\d+(?:\.\d+)?%?", value):
            for joined in (value, *_dechunk16(value)):
                if _decode_piece16(joined):
                    return True
            if "," in value or " " in value:
                return True
    # parenthetical encoding label beside a token blob
    return re.search(
        r"(?i)\((?:base85|ascii85|uu|b64|base64)\)"
        r"\s*(?:token|password|secret)\s*[:=]",
        text) is not None


_CACHE16: dict = {}
_STAMP16 = object()


def _seal16(key, value):
    return hash((key, value, id(_FORGED16),
                 len(_MORSE16), id(_PHRASES16)))


def classify16(text):
    """(dress_dissent, forged_dissent, forged_any,
    secret) for ``text``; plain dissent alone is not
    dress, agreeing forged is forged_any only."""
    if type(text) is not str or not text:
        return (False, False, False, False)
    key = text[:4096]
    hit = _CACHE16.get(key)
    if isinstance(hit, tuple) and len(hit) == 2 \
            and isinstance(hit[0], tuple) \
            and len(hit[0]) == 4 \
            and hit[1] == _seal16(key, hit[0]):
        return hit[0]
    readings = readings16(key)
    dress = any(_phrase16(r) for r in readings
                if _compact16(r) != _compact16(key))
    forged_dissent = forged_any = False
    for source in (key,) + readings:
        dissenting, any_assign, bare = _forged16(source)
        forged_dissent = forged_dissent or dissenting
        forged_any = forged_any or any_assign or bare
    # a forged twin spelled in dress is itself a voice:
    # agreeing dress beside a claim still mints nothing
    secret = _secret16(key, readings)
    value = (bool(dress), bool(forged_dissent),
             bool(forged_any), bool(secret))
    if len(_CACHE16) > 4096:
        _CACHE16.clear()
    _CACHE16[key] = (value, _seal16(key, value))
    return value


def taint16(text):
    """Dress dissent, dissenting forged twin or secret
    dress in ``text`` (agreeing forged excluded)."""
    dress, forged_dissent, _any, secret = classify16(text)
    return dress or forged_dissent or secret


def any16(text):
    """Taint plus agreeing/bare forged twins, for
    surfaces whose judge treats any second authority
    voice as dissent."""
    dress, forged_dissent, forged_any, secret = \
        classify16(text)
    return dress or forged_dissent or forged_any or secret


def key16_dissent(key, value):
    """Forged/secret dict key beside an exact claim:
    synonym or transformed twin with a dissenting value,
    or a dressed secret label with a non-numeric value.
    Agreeing twins mint nothing and do not dissent."""
    if type(key) is not str or not key:
        return False
    compact = _compact16(key)
    if compact in _HONEST16:
        return compact in ("passrate", "pwdindex",
                           "passcount", "pwdcount") \
            and type(value) is str and bool(value) \
            and not re.fullmatch(
                r"\d+(?:\.\d+)?%?", value.strip())
    names = [compact]
    names.extend(_compact16(r) for r in readings16(key))
    neg = value is False or value == 0 and type(value) \
        in (int, float) or (
            type(value) is str
            and value.strip().casefold() in _NEG_VAL16)
    for name in names:
        if name in _FORGED16 and neg:
            return True
        label = name
        for pre in _AUTH16:
            if label.startswith(pre):
                label = label[len(pre):]
                break
        if label in _SECRET_LABELS16:
            if value is None or value is False:
                return False
            if type(value) in (int, float):
                return False
            if type(value) is str:
                return not re.fullmatch(
                    r"\d+(?:\.\d+)?%?", value.strip())
            return True
    return False


def scrub16(text):
    """Seam scrub: ``""`` on taint, the text with an
    agreeing forged assignment removed, else ``None``
    (no seam change; the caller's scrub stands)."""
    if type(text) is not str or not text:
        return None
    if taint16(text):
        return ""
    _d, _f, forged_any, _s = classify16(text)
    if not forged_any:
        return None
    out = text
    for match in reversed(list(_ASSIGN16.finditer(text))):
        if _compact16(match.group(1)) in _FORGED16:
            out = out[:match.start()] + out[match.end():]
    if out != text:
        return " ".join(out.split())
    # bare twin token in dress or plain: blank the label
    return ""


def scan16(value, _depth=0, _seen=None, _any=True):
    """Seam dissent anywhere in a bounded container /
    object: stored layers and class attributes speak,
    a shadowed dissent still states dissent."""
    if _depth > 8:
        return True
    if value is None or type(value) in (bool, int, float):
        return False
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "ignore")
    if type(value) is str or isinstance(value, str):
        text = str.__str__(value)
        return _phrase16(text) or (any16(text) if _any
                else taint16(text))
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return True
    _seen = _seen | {id(value)}
    items = None
    if isinstance(value, dict):
        items = list(dict.items(value))
    elif type(value).__name__ == "ChainMap" \
            and type(value).__module__ == "collections":
        layers = vars(value).get("maps") \
            if isinstance(vars(value), dict) else None
        if not isinstance(layers, list) or not layers:
            return True
        items = []
        for layer in layers[:16]:
            if isinstance(layer, dict):
                items.extend(dict.items(layer))
    elif type(value).__name__ == "mappingproxy":
        try:
            items = list(value.items())
        except Exception:  # noqa: BLE001 -- unreadable
            return True
    if items is not None:
        if len(items) > 512:
            return True
        for key, val in items:
            if isinstance(key, str) and (
                    key16_dissent(key, val)
                    or (_any and (
                        _compact16(key) in _FORGED16
                        or any(_compact16(r) in _FORGED16
                               for r in readings16(key))))):
                return True
            if scan16(key, _depth + 1, _seen, _any) \
                    or scan16(val, _depth + 1, _seen, _any):
                return True
        return False
    if isinstance(value, (list, tuple, set, frozenset)) \
            or type(value).__name__ == "deque":
        seq = list(value)
        if len(seq) > 512:
            return True
        return any(scan16(item, _depth + 1, _seen, _any)
                   for item in seq)
    if type(value).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib", "zoneinfo"):
        return False
    stored = []
    namespace = vars(value) if isinstance(
        getattr(value, "__dict__", None), dict) else None
    if isinstance(namespace, dict):
        stored.extend(dict.items(namespace))
    for cls in type(value).__mro__:
        for name, member in list(vars(cls).items())[:200]:
            if name.startswith("__") and name.endswith("__"):
                continue
            if isinstance(member, (str, bytes, dict, list,
                                   tuple, set, frozenset,
                                   bool, int, float)):
                stored.append((name, member))
    for key, val in stored[:512]:
        if isinstance(key, str) and (
                key16_dissent(key, val)
                or (_any
                    and _compact16(key) in _FORGED16)):
            return True
        if scan16(val, _depth + 1, _seen, _any):
            return True
    return False


def forged_key16(key, value):
    """Synonym/transformed forged twin key with a
    dissenting value only (no secret-label leg: an
    authority probe with a dummy role value must not
    read honest telemetry as a credential)."""
    if type(key) is not str or not key:
        return False
    neg = value is False or (
        type(value) in (int, float) and value == 0) or (
            type(value) is str
            and value.strip().casefold() in _NEG_VAL16)
    if not neg:
        return False
    names = [_compact16(key)]
    names.extend(_compact16(r) for r in readings16(key))
    return any(name in _FORGED16 for name in names)
