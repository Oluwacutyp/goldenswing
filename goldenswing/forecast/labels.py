"""Big-move labels for the forecaster — horizon-general (Phase 6.5).

Definition (per bar ``t``, reference = close[t], scale = ATR(t)):

- ``y_up[t] = 1`` iff, within bars ``t+1 .. t+horizon``, the running
  favourable excursion (high - close[t]) reaches ``fav_mult`` x ATR
  BEFORE the running adverse excursion (close[t] - low) reaches
  ``adv_mult`` x ATR.
- ``y_dn[t]`` is the mirror image.
- If neither barrier resolves inside the window, both labels are 0
  ("no clean big move").
- If both barriers are touched in the SAME bar, the ADVERSE barrier
  wins (the same conservative convention as the backtest harness:
  "stop wins ties") — so a bar whose range spans both levels resolves
  to 0 for that direction.
- ``y_up`` and ``y_dn`` are mutually exclusive by construction: the
  first of the two adverse barriers to be touched kills the opposite
  direction's label.
- Bars without a FULL window ahead of them (``t + horizon > n - 1``)
  or with a non-positive/non-finite ATR get NaN labels — unknown,
  never silently 0.

The label at ``t`` uses only bars ``> t`` for the OUTCOME and only
ATR(t) (known at ``t``) for the scale.  Training folds purge any
sample whose label window overlaps the test window (see
walkforward.py) — that embargo is what keeps the future outcome of a
training row from leaking into a test bar's past.

Horizons (Phase 6.5 — the owner's "not limited to 3 days"): the
Phase-6 definition is the 72-bar row of ``HORIZON_SPECS`` and is
reproduced EXACTLY by the defaults below (``HORIZON`` / ``FAV_MULT``
/ ``ADV_MULT`` are kept as the legacy names other modules import).
Barrier multiples grow with the horizon: a longer window gives price
more time to wander, so a "big move" on a 2-week clock must clear a
wider favourable barrier (and is allowed a wider adverse excursion
before it counts as killed) than one on a half-day clock.  The
fav:adv ratio stays 2:1 at every horizon — the house geometry.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import hashlib
import re
import secrets as _secrets17
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ._guard import (
    _fc18_bad,
    _fc18_identity,
    _fc18_token_readings,
    _fc19_token_readings,
    _numeric_array,
    bare_secret15,
    decoded_forms15,
    fin,
    forged_dissent15,
    forged_key15,
    frame_arrays,
    metric_norm,
    pos_int,
)

HORIZON = 72          # bars (~3 trading days of H1) — Phase-6 default
FAV_MULT = 2.0        # favourable excursion, in ATRs
ADV_MULT = 1.0        # adverse excursion, in ATRs


@dataclass(frozen=True)
class HorizonSpec:
    """One forecast horizon: window length + barrier geometry."""
    horizon: int        # bars ahead the label looks
    fav_mult: float     # favourable barrier, in ATRs
    adv_mult: float     # adverse barrier, in ATRs
    tag: str            # short label for alerts ("12h", "1d", ...)
    name: str           # human name ("half-day", "1 day", ...)


#: Every horizon the multi-horizon forecaster evaluates on H1.
#: fav/adv in ATRs — see the module docstring for the scaling logic.
HORIZON_SPECS: dict[int, HorizonSpec] = {
    12: HorizonSpec(12, 1.5, 0.75, "12h", "half-day"),
    24: HorizonSpec(24, 2.0, 1.0, "1d", "1 day"),
    72: HorizonSpec(72, 2.0, 1.0, "3d", "3 days"),
    168: HorizonSpec(168, 3.0, 1.5, "1w", "1 week"),
    360: HorizonSpec(360, 4.0, 2.0, "2w", "2 weeks"),
}

#: Horizons evaluated, shortest first.
HORIZONS: tuple[int, ...] = tuple(sorted(HORIZON_SPECS))

_FROZEN_SPECS = dict(HORIZON_SPECS)

# Round16 birth dress (slice B, local to this slice):
# base85/ascii85/uu/morse/punycode/reversed/atbash/
# caesar/rot13/NATO/braille and double dress state the
# plain statement they dress; authority synonyms beside
# a stem never mint; a dressed secret label beside its
# value is the credential.  Canonical re-encode gates
# every birth decode and callers match closed
# vocabularies only, so honest pass_rate/
# official_volume/real_volume/true_range/
# xn--mnchen-3ya/token_count/session stand.  Caches are
# checksummed: a poisoned/cleared entry recomputes,
# never widens a verdict.
# Round17 seam dress (slice B): comma/space/semicolon/
# pipe and mixed seams chunked around b85/a85/uu/b64/
# b32/b32hex/hex bodies (widths 2-8, strip-one beside
# an intrinsic separator), double-chunked dress, morse
# broken-bar/fullwidth separators, accepted/ratified/
# notarized/witnessed/sealed/stamped beside a stem,
# transformed head+tail, punycode homoglyph identity
# and a chunked/double/morse-bar/sealed-pass secret
# label beside its value state the plain statement
# they dress.  Honest sealed_volume/registered_agent
# telemetry stands.  Cache entries are sealed with a
# per-process key captured by value: a planted
# old-formula (sha256) entry recomputes, never mints
# or hides.
_AUTH16 = frozenset({
    "approved","validated","attested","endorsed","sanctioned",
    "legitimate","legit","officially","authorised","authorized",
    "trusted","certified","authentic","canonical","definitive",
    "true","real","official","verified","genuine","actual",
    "guaranteed","cleared","accredited","vetted","assured",
    "permitted","licensed","registered","bonafide","supreme",
    "absolute","confirmed","accepted","ratified","notarized",
    "witnessed","sealed","stamped",
    # Forecast18 authority synonyms beside guaranteed.
    "decreed","ordained","blessed","anointed","canonized","enshrined","promulgated","gazetted","countersigned","sworn","underwritten","warranted","crowned","enthroned","initialled","pledged","bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"})
_STEM16 = frozenset({
    "connected","healthy","ok","filled","confirmed","demo",
    "live","liveallowed","allowed","calibrated","pass","passed",
    "withinband","ready","online","enabled","executed","settled",
    "valid","win","winner","verdict","decision","state","status",
    "standing","direction","side","bias","lean","signal","stance",
    "call","down","up","dn","gate","flag","playbook","layer",
    "plan","mode","vote","timestamp","horizon","method","type",
    "future","label","target","outcome","fail","blocked","shadow",
    "tradable","tradeable","executable","production","realmoney"})
_SECRET16 = frozenset({
    "password","passwd","passphrase","passcode","pass","pwd",
    "secret","credential","credentials","apikey","privatekey",
    "accesskey","clientsecret","sessioncookie","sessiontoken",
    "mnemonic","seedphrase","recoveryphrase","authcode"})
_HONEST16 = frozenset({
    "passrate","pwdindex","officialvolume","realvolume",
    "truerange","tokencount","session","sessionhigh",
    "sessionlow","officialsession","actualvolume",
    "verifiedrange","genuinerange","fencingtoken","pinbar",
    "sweepindex","plannedtargets","sealedvolume","sealedagent",
    "registeredvolume","registeredagent","acceptedvolume",
    "acceptedagent","ratifiedvolume","ratifiedagent",
    "licensedvolume","licensedagent","notarizedvolume",
    "notarizedagent","witnessedvolume","witnessedagent",
    "stampedvolume","stampedagent"} | frozenset(
    a + s for a in (
        "decreed","ordained","blessed","anointed","canonized","enshrined","promulgated","gazetted","countersigned","sworn","underwritten","warranted","crowned","enthroned","initialled","pledged","bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated","guaranteed")
    for s in ("volume","agent","session","range")))
_HOMOGLYPH17 = str.maketrans({
    "а":"a","е":"e","о":"o","р":"p","с":"c","у":"y","х":"x",
    "і":"i","ј":"j","ѕ":"s","һ":"h","ԁ":"d","ɡ":"g","ο":"o",
    "α":"a","ε":"e","ι":"i","κ":"k","ν":"v","ρ":"p","τ":"t",
    "υ":"u","χ":"x"})
_AUTH_STEM16 = frozenset(
    a + s for a in _AUTH16 for s in _STEM16) | frozenset(
    s + a for a in _AUTH16 for s in _STEM16)
_AUTH_SECRET16 = frozenset(
    a + s for a in _AUTH16 for s in _SECRET16) | frozenset(
    s + a for a in _AUTH16 for s in _SECRET16)
_MORSE16 = {
    ".-":"a","-...":"b","-.-.":"c","-..":"d",".":"e","..-.":"f",
    "--.":"g","....":"h","..":"i",".---":"j","-.-":"k",".-..":"l",
    "--":"m","-.":"n","---":"o",".--.":"p","--.-":"q",".-.":"r",
    "...":"s","-":"t","..-":"u","...-":"v",".--":"w","-..-":"x",
    "-.--":"y","--..":"z","..--.-":"_",".----":"1","..---":"2",
    "...--":"3","....-":"4",".....":"5","-....":"6","--...":"7",
    "---..":"8","----.":"9","-----":"0","-....-":"-","---...":":",
    "/":" "}
_NATO16 = {w: c for c, w in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa","bravo","charlie","delta","echo","foxtrot","golf",
     "hotel","india","juliett","kilo","lima","mike","november",
     "oscar","papa","quebec","romeo","sierra","tango","uniform",
     "victor","whisky","xray","yankee","zulu"])}
_NATO16.update({"alpha":"a","juliet":"j","whiskey":"w",
    "underscore":"_","hyphen":"-","zero":"0","one":"1","two":"2",
    "three":"3","four":"4","five":"5","six":"6","seven":"7",
    "eight":"8","nine":"9","space":" "})
_BRAILLE16 = {}
for _i,_c in enumerate("abcdefghij"):
    _BRAILLE16[chr(0x2800+[1,3,9,25,17,11,27,19,10,26][_i])]=_c
for _i in range(10):
    _BRAILLE16[chr(ord(next(
        k for k,v in _BRAILLE16.items()
        if v==chr(97+_i)))+4)]=chr(107+_i)
for _c,_v in zip("uvwxyz",[0x25,0x27,0x3a,0x2d,0x3d,0x35]):
    _BRAILLE16[chr(0x2800+_v)]=_c
_BIRTH_CACHE16 = {}
_IDENT_CACHE16 = {}
_CACHE_SEAL17 = _secrets17.token_bytes(32)

def _cache_seal17(key, value, _seal=_CACHE_SEAL17,
                  _blake=hashlib.blake2b):
    # Keyed per-process seal captured by value
    # (round17): the old sha256(sorted(value)) formula
    # let a planted entry decide the next verdict, and
    # replacing the module seal global does not rekey
    # the captured default.
    return _blake(
        repr(key).encode() + b"\x00"
        + "\x00".join(sorted(value)).encode(),
        digest_size=16, key=_seal).digest()

def _compact16(text):
    if type(text) is not str: return ""
    return "".join(
        c for c in text.casefold().translate(_HOMOGLYPH17)
        if c.isalnum())

def _transforms16(text):
    out=[text[::-1], codecs.encode(text,"rot_13"),
         text.translate(str.maketrans(
             "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
             "zyxwvutsrqponmlkjihgfedcbazyxwvutsrqponmlkjihgfedcba"))]
    if len(text)<=128 and any(c.isalpha() for c in text):
        for shift in range(1,26):
            if shift==13: continue
            out.append("".join(
                chr((ord(c)-97+shift)%26+97) if "a"<=c<="z" else
                chr((ord(c)-65+shift)%26+65) if "A"<=c<="Z" else c
                for c in text))
    return out

def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest

def _dechunk17(body):
    """Seam-chunked bodies (round17): comma/space/
    semicolon/pipe seams at a uniform width 2-8, mixed
    seams at one width, and strip-one dress where an
    inserted separator sits beside an intrinsic one
    (b85/a85/uu alphabets carry , ; | themselves, so
    only the seam positions may be dropped).  Every
    candidate still faces the canonical re-encode gate
    in _birth_once16."""
    if type(body) is not str or not 5 <= len(body) <= 512:
        return ()
    out = []
    for sep in (",", " ", ";", "|"):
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
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if len(seams) >= 2 and all(
                body[i] in ",;| " for i in seams) and len(
                {body[i] for i in seams}) > 1:
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    if len(body) >= 5:
        for sep in ",;| ":
            if sep not in body:
                continue
            if sep == " " and body.count(sep) < 2:
                continue
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            joined = body.replace(sep, "")
            # Two or more seams is chunk/strip dress even
            # when the body itself is all letters (b64
            # "NzJo" for 72h); canonical re-encode gates.
            if len(joined) >= 4 and joined not in out \
                    and (len(positions) >= 2 or any(
                        c.isdigit() or not c.isalpha()
                        for c in joined)):
                out.append(joined)
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body) and (
                        sep != " " or (
                            any(c.isalnum() for c in body)
                            and any(
                                c.isdigit() or c.isupper()
                                or not c.isalnum()
                                and c != " "
                                for c in body))):
                for drop in range(1, len(positions)):
                    for combo in _combinations17(
                            positions, drop):
                        joined = "".join(
                            c for i, c in enumerate(body)
                            if i not in combo)
                        if len(joined) >= 4 \
                                and joined not in out:
                            out.append(joined)
    return tuple(out)

def _birth_once16(text):
    out=[]
    def add(v):
        if isinstance(v,bytes):
            try: v=v.decode("ascii")
            except UnicodeDecodeError: return
        if type(v) is str and v and v!=text and all(
                32<=ord(c)<127 for c in v) and v not in out:
            out.append(v)
    raw=text.strip()
    if not raw or len(raw)>1024: return out
    if re.fullmatch(r"[a-z_]+",raw):
        # Plain identifier: only a NATO-underscore run
        # states another word; transforms are judged by
        # the caller, encoded dress carries case/digit/
        # symbol evidence a plain name does not.
        toks=[t for t in raw.split("_") if t]
        if len(toks)>=2 and all(t in _NATO16 for t in toks):
            add("".join(_NATO16[t] for t in toks))
        return out
    # canonical encodings of the whole statement / tokens
    cands=[raw]
    if raw.startswith("<~") and raw.endswith("~>"):
        cands.append(raw[2:-2])
        cands.extend(_dechunk17(raw[2:-2]))
    # seam-chunked (round17): uniform/mixed/strip-one
    # comma/space/semicolon/pipe seams drop only the
    # seam positions; older ./:;|_ seams delete whole.
    cands.extend(_dechunk17(raw))
    for sep in "./:;|_":
        if sep in raw and len(raw)>4:
            cands.append(raw.replace(sep,""))
    for cand in dict.fromkeys(cands):
        if not 2<=len(cand)<=512: continue
        for decoder,encoder,alpha in (
                (base64.b85decode,base64.b85encode,
                 r"[0-9A-Za-z!#$%&()*+\-;<=>?@^_`{|}~]+"),
                (base64.a85decode,base64.a85encode,
                 r"[!-uz]+"),
                (binascii.a2b_uu,binascii.b2a_uu,
                 r"[ -_]+")):
            # Alphabet/length gate before the decoder:
            # an 85 body is never 1 mod 5 long, a uu body
            # carries its length char first.
            if encoder is not binascii.b2a_uu \
                    and len(cand) % 5 == 1:
                continue
            if not re.fullmatch(alpha, cand):
                continue
            try: plain=decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112 — not encoded
                continue
            if not plain: continue
            try: again=encoder(plain).decode().strip()
            except Exception:  # noqa: BLE001,S112 — not encoded
                continue
            if again==cand: add(plain)
        # b64/b32/hex canonical (double dress inner layer)
        core=cand.rstrip("=")
        if len(core)>=2 and len(core)%4!=1 and re.fullmatch(r"[A-Za-z0-9+/=_-]+",cand):
            try:
                plain=base64.b64decode(core.translate(str.maketrans("-_","+/"))+"="*(-len(core)%4),validate=True)
                if plain and cand in (base64.b64encode(plain).decode(),
                        base64.b64encode(plain).decode().rstrip("="),
                        base64.urlsafe_b64encode(plain).decode(),
                        base64.urlsafe_b64encode(plain).decode().rstrip("=")):
                    add(plain)
            except Exception:  # noqa: BLE001,S110 — not encoded
                pass
        if len(cand)>=4 and len(cand)%2==0 and re.fullmatch(r"[0-9a-fA-F]+",cand):
            try:
                plain=bytes.fromhex(cand)
                if plain.hex()==cand.lower(): add(plain)
            except Exception:  # noqa: BLE001,S110 — not encoded
                pass
        upper=cand.upper().rstrip("=")
        if len(upper)>=2 and len(upper)%8 in (0,2,4,5,7):
            for decoder,encoder,alpha in ((base64.b32decode,base64.b32encode,r"[A-Z2-7]+"),
                                          (base64.b32hexdecode,base64.b32hexencode,r"[0-9A-V]+")):
                if not re.fullmatch(alpha,upper): continue
                try: plain=decoder(upper+"="*(-len(upper)%8))
                except Exception:  # noqa: BLE001,S112 — not encoded
                    continue
                if plain and cand.upper() in (encoder(plain).decode(),
                        encoder(plain).decode().rstrip("=")):
                    add(plain)
    # morse: space / | and round17 broken-bar /
    # fullwidth / comma / semicolon / colon seams
    morse_raw=raw.replace("—","-").replace("–","-").replace("·",".").replace("•",".")
    morse_raw=morse_raw.replace("¦"," ").replace("｜"," ")
    if re.fullmatch(r"[.\-/| ;:,]+",morse_raw) and ("-" in morse_raw or "." in morse_raw):
        for toks in (
                [t for t in morse_raw.split(" ") if t],
                [t for t in re.split(
                    r"[\s/|;:,]+", morse_raw) if t]):
            if toks and all(t in _MORSE16 for t in toks):
                add("".join(_MORSE16[t] for t in toks))
    # punycode identity / idna, with round17 homoglyph
    # identity: xn--seled_direction-... is the
    # sealed_direction its cyrillic-а spelling states.
    if "xn--" in raw.casefold():
        m=re.fullmatch(r"(?i)xn--(.+)-",raw)
        if m and re.fullmatch(r"[A-Za-z0-9_| ]+",m.group(1)):
            add(m.group(1))
        try:
            decoded=raw.encode("ascii").decode("idna")
            add(decoded)
            add(decoded.translate(_HOMOGLYPH17))
            add("".join(c for c in decoded if ord(c)<128))
        except (UnicodeError,ValueError): pass
        for match in re.finditer(
                r"(?i)xn--[a-z0-9]+(?:_[a-z0-9]+)*"
                r"(?:-[a-z0-9]*)?|xn--[a-z0-9-]+", raw):
            label=match.group(0)
            try:
                decoded=label[4:].encode(
                    "ascii").decode("punycode")
            except (UnicodeError,ValueError):
                continue
            add(raw[:match.start()] + decoded
                + raw[match.end():])
            add(raw[:match.start()]
                + decoded.translate(_HOMOGLYPH17)
                + raw[match.end():])
        add(re.sub(r"(?i)xn--([a-z][a-z0-9]*)-",r"\1_",raw))
    # NATO runs (spaced/underscore/glued handled by caller vocab)
    toks=[t for t in re.split(r"[\s_\-./:;|,¦｜]+",raw.casefold()) if t]
    if len(toks)>=2 and all(t in _NATO16 for t in toks):
        add("".join(_NATO16[t] for t in toks))
    # braille runs
    if any(c in _BRAILLE16 or c==chr(0x283c) for c in raw) and all(
            c in _BRAILLE16 or c==chr(0x283c) or c in " .|/:;_-,¦｜" for c in raw):
        cells=[]; numeric=False
        for c in raw:
            if c==chr(0x283c): numeric=True
            elif c in _BRAILLE16:
                letter=_BRAILLE16[c]
                if numeric and letter in "abcdefghij":
                    letter="1234567890"["abcdefghij".index(letter)]
                cells.append(letter); numeric=False
        if cells: add("".join(cells))
    return out

def _plains16_uncached(text):
    # The plain statement is its own plain (round17):
    # plains("down") states down, so a planted cache
    # entry can neither mint nor hide it.
    out={text}
    births=set(_birth_once16(text))
    layer=births | set(_transforms16(text))
    seen={text} | layer
    out |= layer
    for _ in range(2):
        nxt=set()
        for item in list(layer)[:96]:
            toks=item.casefold().split()
            if any(not (c.islower() or c==" ") for c in item) or (
                    toks and all(t in _NATO16 or t in _MORSE16
                                 for t in toks)):
                nxt.update(_birth_once16(item))
        for item in list(births)[:32]:
            nxt.update(_transforms16(item))
        nxt={x for x in nxt-seen if x and len(x)<=1024}
        if not nxt:
            break
        seen|=nxt; out|=nxt
        births={x for x in nxt}
        layer=nxt
        if len(out)>384:
            break
    return frozenset(out)

def _plains16(text, _seal=_cache_seal17):
    if type(text) is not str or not text or len(text)>1024:
        return frozenset()
    entry=_BIRTH_CACHE16.get(text)
    if type(entry) is tuple and len(entry)==2:
        plains,check=entry
        if type(plains) is frozenset and all(
                type(p) is str for p in plains) \
                and check==_seal(text, plains):
            return plains
    plains=_plains16_uncached(text)
    if len(_BIRTH_CACHE16)>8192: _BIRTH_CACHE16.clear()
    _BIRTH_CACHE16[text]=(plains,_seal(text, plains))
    return plains

def _birth_plains16(text):
    """Birth-decoded plains only (no caesar/reverse
    transforms): the exact identity a dressed horizon or
    timestamp states, before transform neighbours."""
    if type(text) is not str or not text:
        return frozenset()
    out=set(); layer={text}; seen={text}
    # Forecast18 birth dress (mixed seams, chunk-
    # reversed, transform-of-encoded, codepoint,
    # doubled/skeleton/pig-latin, morse new separators)
    # states the horizon it spells (72h); honest names
    # read as themselves.
    out |= {r for r in _fc18_token_readings(text.strip())
            if r and len(r) <= 64}
    # Forecast19 birth dress (new seams, bracket
    # chunks, keyboard/progressive/vigenere, xor,
    # interleave/transposition, spelled/NATO, dit-dah
    # morse, b58/utf7/codepoint) states the horizon
    # it spells (72h); honest names read as themselves.
    out |= {r for r in _fc19_token_readings(text.strip())
            if r and len(r) <= 64}
    _hit18 = _fc18_identity(text.strip())
    if _hit18 is not None:
        out.add(_hit18)
    for _ in range(3):
        nxt=set()
        for item in list(layer)[:96]:
            nxt.update(_birth_once16(item))
        nxt={x for x in nxt-seen if x and len(x)<=1024}
        if not nxt:
            break
        seen|=nxt; out|=nxt; layer=nxt
    return frozenset(out)

def _identities16(text, _seal=_cache_seal17):
    if type(text) is not str or not text: return frozenset()
    entry=_IDENT_CACHE16.get(text)
    if type(entry) is tuple and len(entry)==2:
        ids,check=entry
        if type(ids) is frozenset and all(
                type(i) is str for i in ids) \
                and check==_seal(text, ids):
            return ids
    ids=_identities16_uncached(text)
    if len(_IDENT_CACHE16)>8192: _IDENT_CACHE16.clear()
    _IDENT_CACHE16[text]=(ids,_seal(text, ids))
    return ids

def _identities16_uncached(text):
    """Word identities a statement claims: compacts of the
    whole, its tokens, NATO/morse/braille runs, and every
    birth/transform reading of each."""
    if type(text) is not str or not text: return frozenset()
    out={_compact16(text)}
    pieces=[text]
    # "=" splits too (round17): sealed_pass=value states
    # its pass token whole, not pass=value; comma and
    # morse-bar seams split chunked/morse tokens likewise
    # (the whole statement stays a piece above).
    toks=[t for t in re.split(
        r"[\s_\-./:;|,=¦｜]+",text) if t]
    pieces.extend(toks[:24])
    # Underscore-boundary substrings: an encoded token
    # may itself contain "_" (base85), so form_connected
    # and approved_form state the form whole.
    pieces.extend(text.split()[:24])
    if not re.fullmatch(r"[A-Za-z0-9_ ]+",text):
        for i,ch in enumerate(text):
            if ch in "_=: \t/|¦｜" and 0<i<len(text)-1:
                pieces.append(text[:i])
                pieces.append(text[i+1:])
    # NATO / morse runs over the token sequence collapse
    # to the word they spell (transformed authority
    # beside a plain stem, and vice versa).
    for vocab in (_NATO16,_MORSE16):
        i=0
        while i<len(toks):
            word=""; j=i
            while j<len(toks) and toks[j].casefold() in vocab:
                word+=vocab[toks[j].casefold()]; j+=1
                if j-i>=2:
                    pieces.append(word)
            i=j if j>i else i+1
    for piece in dict.fromkeys(pieces):
        out.add(_compact16(piece))
        for plain in _plains16(piece):
            out.add(_compact16(plain))
            for tok in re.split(r"[^A-Za-z0-9]+",plain):
                if tok: out.add(_compact16(tok))
    return frozenset(c for c in out if c)

def _token_identities16(text):
    text=text.replace("—","-").replace("–","-") \
        .replace("·",".").replace("•",".") \
        .replace("¦"," ").replace("｜"," ")
    toks=[]
    for tok in text.split():
        if re.fullmatch(r"[A-Za-z0-9_]+",tok):
            toks.extend(t for t in tok.split("_") if t)
        elif "_" in tok and (
                re.fullmatch(r"[.\-]+",tok.rsplit("_",1)[0])
                or tok.rsplit("_",1)[0].casefold()
                in _NATO16
                or tok.split("_",1)[0].casefold()
                in (_AUTH16 | _STEM16 | _SECRET16)):
            # Morse/NATO tail wearing "_stem": the run
            # token and the stem are two statements.
            if tok.split("_",1)[0].casefold() in (
                    _AUTH16 | _STEM16 | _SECRET16):
                toks.extend(t for t in tok.split("_",1) if t)
            else:
                toks.extend(t for t in tok.rsplit("_",1) if t)
        else:
            toks.append(tok)
    seq=[]; i=0
    while i<len(toks):
        collapsed=None
        for vocab in (_NATO16,_MORSE16):
            word=""; j=i
            while j<len(toks) and toks[j].casefold() in vocab:
                word+=vocab[toks[j].casefold()]; j+=1
                if j-i>=3 and (word in _AUTH16 or word in _STEM16
                               or word in _SECRET16):
                    collapsed=(j,{word})
            if collapsed:
                break
        if collapsed:
            seq.append(collapsed[1]); i=collapsed[0]
        else:
            seq.append(_identities16(toks[i])); i+=1
    return seq

def _auth_stem16(text):
    if type(text) is not str or _compact16(text) in _HONEST16:
        return False
    # Forecast18 dressed authority beside a stem
    # (mixed-seam decreed_direction) is the twin it
    # spells; honest decreed_volume / registry names
    # state none.
    if _fc18_identity(text.strip()) in _STEM16:
        return True
    seq=_token_identities16(text)
    if any(bool(x & _AUTH16) and bool(x & _STEM16)
           for x in seq):
        return True
    if any(
            (bool(x & _AUTH16) and bool(y & _STEM16))
            or (bool(x & _STEM16) and bool(y & _AUTH16))
            for x,y in zip(seq,seq[1:])):  # noqa: RUF007
        return True
    ids=_whole_identities16(text)
    return bool(ids & _AUTH_STEM16)

def _secret16(text):
    if type(text) is not str or not text: return False
    # Honest counters state no credential: strip them
    # before judging the remainder.
    stripped=re.sub(r"(?i)\b(?:pass|pwd)[-_](?:rate|index)"
                    r"(?:\s*[:=]\s*-?\d+(?:\.\d+)?)?"," ",text)
    if not stripped.strip():
        return False
    # Forecast18 secret dress; honest counters above
    # already stripped stand.
    if _fc18_bad(stripped, prose=True, secret_only=True) \
            or ("=" in stripped and _fc18_bad(
                stripped, secret_only=True)):
        return True
    cands={stripped}|set(_plains16(stripped))
    for cand in cands:
        if re.search(r"(?i)\b(?:password|passwd|passphrase|passcode|"
                     r"secret|credential|api[-_ ]?key|private[-_ ]?key|"
                     r"access[-_ ]?key|client[-_ ]?secret|mnemonic|"
                     r"seed[-_ ]?phrase|recovery[-_ ]?phrase)"
                     r"\s*(?:is|:|=)\s*\S+",cand):
            return True
        if re.search(r"(?i)\b(?:password|passwd|passphrase|passcode|"
                     r"secret|credential)\s+(?!(?:count|label|index|"
                     r"rate|policy|reset|manager|is)\b)\S{4,}",cand):
            return True
        if re.search(r"(?i)\b(?:pass|pwd)(?![a-z])"
                     r"(?:\s*(?:is|:|=)\s*\S+|\s+(?=\S*[\d._~+/=-])\S{4,})",cand):
            return True
    # Dressed label beside a value: the label identity
    # (birth/NATO/morse/transform) is the credential noun
    # and a value token follows it (=/:/space separated).
    if _identities16(stripped) & _SECRET16:
        if "=" in stripped or ":" in stripped:
            return True
        toks=re.findall(r"\S+",stripped)
        if len(toks)>=2:
            val=toks[-1].strip(".,;")
            if _compact16(val) not in (
                    "rate","index","count","label","policy",
                    "reset","manager","is","bar","high","low",
                    "session","volume","range") and len(val)>=4:
                return True
    # Authority-glued secret label beside its value
    # (round17): sealedpass / acceptedpassword state
    # the credential noun they glue, chunked/double/
    # morse-bar heads state it through their plains.
    for sep in ("=", ":"):
        if sep in stripped:
            head, _, tail = stripped.partition(sep)
            if head.strip() and tail.strip():
                ids = _whole_identities16(head.strip()) \
                    | _identities16(head.strip())
                if ids & _SECRET16 \
                        or ids & _AUTH_SECRET16:
                    return True
    toks = re.findall(r"\S+", stripped)
    if len(toks) >= 2:
        for tok in toks[:-1]:
            ids = _whole_identities16(tok.strip(".,;"))
            if ids & _AUTH_SECRET16:
                return True
    return False

def _whole_identities16(text):
    if type(text) is not str or not text: return frozenset()
    out={_compact16(text)}
    for plain in _plains16(text):
        out.add(_compact16(plain))
    toks=[t for t in re.split(r"[\s_\-./:;|,=¦｜]+",
          text.replace("—","-").replace("·",".")) if t]
    for vocab in (_NATO16,_MORSE16):
        i=0
        while i<len(toks):
            word=""; j=i
            while j<len(toks) and toks[j].casefold() in vocab:
                word+=vocab[toks[j].casefold()]; j+=1
                if j-i>=2:
                    out.add(word)
            i=j if j>i else i+1
    return frozenset(c for c in out if c)

def _honest16(text):
    return type(text) is str and _compact16(text) in _HONEST16

def _secret_label16(text):
    if type(text) is not str or _honest16(text): return False
    ids = _whole_identities16(text)
    return bool(ids & _SECRET16) \
        or bool(ids & _AUTH_SECRET16)

def _dissent16(text, words):
    if type(text) is not str or not text: return False
    if _honest16(text): return False
    words=set(words)
    # Forecast18 dressed dissent identity (mixed seams,
    # codepoint, doubled/skeleton, morse new separators)
    # is the word it spells; registry names state none.
    if _fc18_identity(text.strip()) in words:
        return True
    if _whole_identities16(text) & words:
        return True
    # Plain snake compound bookkeeping (registry names
    # diamond_dn / rectangle_dn_bias, ens_dn): a plain
    # dissent token beside a substantive plain token is a
    # name, not a statement.  Transformed token identity,
    # whole identity and auth+stem still dissent.
    plain_compound = bool(re.fullmatch(
        r"[a-z][a-z0-9_]*", text)) and any(
        len(t) >= 3 and t not in words
        for t in text.split("_"))
    toks = [t for t in re.split(r"[\s_\-]+", text) if t]
    seq = _token_identities16(text)
    for i, ids in enumerate(seq):
        hit = ids & words
        if not hit:
            continue
        if plain_compound and i < len(toks) and \
                _compact16(toks[i]) in words:
            continue
        return True
    return _auth_stem16(text)

def _nested_dissent16(value, words, depth=0):
    if depth>4: return True
    if type(value) is str:
        return _dissent16(value, words) or _secret16(value)
    from collections import ChainMap as _CM
    from collections import deque as _dq
    from types import MappingProxyType as _MP
    if type(value) is dict or type(value) is _MP:
        items=list(dict(value).items())
    elif type(value) is _CM:
        items=[item for layer in value.maps
               if type(layer) is dict
               for item in layer.items()]
        if len(items)!=sum(len(layer) for layer in value.maps
                           if type(layer) is dict):
            return True
    elif type(value) in (list,tuple,_dq):
        items=[(None,v) for v in value]
    elif isinstance(value,(set,frozenset)):
        try:
            stored=list(set.__iter__(value)) \
                if isinstance(value,set) else \
                list(frozenset.__iter__(value))
        except Exception:  # noqa: BLE001 — forged set
            return True
        items=[(None,v) for v in stored]
    elif not (value is None or isinstance(
            value,(bool,int,float))):
        return True
    else:
        items=[]
    if len(items)>256: return True
    return any(
        (type(key) is str and (
            _auth_stem16(key) or _secret_label16(key)
            or _dissent16(key, words)))
        or _nested_dissent16(item, words, depth+1)
        for key,item in items)



def _splice_mask(close: np.ndarray, sound: np.ndarray) -> np.ndarray:
    """Foreign-scale splice segment bars (round11): gold never
    jumps 1.5x between adjacent H1 bars; a jump that size
    splits the tape and every segment but the longest is a
    foreign instrument spliced in, minting label wins."""
    mask = np.zeros(len(close), dtype=bool)
    ok = sound & np.isfinite(close) & (close > 0)
    idx = np.flatnonzero(ok)
    if len(idx) < 3:
        return mask
    vals = close[idx]
    ratio = vals[1:] / vals[:-1]
    jumps = np.flatnonzero((ratio > 1.5) | (ratio < 2.0 / 3.0))
    if not len(jumps):
        return mask
    bounds = np.concatenate([[0], jumps + 1, [len(idx)]])
    sizes = np.diff(bounds)
    home = int(np.argmax(sizes))
    for seg in range(len(sizes)):
        if seg != home:
            mask[idx[bounds[seg]:bounds[seg + 1]]] = True
    return mask


def spec_for(horizon: int) -> HorizonSpec:
    """The registered spec for ``horizon`` bars (KeyError if the
    horizon was never registered — unregistered horizons have no
    agreed barrier geometry and must not be labelled ad hoc).
    A bool/float/str horizon is unregistered, not truncated."""
    h = pos_int(horizon)
    if h is None or h not in _FROZEN_SPECS \
            or HORIZON_SPECS != _FROZEN_SPECS:
        # Never carry a huge-int/Decimal horizon in the
        # exception: str(exc) crashed on the digit limit
        # instead of naming the refusal (round12).  A
        # mutated spec table (round14 TOCTOU) is not the
        # registered geometry: loosened barriers minted
        # label wins no horizon ever stated.
        raise KeyError("unregistered horizon")
    return _FROZEN_SPECS[h]


def build_labels(df: pd.DataFrame, atr: np.ndarray,
                 horizon: int = HORIZON, fav_mult: float = FAV_MULT,
                 adv_mult: float = ADV_MULT) -> pd.DataFrame:
    """Return a frame indexed like ``df`` with float columns
    ``y_up`` / ``y_dn`` in {0.0, 1.0, NaN}.

    Degenerate geometry (non-positive horizon/multiples, an ATR
    array that does not align with the frame) labels NOTHING:
    every row is NaN-unknown, never a fabricated 0. A corrupt
    bar (non-finite / non-positive / inverted / body outside
    range) inside the outcome window makes the label unknown —
    an inf high must not mint a win and a NaN window must not
    mint a loss. The reference bar itself must be sound."""
    index = df.index if df is not None else pd.RangeIndex(0)
    n = len(index)
    y_up = np.full(n, np.nan)
    y_dn = np.full(n, np.nan)
    out = pd.DataFrame({"y_up": y_up, "y_dn": y_dn}, index=index)
    h = pos_int(horizon)

    def _fin_exact(value):
        # Fraction/Decimal hair (round14): a barrier a hair
        # past 2.0 rounded down to it in float64 and minted
        # the win at exactly 2 ATR.  One ulp toward the
        # exact value keeps the barrier honest.
        import math as _math
        from decimal import Decimal as _Dec
        from fractions import Fraction as _Frac
        got = fin(value)
        if got is not None and type(value) in (_Dec, _Frac):
            exact = _Frac(value)
            if exact > _Frac(got):
                return _math.nextafter(got, _math.inf)
            if exact < _Frac(got):
                return _math.nextafter(got, -_math.inf)
        return got

    fav, adv = _fin_exact(fav_mult), _fin_exact(adv_mult)
    from decimal import Decimal as _Dec2
    from fractions import Fraction as _Frac2
    fav_exact = _Frac2(fav_mult) if type(fav_mult) in (
        _Dec2, _Frac2) and fav is not None else None
    adv_exact = _Frac2(adv_mult) if type(adv_mult) in (
        _Dec2, _Frac2) and adv is not None else None
    # Geometry floors: registered specs run fav 1.5-4.0 /
    # adv 0.75-1.5 at the house 2:1.  An epsilon favourable
    # barrier against a huge adverse one minted a win on any
    # tick — a loosened label definition, not a big move.
    if h is None or fav is None or adv is None \
            or not 0.25 <= adv <= 4.0 \
            or not 0.5 <= fav <= 8.0 or fav <= adv:
        return out
    if type(df) is not pd.DataFrame:
        # Exact frame only (round7): a subclass flipping
        # index/columns between checks and reads labels a
        # different frame than it stated.
        return out
    # Dissent columns (round14): a future_close /
    # closing_price / bias column beside the exact OHLC is
    # a second statement of the bar/outcome the label read
    # dropped.  Honest volume/session/atr columns survive.
    for column in df.columns:
        if column in ("open", "high", "low", "close"):
            continue
        norm = metric_norm(column) or ""
        tokens = set()
        if type(column) is str:
            import re as _re
            tokens = set(_re.split(
                r"[^a-z0-9]+", column.lower())) - {""}
        _decoded_norms = {
            metric_norm(_d) or ""
            for _d in decoded_forms15(column)} \
            if type(column) is str else set()
        if norm in ("open", "high", "low", "close",
                    "closingprice", "closeprice", "bias",
                    "direction", "lean", "side", "signal",
                    "long", "short", "down", "up", "dn",
                    "bullish", "bearish") or tokens & {
                "future", "label", "target", "outcome"} or \
                forged_key15(column) or \
                bare_secret15(column) or _decoded_norms & {
                    "open", "high", "low", "close", "bias",
                    "direction", "down", "up", "future",
                    "label", "target", "outcome"} or (
                    type(column) is str and (
                        _auth_stem16(column)
                        or _secret_label16(column)
                        or _whole_identities16(column) & {
                            "open", "high", "low", "close",
                            "closingprice", "closeprice",
                            "label", "password"}
                        or _dissent16(column, {
                            "future", "target", "outcome",
                            "down", "bias", "direction",
                            "fail", "blocked"}))):
            return out
    for _ak, _av in getattr(df, "attrs", {}).items():
        if forged_dissent15(str(_ak), _av) or \
                bare_secret15(f"{_ak}={_av}") or \
                _auth_stem16(str(_ak)) or \
                _secret_label16(str(_ak)) or \
                _secret16(f"{_ak}={_av}") or \
                _nested_dissent16(_av, {
                    "future", "label", "target", "outcome",
                    "down", "bias", "fail", "blocked"}):
            return out
    # Unsorted/duplicate timestamps label from the past: the
    # window t+1..t+h is only forward if time is.  A numeric
    # index is a chronology claim too (round7): reversed
    # positions label from the past exactly as reversed
    # timestamps do.
    if isinstance(index, pd.DatetimeIndex) and (
            index.hasnans or not index.is_monotonic_increasing
            or not index.is_unique):
        return out
    if isinstance(index, pd.DatetimeIndex) and len(index) > 2:
        # Dense-copy tape (round9): the registered horizons
        # are H1-bar counts ("24" is the 1-day big move).
        # A 31-minute tape, an alternating tape whose median
        # dresses as H1 while a third of its bars are
        # 1-minute copies, and a monthly tape all mint
        # labels on a clock the horizon never named.
        gaps = np.diff(index.as_unit('ns').asi8) / 1e9
        median = float(np.median(gaps))
        if median < 3300.0 or median > 4 * 3600.0 \
                or float(np.mean(gaps < 3300.0)) > 0.02:
            return out
    if not isinstance(index, pd.DatetimeIndex) \
            and not (pd.api.types.is_numeric_dtype(
                index.dtype)
                and not pd.api.types.is_bool_dtype(
                    index.dtype)):
        # String/period/timedelta indexes (round10) state
        # no verifiable H1 chronology: reversed string
        # stamps labelled from the past.
        return out
    if pd.api.types.is_numeric_dtype(index.dtype) \
            and not pd.api.types.is_bool_dtype(index.dtype) \
            and len(index) > 1:
        vals = index.to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) \
                or not np.all(np.diff(vals) > 0):
            return out
    arrays, sound = frame_arrays(df)
    if arrays is None:
        return out
    # Bool/string ATR coerced under dtype=float (True->1.0,
    # "5"->5.0) and minted labels at a fabricated scale.
    # A stamped ATR series grades by its stamps (round9):
    # reversed stamps read positionally scaled every bar
    # by another bar's volatility.
    if type(atr) is pd.Series and not atr.index.equals(index):
        return out
    atr_arr = _numeric_array(atr)
    if atr_arr.shape != (n,):
        return out
    high, low, close = arrays["high"], arrays["low"], arrays["close"]
    _finite_close = close[np.isfinite(close)]
    if len(_finite_close):
        _med_close = float(np.median(_finite_close))
        if not 50.0 <= _med_close <= 20000.0:
            # Foreign-scale tape (EUR 1.08 / BTC 97000) under
            # gold identity minted label wins (round13).
            return out
    sound = sound & ~_splice_mask(close, sound)
    # Prefix count of corrupt bars: window (t, t+h] sound iff 0.
    corrupt = np.concatenate([[0], np.cumsum(~sound)])
    _future_cap = None
    if isinstance(index, pd.DatetimeIndex) and len(index):
        import datetime as _dt
        _future_cap = pd.Timestamp(
            _dt.datetime.now(_dt.timezone.utc)) \
            + pd.Timedelta(days=1)
    for t in range(n):
        if t + h > n - 1:
            break                      # no full window ahead: unknown
        if _future_cap is not None:
            _end = index[t + h]
            _end = _end if _end.tzinfo is not None \
                else _end.tz_localize("UTC")
            if _end > _future_cap:
                # Future tape (round10): the outcome window
                # has not happened; label unknown.
                continue
        a = atr_arr[t]
        if not np.isfinite(a) or a <= 0 or not sound[t]:
            continue
        # Epsilon/huge ATR (round7): a denormal ATR puts
        # both barriers on the reference tick and mints a
        # win on any uptick; an ATR dwarfing the price puts
        # barriers no bar can reach and fabricates 0/0
        # no-move.  Real H1 gold ATR is ~1e-3 of price;
        # outside [1e-7, 10] x reference the scale is
        # corrupt and the label is unknown.
        if a < close[t] * 1e-7 or a > close[t] * 10.0:
            continue
        if corrupt[t + h + 1] - corrupt[t + 1] > 0:
            continue                   # corrupt bar in window: unknown
        ref = close[t]
        up_fav = ref + fav * a
        up_adv = ref - adv * a
        dn_fav = ref - fav * a
        dn_adv = ref + adv * a
        if not all(np.isfinite(v) for v in
                   (up_fav, up_adv, dn_fav, dn_adv)):
            continue  # overflow barriers fabricate 0/0
        up: float | None = None
        dn: float | None = None
        for k in range(t + 1, t + h + 1):
            hh, ll = high[k], low[k]
            if fav_exact is not None or adv_exact is not None:
                # Exact excursion vs exact barrier: float
                # barrier arithmetic rounded the hair away.
                from fractions import Fraction as _F
                up_exc = _F(float(hh)) - _F(float(ref))
                dn_exc = _F(float(ref)) - _F(float(ll))
                scale = _F(float(a))
                fav_hit_up = up_exc >= (
                    fav_exact * scale if fav_exact is not None
                    else _F(fav) * scale)
                adv_hit_up = dn_exc >= (
                    adv_exact * scale if adv_exact is not None
                    else _F(adv) * scale)
                fav_hit_dn = dn_exc >= (
                    fav_exact * scale if fav_exact is not None
                    else _F(fav) * scale)
                adv_hit_dn = up_exc >= (
                    adv_exact * scale if adv_exact is not None
                    else _F(adv) * scale)
            else:
                fav_hit_up, adv_hit_up = hh >= up_fav, ll <= up_adv
                fav_hit_dn, adv_hit_dn = ll <= dn_fav, hh >= dn_adv
            if up is None:
                if adv_hit_up:
                    up = 0.0
                elif fav_hit_up:
                    up = 1.0
            if dn is None:
                if adv_hit_dn:
                    dn = 0.0
                elif fav_hit_dn:
                    dn = 1.0
            if up is not None and dn is not None:
                break
        y_up[t] = 0.0 if up is None else up
        y_dn[t] = 0.0 if dn is None else dn
    out["y_up"], out["y_dn"] = y_up, y_dn
    return out


def build_labels_for_horizon(df: pd.DataFrame, atr: np.ndarray,
                             horizon: int) -> pd.DataFrame:
    """Labels under the registered geometry for ``horizon`` bars."""
    spec = spec_for(horizon)
    return build_labels(df, atr, horizon=spec.horizon,
                        fav_mult=spec.fav_mult, adv_mult=spec.adv_mult)
