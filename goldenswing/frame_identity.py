"""Content identity for frame caches (cache-identity lane
2026-12-13).

The recycling class: a cache keyed by ``id(df)`` serves a dead
frame's data to a new frame that recycled the id; a cache keyed
by a weak fingerprint (length + last stamp / edge prices) serves
one frame's data to a different frame that shares the edges —
same length and last bar, different interior (a revised forming
bar, corrected history, another symbol on the same clock).  Both
shapes shipped live (OB frame cache, scan-states, market-states,
unregistered reads, census, FrameAtr).

The seam: a cache key is a content hash of exactly what the
cached value was computed from — index, column names/dtypes and
values.  A hit is then exact by construction: any bar revised,
appended or swapped changes the key.  Unhashable input returns
None and the caller must not cache (compute fresh), never a
shared fallback key.

Hashing is O(n) vectorized bytes — milliseconds on live-sized
frames, against featurization/prep costs orders larger.  Where a
per-bar caller needs O(1) (FrameAtr), identity with a strong
reference is the fast path and this hash is the identity-miss
path; never id() alone.
"""
from __future__ import annotations

import base64
import codecs
import hashlib
import html
import quopri
import re
import unicodedata
import urllib.parse

import numpy as np
import pandas as pd

# Identity-name folding (data14c): a column/key spelled with
# Cyrillic/Greek confusables, invisible format chars, or an
# encoded (hex/base64/rot13/reversed) spelling of a bar, claim
# or secret name is that name wearing dress — beside the honest
# spelling it is a second dissenting voice, never metadata.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w", "\u00e0": "a", "\u00e1": "a",
    "\u00e8": "e", "\u00e9": "e", "\u00ec": "i", "\u00ed": "i",
    "\u00f2": "o", "\u00f3": "o", "\u00f9": "u", "\u00fa": "u",
}

#: Bar-column identity vocabulary: synonyms fold to the bar
#: they claim, so "adjclose"/"last" beside "close" is one
#: identity spoken twice.
BAR_IDENTITY = {
    "open": "open", "o": "open", "opens": "open",
    "openprice": "open", "firstprice": "open",
    "high": "high", "h": "high", "highprice": "high",
    "low": "low", "l": "low", "lowprice": "low",
    "close": "close", "c": "close", "closes": "close",
    "closeprice": "close", "adjclose": "close",
    "adjustedclose": "close", "last": "close",
    "lastprice": "close", "price": "close",
    "volume": "volume", "v": "volume", "vol": "volume",
}

#: Secret-bearing column names (exact folded identity only:
#: honest token_count / fencing_token / session_name are not
#: secrets and survive).
SECRET_IDENTITY = frozenset({
    "token", "secret", "apikey", "apisecret", "password",
    "passwd", "privatekey", "credential", "credentials",
    "auth", "authorization", "cookie", "sessiontoken",
    "accesstoken", "refreshtoken", "seedphrase", "mnemonic",
    "bearertoken", "clientsecret",
    # perf24a synonyms: these minted cache keys beside honest
    # bars (secret column cached under a content key).
    "secretkey", "apitoken", "authtoken", "sessionid", "pwd",
    "passphrase", "seed", "passwordhash", "setcookie",
})

#: Identity-claim column names judged wherever they appear.
CLAIM_IDENTITY = frozenset({
    "symbol", "instrument", "ticker", "currency", "units",
    "unit", "timezone", "tz",
})


def fold_identity_name(name) -> str:
    """Confusable/invisible/separator-folded plain name."""
    if type(name) is not str:
        return ""
    text = unicodedata.normalize("NFKC", name)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Cf")
    text = "".join(_CONFUSABLES.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text
                   if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", text.casefold())


_MORSE = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z",
    ".----": "1", "..---": "2", "...--": "3", "....-": "4",
    ".....": "5", "-....": "6", "--...": "7", "---..": "8",
    "----.": "9", "-----": "0"}


def _decoded_folded(name: str) -> list:
    """Every bounded decoding of an identity name (perf24a:
    morse/binary/base85/a85/rot47/caesar/UTF-7/punycode/
    entity/base32/spaced/url/qp twins minted cache keys)."""
    out = []
    raw = name.strip()
    if not raw or len(raw) > 512:
        return out
    cands = [raw[::-1]]

    def add(value):
        if isinstance(value, bytes):
            try:
                value = value.decode("ascii")
            except UnicodeDecodeError:
                return
        if isinstance(value, str) and value:
            cands.append(value)
            # Punycode dress decodes to word+accent (closeü);
            # the ASCII skeleton is the claimed identity.
            ascii_only = "".join(
                c for c in value if ord(c) < 128)
            if ascii_only and ascii_only != value:
                cands.append(ascii_only)

    if raw.isalpha():
        add(codecs.decode(raw, "rot_13"))
    if raw.isalnum() and any(c.isalpha() for c in raw):
        # Caesar: any shift spelling of a vocab word counts.
        for shift in range(1, 26):
            add("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if c.islower() else
                chr((ord(c) - 65 + shift) % 26 + 65)
                if c.isupper() else c for c in raw))
    # Rot47 (printable ASCII rotation).
    add("".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c for c in raw))
    compact = re.sub(r"\s+", "", raw)
    if re.fullmatch(r"[0-9a-fA-F]{4,}", compact) \
            and len(compact) % 2 == 0:
        try:
            add(bytes.fromhex(compact))
        except ValueError:
            pass
    if re.fullmatch(r"(?:[01]{8} )+[01]{8}", raw):
        try:
            add(bytes(int(c, 2) for c in raw.split()))
        except ValueError:
            pass
    if re.fullmatch(r"(?:[.-]{1,5} )+[.-]{1,5}", raw):
        letters = [_MORSE.get(c) for c in raw.split()]
        if all(letters):
            add("".join(letters))
    if re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact) \
            and len(compact) >= 4:
        try:
            add(base64.b64decode(
                compact + "=" * (-len(compact) % 4),
                validate=False))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Z2-7]+={0,6}", compact) \
            and len(compact) >= 8:
        try:
            add(base64.b32decode(
                compact + "=" * (-len(compact) % 8)))
        except (ValueError, UnicodeDecodeError):
            pass
    if 3 <= len(compact) <= 128:
        for decoder, pad in ((base64.b85decode, "s"),
                             (base64.a85decode, "u")):
            try:
                add(decoder(compact.encode()))
            except (ValueError, UnicodeDecodeError):
                # Short encodings (h1 -> 3 chars) need the
                # canonical pad char to decode at all.
                try:
                    add(decoder((compact + pad * (
                        -len(compact) % 5)).encode()))
                except (ValueError, UnicodeDecodeError):
                    pass
    if "&#" in raw:
        add(html.unescape(raw))
    if "%" in raw:
        add(urllib.parse.unquote(raw))
    if "=" in raw:
        try:
            add(quopri.decodestring(raw.encode()))
        except (ValueError, UnicodeDecodeError):
            pass
    if raw.startswith("+") and raw.endswith("-") \
            and len(raw) > 2:
        try:
            body = raw[1:-1]
            add(base64.b64decode(
                body + "=" * (-len(body) % 4)).decode(
                    "utf-16-be"))
        except (ValueError, UnicodeDecodeError):
            pass
    if "xn--" in raw.casefold():
        try:
            add(raw.encode("ascii").decode("idna"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in cands:
        folded = fold_identity_name(cand)
        if folded and folded not in out:
            out.append(folded)
    return out

def canonical_identity_name(name, vocab):
    """The vocab identity ``name`` claims — plain, confusable,
    invisible or encoded spelling — or None.  ``vocab`` maps
    folded spellings to canonical names (or is a set)."""
    if type(name) is not str:
        return None
    mapping = vocab if isinstance(vocab, dict) else {
        v: v for v in vocab}
    folded = fold_identity_name(name)
    if folded in mapping:
        return mapping[folded]
    for cand in _decoded_folded(name):
        if cand in mapping:
            return mapping[cand]
    return None


_PLAIN_ELEMENT_TYPES = (str, int, float, bool, type(None),
                        type(pd.NA), type(pd.NaT))


def plain_object_elements(values) -> bool:
    """Object-dtype elements are exact plain scalars: an evil
    element whose __hash__/__eq__ callback mutates the frame
    mid-hash (or mid-copy) must never be hashed or copied —
    the key would describe content the frame never held at
    entry and poison a cache (data14c)."""
    try:
        return all(type(v) in _PLAIN_ELEMENT_TYPES
                   for v in values)
    except Exception:  # noqa: BLE001 - unreadable: not plain
        return False


def _update(h, label: str, data) -> None:
    # perf16: data may be a memoryview over a numpy array —
    # hashlib reads the buffer in place, so the digest is
    # byte-identical to the old .tobytes() construction while
    # skipping a full copy of every column per hash.
    size = data.nbytes if isinstance(data, memoryview) else len(data)
    # perf17b: one header update instead of two; the byte
    # stream (and therefore the digest) is unchanged.
    h.update(label.encode("utf-8") + size.to_bytes(8, "little"))
    h.update(data)


def _buf(arr):
    arr = np.asarray(arr)
    if not arr.flags["C_CONTIGUOUS"]:
        arr = np.ascontiguousarray(arr)
    return memoryview(arr)


def _series_bytes(series: pd.Series):
    dtype = series.dtype
    # perf17b exact-plain fast paths (digest byte-identical,
    # pinned against the reference construction): plain numpy
    # numeric/bool/complex columns hash their raw buffer, an
    # ns clock hashes its asi8 directly — no DatetimeIndex
    # rebuild per column per close.  Anything else (extension
    # dtypes, non-ns resolutions, object/text) falls through
    # to the original construction below.
    if isinstance(dtype, np.dtype):
        if dtype.kind in "fiubc":
            return _buf(series.to_numpy())
        if dtype == np.dtype("datetime64[ns]"):
            return _buf(series.to_numpy().view(np.int64))
    elif isinstance(dtype, pd.DatetimeTZDtype) \
            and getattr(dtype, "unit", None) == "ns":
        return _buf(series.array.asi8)
    if isinstance(dtype, pd.DatetimeTZDtype) or \
            pd.api.types.is_datetime64_any_dtype(dtype):
        return _buf(pd.DatetimeIndex(series).as_unit("ns").asi8)
    if isinstance(dtype, np.dtype) and (
            pd.api.types.is_numeric_dtype(dtype)
            or pd.api.types.is_bool_dtype(dtype)):
        return _buf(series.to_numpy())
    # Extension dtypes (Int64/Float64/boolean) land here:
    # their to_numpy() is an object array, and hashing its
    # buffer hashed pointers — a different digest every
    # call.  hash_pandas_object is the deterministic
    # content hash (cache keys for such frames were never
    # stable enough to persist).
    return _buf(pd.util.hash_pandas_object(
        series, index=False).to_numpy())


# perf16: a RangeIndex's hash_pandas_object bytes are a pure
# function of (start, stop, step) — normed live frames all carry
# one, and re-hashing 10k range values per earner per close was
# pure repeat.  Cache the exact bytes (digest unchanged),
# bounded so memory stays flat.
_RANGE_HASH_CACHE: dict = {}
_RANGE_HASH_CACHE_MAX = 8
_RANGE_HASH_MAX_LEN = 100_000


def _index_bytes(index):
    if isinstance(index, pd.DatetimeIndex):
        if getattr(index.dtype, "unit", None) == "ns" \
                or index.dtype == np.dtype("datetime64[ns]"):
            return _buf(index.asi8)
        return _buf(index.as_unit("ns").asi8)
    if type(index) is pd.RangeIndex \
            and len(index) <= _RANGE_HASH_MAX_LEN:
        key = (index.start, index.stop, index.step)
        entry = _RANGE_HASH_CACHE.get(key)
        # perf24a: entries carry a key-bound checksum — a
        # callback copying another range's entry (or planting
        # raw bytes) fails validation and recomputes.
        hit = None
        if type(entry) is tuple and len(entry) == 2 \
                and type(entry[0]) is bytes \
                and len(entry[0]) == len(index) * 8 \
                and entry[1] == hashlib.blake2b(
                    entry[0] + repr(key).encode(),
                    digest_size=16).digest():
            hit = entry[0]
        if hit is None:
            hit = pd.util.hash_pandas_object(
                index).to_numpy().tobytes()
            if len(_RANGE_HASH_CACHE) >= _RANGE_HASH_CACHE_MAX:
                _RANGE_HASH_CACHE.pop(
                    next(iter(_RANGE_HASH_CACHE)))
            _RANGE_HASH_CACHE[key] = (hit, hashlib.blake2b(
                hit + repr(key).encode(),
                digest_size=16).digest())
        return hit
    return _buf(pd.util.hash_pandas_object(index).to_numpy())


def frame_content_key(frame, columns=None) -> str | None:
    """Exact content hash of a frame (index + selected columns),
    or None when the frame cannot be hashed — the caller then
    computes fresh and caches nothing."""
    try:
        # Exact types only (data11a): a DataFrame/Index
        # subclass whose getters claim honest content over
        # stored junk (or flip between check and read) must
        # not mint the honest frame's cache key — no key,
        # compute fresh.  Lying column labels likewise.
        if type(frame) is not pd.DataFrame \
                or type(frame.columns) is not pd.Index \
                or type(frame.index) not in (
                    pd.Index, pd.DatetimeIndex, pd.RangeIndex,
                    pd.MultiIndex):
            return None
        if any(type(c) not in (str, int)
               for c in frame.columns):
            return None
        # Respelled-duplicate / secret columns (data14c):
        # "close" beside "Close", a confusable or encoded
        # twin, is one identity
        # spoken twice with possibly two values — ambiguous
        # tape mints no cache key.  A secret-bearing column is
        # never cached under a content key either.  Honest
        # capitalized-only frames mint normally.
        labels = list(frame.columns)
        bar_seen = {}
        claim_seen = {}
        for col in labels:
            if canonical_identity_name(col, SECRET_IDENTITY):
                return None
            bar = canonical_identity_name(col, BAR_IDENTITY)
            if bar is not None:
                # Exact duplicate labels hash positionally
                # (perf17b digest pin); a respelled twin is a
                # second voice under a different name.
                if bar in bar_seen and bar_seen[bar] != col:
                    return None
                bar_seen[bar] = col
            # perf24a claim twins: symbol beside ticker (or an
            # encoded claim spelling) is one identity spoken
            # twice with possibly two values — no key.
            claim = canonical_identity_name(
                col, CLAIM_IDENTITY)
            if claim is not None:
                if claim_seen and col not in claim_seen.values():
                    return None
                claim_seen[claim] = col
        # perf24a attrs are content: secret/dissent attrs void
        # the key, honest attrs hash into it (below).
        attrs = frame.attrs
        if type(attrs) is not dict:
            return None
        for akey in attrs:
            if canonical_identity_name(akey, SECRET_IDENTITY):
                return None
        # Evil object elements mutate mid-hash (data14c).
        index = frame.index
        if isinstance(index, pd.MultiIndex):
            levels = [index.get_level_values(i)
                      for i in range(index.nlevels)]
        else:
            levels = [index]
        for level in levels:
            if level.dtype.kind == "O" and not \
                    plain_object_elements(level.tolist()):
                return None
        for pos, dtype in enumerate(frame.dtypes):
            if dtype.kind == "O" and not plain_object_elements(
                    frame.iloc[:, pos].tolist()):
                return None
        if frame.index.name is not None \
                and type(frame.index.name) not in (str, int):
            return None
        if frame.columns.name is not None \
                and type(frame.columns.name) not in (str, int):
            return None
        if columns is None:
            wanted = None
        else:
            cols = list(columns)
            if any(type(c) not in (str, int) for c in cols):
                return None
            wanted = set(cols)
        # perf24a evil tz: str(tz) is a callback that renamed
        # columns mid-hash after the secret check.  Only known
        # tz implementations may mint; anything else computes
        # fresh.  Column/shape snapshot rechecked post-hash.
        _tz = getattr(frame.index, "tz", None)
        if _tz is not None and type(_tz).__module__ not in (
                "datetime", "zoneinfo", "pytz", "dateutil.tz",
                "dateutil.tz.tz", "pandas._libs.tslibs.timezones"):
            return None
        _snap_labels = list(frame.columns)
        _snap_shape = frame.shape
        _snap_dtypes = [str(d) for d in frame.dtypes]
        h = hashlib.blake2b(digest_size=16)
        _update(h, "shape", repr(frame.shape).encode("utf-8"))
        index = frame.index
        _update(h, "index-type", type(index).__name__.encode("utf-8"))
        _update(h, "index-tz",
                str(getattr(index, "tz", None)).encode("utf-8"))
        _update(h, "index-names",
                repr(list(getattr(index, "names", []))).encode(
                    "utf-8"))
        if attrs:
            plain_attrs = []
            for akey in sorted(attrs, key=repr):
                aval = attrs[akey]
                if type(akey) not in (str, int) or type(aval) \
                        not in (str, int, float, bool, type(None)):
                    return None
                plain_attrs.append((akey, aval))
            _update(h, "attrs",
                    repr(plain_attrs).encode("utf-8"))
        # Resolution: asi8 is in resolution units — a 2023
        # second-resolution frame collided with a 1970 ns one.
        _update(h, "index-dtype", str(index.dtype).encode("utf-8"))
        _update(h, "index-name",
                repr(index.name).encode("utf-8"))
        _update(h, "columns-name",
                repr(frame.columns.name).encode("utf-8"))
        _update(h, "index", _index_bytes(index))
        seen = set()
        # perf17b: iloc[:, pos] per column was a dominant
        # cost; with unique columns df[col] is the same
        # series.  Duplicate columns keep the positional read
        # (df[col] would be a frame, not a series).
        try:
            unique_cols = bool(frame.columns.is_unique)
        except Exception:  # noqa: BLE001 - positional fallback
            unique_cols = False
        for pos, col in enumerate(frame.columns):
            if wanted is not None and col not in wanted:
                continue
            seen.add(col)
            series = frame[col] if unique_cols \
                else frame.iloc[:, pos]
            _update(h, f"col:{col!r}", str(series.dtype).encode("utf-8"))
            _update(h, f"val:{col!r}", _series_bytes(series))
        if wanted is not None and not wanted <= seen:
            return None  # a named input column is absent
        if list(frame.columns) != _snap_labels \
                or frame.shape != _snap_shape \
                or [str(d) for d in frame.dtypes] != _snap_dtypes:
            return None  # mutated mid-hash (perf24a)
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None


def frames_content_key(frames: dict) -> str | None:
    """Exact content hash of a {tf: frame} dict.  Missing, None
    and empty frames are distinct markers; any present frame
    that cannot be hashed voids the key (None = do not cache)."""
    try:
        # Exact dict, exact plain timeframe keys (data11a):
        # dict/lying-key dress is claimed identity, no key.
        if type(frames) is not dict \
                or any(type(tf) is not str for tf in frames):
            return None
        # Respelled timeframe twins (data14c): "H1" beside
        # "h1"/"60m"/an invisible twin is one timeframe spoken
        # twice — the consumer reads one voice, the key would
        # bless both.  No key.
        tf_alias = {"60m": "h1", "60min": "h1", "1h": "h1",
                    "hourly": "h1", "15m": "m15", "240m": "h4",
                    "4h": "h4", "1440m": "d1", "1d": "d1",
                    "daily": "d1", "1m": "m1", "5m": "m5",
                    "30m": "m30", "1w": "w1", "weekly": "w1"}
        tf_vocab = {**{v: v for v in tf_alias.values()},
                    **tf_alias}
        # perf24a: encoded timeframe spellings twin the honest
        # tf.  Caesar is ambiguous on short keys (i1 decodes
        # to m1 and h1), so judge candidate SETS: any overlap
        # between two keys' claimed timeframes voids the key.
        claimed = []
        for tf in frames:
            cands = set()
            folded = fold_identity_name(tf)
            cands.add(tf_alias.get(folded, folded))
            if folded in tf_vocab:
                # A plain honest timeframe speaks for itself;
                # caesar ambiguity must not void M1 beside H1.
                claimed.append(cands)
                continue
            for decoded in _decoded_folded(tf):
                if decoded in tf_vocab:
                    canon = tf_vocab[decoded]
                    cands.add(tf_alias.get(canon, canon))
            claimed.append(cands)
        for i in range(len(claimed)):
            for j in range(i + 1, len(claimed)):
                if claimed[i] & claimed[j]:
                    return None
        h = hashlib.blake2b(digest_size=16)
        for tf in sorted(frames):
            frame = frames[tf]
            if frame is None:
                _update(h, f"tf:{tf!r}", b"none")
                continue
            key = frame_content_key(frame)
            if key is None:
                return None
            _update(h, f"tf:{tf!r}", key.encode("utf-8"))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None


def arrays_content_key(*arrays) -> str | None:
    """Exact content hash of numeric arrays (lengths + float64
    bytes), or None when an array is not numeric."""
    try:
        h = hashlib.blake2b(digest_size=16)
        for i, arr in enumerate(arrays):
            # Plain numeric arrays/lists only (data11a):
            # numeric strings and lying float subclasses in
            # an object array are claimed measurements —
            # float() read them at their claimed value and
            # minted the honest array's key.
            if type(arr) not in (list, tuple, np.ndarray):
                return None
            raw = np.asarray(arr)
            if raw.dtype.kind not in "fiub":
                return None
            if np.iscomplexobj(raw):
                return None  # float() silently dropped imag
            a = np.asarray(arr, dtype=float)
            _update(h, f"arr{i}:{a.shape}:{raw.dtype}",
                    _buf(a))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 — unhashable: no cache
        return None
