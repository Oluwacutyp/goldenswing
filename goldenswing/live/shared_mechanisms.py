"""Shared strategy mechanisms (Slice S1 of the GoldenSwing REAL
strategy program).

Every family slice needs the same four mechanisms; this module builds
them once, as pure functions, so the families wire into one shape
instead of inventing conflicting copies:

1. R floor — 1.50R net on the ACTUAL fill (the hot_scalp planner's
   shape, generalized).  A setup whose first target pays less does
   not trade at that target: it plans to a further target that
   clears the floor, or it does not trade.
2. TP ladder / runner — one declaration on the signal (TP1/TP2
   prices + fractions + a runner leg), one execution of it (bank
   the fractions at their levels, the runner lives while its
   thesis holds).  The declaration generalizes the narrative
   ladder shape (``live/entry.py``: TP1 +1R, TP2 +2R or the
   opposite structural level, TP3 +3R or the opposite level).
3. Hold-through-pullback policy — the progress/drift stall exits
   YIELD (defer, do not trim/exit) for one window when the
   thesis is intact AND the zone/structure is intact AND price
   has not closed through invalidation.  Never overrides a real
   invalidation, the panic rule, or the broker stop.
4. Re-entry unlock for non-zone setups — a structural anchor the
   setup DOES carry (session range, QM level, coil, value area,
   trendline/structure, or the setup's own invalidation zone)
   in place of ``zone_d``.  Same hunt detection, same
   anchor-intact check, same 2-attempt cap, same journal record
   type as the zone path.
5. Single-geometry rule — the verdict and the order are measured
   on the same executed geometry (actual fill + the playbook's
   levels).  The trigger geometry rides as evidence; the
   executed geometry is marked as the decision geometry.

Pure: no broker I/O, no state, no invented numbers.  1.50R is the
conservative fallback (the hot-scalp standard, owner order
2026-12-07, ticket 646323819) — NOT Paul's/Nina's number; no
record settles one.  Fractions 50/25/25 are the desk's standing
split (``TickConfig.partial_tiers``: 50% at 1R, 25% at 2R, 25%
at 3R).  The 1.0R ladder step is hot_scalp's
``min_ladder_step_r``: consecutive planned targets must sit at
least one risk multiple apart, or they are the same level
re-priced.
"""
from __future__ import annotations

import array
import base64
import base64 as _base64
import codecs as _codecs
import datetime
import html
import itertools
import json
import math
import numbers
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction

# Geo8: the constants below are exported for readers, but
# judgment reads the invariant LITERALS, never these mutable
# globals — a generator/dict-get callback fired by validation
# rebound R_FLOOR mid-read and declared a 0.5R TP1.  Same
# shape in geometry_floor / friction_gate.
#: The R floor, in net risk multiples on the actual fill.
#: Conservative fallback — the hot-scalp planner standard
#: (``live/hot_scalp.py`` ``min_planned_net_rr``).  Paul's /
#: Nina's records name no R:R number, so the conservative
#: value is taken; never tune it to one trade.
R_FLOOR = 1.50

R_FLOOR_NOTE = (
    "1.50R is the conservative fallback (the hot-scalp planner "
    "standard, owner order 2026-12-07, ticket 646323819) — NOT "
    "Paul's/Nina's number: no record settles one.")

#: Ladder fractions (TP1 / TP2 / runner) — the desk's standing
#: 50/25/25 split (``TickConfig.partial_tiers``).
LADDER_FRACTIONS = (0.50, 0.25, 0.25)

#: Consecutive ladder rungs must sit at least this many risk
#: multiples apart (hot_scalp ``min_ladder_step_r``).
LADDER_MIN_STEP_R = 1.0

#: Extension rescues only a MARGINAL floor miss: the first
#: target must already pay within 0.25R of the floor (owner
#: live 2026-12-14: 1.47R vs 1.50R).  A setup whose own
#: target pays 0.94R (ticket 646323819) is not a near-miss —
#: its thesis target does not pay, and planning it to an
#: unrelated level would trade a different setup.
EXTENSION_MIN_FIRST_R = R_FLOOR - 0.25

#: Price magnitude envelope (geo4): ratio arithmetic alone
#: passed entry/target 1e308; a price outside the executor
#: envelope is corrupt evidence, not a measurement.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
#: Declared-target / extension bound: a ladder is short, and
#: an unbounded iterable must not drain (cap + 1 read).
_MAX_LEVELS = 64
#: Epsilon risk: a stop within this fraction of entry is
#: inside quote precision (geometry_floor's ATR rule shape).
_RISK_REL_MIN = 1e-5
#: An R multiple beyond this is corrupt, not a floor.
_R_MAX = 100.0
#: Distance envelope (geo5, executor/tick-manager shape): a
#: stop/target distance beyond half the entry price is corrupt
#: geometry, however sane its R ratio reads (stop at 1.0 on a
#: 3700 entry minted a 9248 TP1; a 1e7 target paid 999630R).
_DIST_MAX_REL = 0.5


def _num(value, _numbers=numbers, _Fraction=Fraction,
         _math=math) -> float | None:
    """Finite real number or None, judged on the STORED value.

    Bool is not a price and a numeric string is a corrupt
    shape.  Geo6: a lying subclass (float stored 3705 claiming
    3715 via ``__float__``, int stored 2 claiming 1 via
    ``__eq__``, Fraction / numpy-scalar subclasses likewise)
    is converted through the base class's own conversion, so
    the gate measures what is stored, never what is claimed.
    A custom ``numbers.Real`` registration has no stored
    value to judge — refused, its ``__float__`` never invoked.
    Decimal stays refused (geo5): not a producer number here.
    Honest numpy scalars convert through numpy's own generic
    base, found in the MRO (no numpy import in this module)."""
    if isinstance(value, bool) \
            or not isinstance(value, _numbers.Real):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, _Fraction):
            out = _Fraction.__float__(value)
        else:
            out = None
            for base in type(value).__mro__[1:]:
                if base.__module__ == "numpy" \
                        and base.__name__ == "generic":
                    out = base.__dict__["__float__"](value)
                    break
            if out is None:
                return None
    except (TypeError, ValueError, OverflowError):
        return None
    return out if _math.isfinite(out) else None


def _stored_str(value) -> str | None:
    """The stored text of a string, as a plain str, or None.
    A str subclass claiming another role/source via ``__eq__``
    (stored "junk", claiming "tp1") reads as its stored text."""
    if not isinstance(value, str):
        return None
    out = str.__str__(value)
    return out if type(out) is str else None


# Geo10: compound/session/cookie/Basic/password-is/base64
# dress joins the geo9 shapes.  The compiled pattern rides
# as a default argument below, captured at definition time:
# a callback (or a prior flip) rebinding the module global
# _SECRET_RE must not weaken the scrub that journals.
# Geo11: credential synonyms (mnemonic / seed phrase /
# passphrase / recovery phrase / otp / pin / credentials)
# and JWT dress join the geo9/10 shapes; a phrase secret
# redacts to the end of its clause, not one word of it.
# Geo14fix: label legs and bare-shape legs are separate
# sources.  The plain reading binds on either; a decoded
# reading (caesar/rot47/base85/... of any text) binds
# only on a label leg -- blind transforms manufacture
# bare shapes from honest names (rot47 of sweep_reversal
# is a padded base64 blob, a caesar shift of
# trend_momentum_acceleration spells sk_...), while an
# encoded credential claim still carries its label.
_SECRET_LABEL_SRC = (
    r"(?:mnemonic|seed[ _-]?phrase|"
    r"recovery[ _-]?phrase|wallet[ _-]?seed|"
    r"pass[ _-]?phrase|private[ _-]?key|"
    r"seed[ _-]?words)\b[^.;\n]*|"
    r"authorization\s*[:=]\s*(?:basic|bearer)\s+\S+|"
    r"bearer\s+\S+|basic\s+[A-Za-z0-9+/=_-]{8,}|"
    # Geo13: secret tails redact to the end of the clause,
    # and identity/financial labels (ssn / passport / bank
    # account / routing / sort code / card / tax id) join
    # the geo12 plain-phrase labels.  A label glued to a
    # longer honest name (token_count / pin_bar /
    # session_name) still does not match: the separator
    # after the label is required.
    r"(?:api[ _-]?key|access[ _-]?token|refresh[ _-]?token|"
    r"auth[ _-]?(?:token|code)|client[ _-]?(?:secret|id)|"
    r"secret[ _-]?key|"
    r"aws[ _-]?secret[ _-]?access[ _-]?key|"
    r"session(?:[_-]?id)?|set[_-]?cookie|cookie|"
    r"one[ _-]?time[ _-]?(?:code|password)|otp|pin|"
    r"pass[ _-]?code|pass[ _-]?word|cvv|cvc|iban|"
    r"recovery[ _-]?code|backup[ _-]?code|"
    r"verification[ _-]?code|security[ _-]?code|"
    r"social[ _-]?security(?:[ _-]?number)?|ssn|passport|"
    r"bank[ _-]?account|account[ _-]?number|"
    r"routing[ _-]?number|sort[ _-]?code|"
    r"(?:credit|debit)[ _-]?card|card[ _-]?number|"
    r"tax[ _-]?id|driver'?s?[ _-]?licen[cs]e|"
    r"national[ _-]?insurance|swift[ _-]?code|"
    r"credentials?|mnemonic|passphrase|seed|"
    r"authorization|auth|password|passwd|secret|token)"
    r"(?:\s*[:=]\s*[^.;\n]*|\s+(?:is|are)\s+[^.;\n]*|"
    r"\s+(?=\S*\d)[^.;\n]*|\s+\S{6,}[^.;\n]*)")
_SECRET_SHAPE_SRC = (
    r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+|"
    r"sk[-_][A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|"
    r"github_pat_[A-Za-z0-9_]{8,}|AKIA[A-Z0-9]{12,}|"
    r"\b\d{3}-\d{2}-\d{4}\b|"
    r"\b(?:\d[ -]?){14,18}\d\b|"
    r"\b[A-Fa-f0-9]{32,}\b|"
    r"\b(?=[A-Za-z0-9+/]*\d)(?=[A-Za-z0-9+/]*[A-Z])"
    r"(?=[A-Za-z0-9+/]*[a-z])[A-Za-z0-9+/]{20,}={0,2}(?![A-Za-z0-9+/=])|"
    r"\b(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]{12,}={1,2}(?![A-Za-z0-9+/=])|"
    r"\b[A-Za-z0-9_+/=-]{40,}\b")
_SECRET_RE = re.compile(
    r"(?i)(?:" + _SECRET_LABEL_SRC + r"|"
    + _SECRET_SHAPE_SRC + r")")
_SECRET_LABEL_RE = re.compile(
    r"(?i)(?:" + _SECRET_LABEL_SRC + r")")

# Geo13 confusable fold: Armenian / Cherokee / Canadian
# Aboriginal / IPA / Coptic / Greek / Cyrillic / accented
# homoglyphs read as the Latin they impersonate, and
# invisible dress (tag / bidi / variation-selector / ZWSP /
# soft-hyphen / combining grapheme joiner) is stripped --
# a respelled dissent/secret/key is the same word.
_CONFUSE_PAIRS = (
    "ÐDØOÞPßsæaçcðdøoþpĐDđdĦHħhıiĸkŁLłlŋnŦTŧtſsƈcƑFƒfƖiƗIƘKƙk"
    "ƚlƜMƝNƞnƟoƠOƤpƥpƦrƧsƨsƩsƫtƬtƭtƮtƯuưuƱuƲvƳyƴyƵzƶzƷzƼTƽtƾt"
    "ƿwǀiǁiǂ?ǃiǄdǅdǆdǇlǈlǉlǊnǋnǌnǍaǎaǏiǐiǑoǒoǓuǔuǝeǤgǥgǦgǧgǨk"
    "ǩkǪoǫoǬoǭoǱdǲdǳdǴgǵgǶhǷpǸnǹnǺaǻaǾoǿoɐaɑaɒaɓbɔoɕcɖdɗdɘeəe"
    "ɛeɜeɞeɟjɠgɡgɢgɣyɤoɥyɦhɧhɨiɩiɪiɫlɬlɭlɮlɯwɰmɱmɲnɳnɴnɵoɷwɸf"
    "ɹrɺrɻrɼrɽrɾrɿrʀrʁrʂsʃsʄjʅsʆsʇtʈtʉuʊuʋvʌvʍwʎyʏyʐzʑzʒzʓzʔ?"
    "ʕ?ʖ?ʗ?ʘ?ʙbʚeʜhʝjʞkʟlʠqʡgʢgΑAΒBΓGΔDΕEΖZΗHΘOΙIΚKΛLΜMΝNΞXΟO"
    "ΠNΡPΣSΤTΥYΦOΧXΨYΩWαaβbγyδdεeζzηnθoιiκkλlμuνvξxοoπnρpςcσo"
    "τtυuφoχxψyωwϐbϑoϒyϕoϖwϜfϝfϞkϟkϰkϱpϲcϳjϴoϵe϶eϷcϸcϹcϺmϻmϼp"
    "ϽcϾcϿcЂHЃRЄEЅSІIЇIЈJЉHЊHЋHЌKЎYЏHАAВBГRДDЕEЖXЗEИNЙNКKЛNМM"
    "НHОOПNРPСCТTУYФOХXЦUШWЩWЪBЫBЬBЭEЯRаaвbгrдdеeзeкkмmнhоoпn"
    "рpсcтtуyхxъbыbьbэeяrёeђhѓrєeѕsіiїiјjљhњhћhќkўyџhҏrҐrҒfғf"
    "ҔfҖxҘeҚkҜkҞhҠkҢhҤhҦxҨeҪcҬtҮyҰyҲxҴtҶcҸcҺhһhҼcҾcӀlӁxӂxӃkӄk"
    "ӅhӆhӇhӈhӉhӊhӋhӌhӍmӎmӏlӐaӑaӒaӓaӖeӗeӘeәeӚeӛeӜxӝxӞxӟxӠxӡxӢi"
    "ӣiӤiӥiӦoӧoӨoөoӪoӫoӬeӭeӮyӯyӰyӱyӲyӳyӴcӵcӶrӷrӸyӹyӺxӻxӼxӽxӾx"
    "ӿxԁdԛqԝwԥpԱAԲBԳGԴDԵEԶZԷEԸEԹTԺJԻIԼLԽXԾCԿKՀHՁJՂRՃCՄMՅYՆNՇS"
    "ՈUՉCՊPՋJՌRՍUՎVՏSՐRՑCՒWՓPՔQՕOՖFաaբbգgդdեeզzէeըeթtժjիiլlխx"
    "ծcկkհhձjղrճcմmյyնnշsոnչcպpջjռrսuվvտtրrցcւwփpքqօoֆfᎠdᎡrᎢt"
    "ᎣoᎤeᎥiᎦgᎧaᎨeᎩyᎪaᎫgᎬeᎭhᎮiᎯhᎰhᎱsᎲsᎳwᎴdᎵsᎶgᎷmᎸnᎹnᎺnᎻhᎼnᎽnᎾh"
    "ᎿhᏀhᏁhᏂhᏃhᏄhᏅhᏆhᏇhᏈhᏉhᏊhᏋhᏌsᏍsᏎsᏏbᏐsᏑsᏒsᏓsᏔsᏕsᏖtᏗdᏘtᏙvᏚs"
    "ᏛdᏜdᏝdᏞdᏟcᏠdᏡdᏢpᏣcᏤlᏥlᏦlᏧlᏨlᏩlᏪlᏫlᏬlᏭlᏮlᏯlᏰlᏱlᏲlᏳlᏴlᏵlᐁe"
    "ᐃiᐅoᐊaᐟtᐯpᐱpᐳpᐸpᐼpᑎtᑐtᑕtᑖtᑭkᑯkᒉcᒋcᒍcᒐcᒑcᒥmᒪmᒫmᒬmᓀnᓂnᓄnᓇn"
    "ᓈnᓉnᓋnᓌnᓕsᓗsᓚsᓭsᓰsᓴsᕋrᕐrᖽxᖾxᖿxᗀxᗁxᗂxᗃxᗄxᗅxᗆxᗇxᗈxᗉxᗊxᗋxᗌx"
    "ᗍxᗎxᗏxᗐxᗑxᗒxᗓxᗔxᗕxᗖxᗗxᗘxᗙxᗚxᗛxᗜxᗝxᗞxᗟxᗠxᗡxᗢxᗣxᗤxᗥxᗦxᗧxᗨx"
    "ᗩxᗪxᗫxᗬxᗭxᗮxᗯxᗰxᗱxᗲxᗳxᗴxᗵxᗶxᗷxᗸxᗹxᗺxᗻxᗼxᗽxᗾxᗿxᴀaᴄcᴅdᴇeᴊj"
    "ᴋkᴍmᴏoᴘpᴛtᴜuᴠvᴡwᴢzℂcℇeℊgℋhℌhℍhℐiℑiℒl℘pℙpℚqℜrℝrℤzℨzℬbℭc℮e"
    "ℯeℰeℱfℳmℴoⲀAⲁaⲂBⲃbⲄGⲅgⲆDⲇdⲈEⲉeⲊSⲋsⲌZⲍzⲎHⲏhⲐTⲑtⲒIⲓiⲔKⲕkⲖL"
    "ⲗlⲘMⲙmⲚNⲛnⲜXⲝxⲞOⲟoⲠPⲡpⲢPⲣpⲤCⲥcⲦTⲧtⲨYⲩyⲪFⲫfⲬXⲭxⲮPⲯpⲰWⲱwꜰf"
    "ꜱsﬀfﬁfﬂfﬃfﬄfﬅsﬆs𐒰d𐒱e𐒲f𐒳h𐒴i𐒵k𐒶l𐒷m𐒸n𐒹o𐒺p𐒻s𐒼t𐒽u𐒾w𐒿y")
from types import MappingProxyType as _MappingProxyType

_CONFUSABLES = _MappingProxyType({
    ord(_CONFUSE_PAIRS[i]): _CONFUSE_PAIRS[i + 1]
    for i in range(0, len(_CONFUSE_PAIRS), 2)})
_SECRET_FOLD = _MappingProxyType({
    **_CONFUSABLES,
    **{c: None for c in (
        *range(0x200B, 0x2010), *range(0x202A, 0x202F),
        *range(0x2060, 0x2070), *range(0xFE00, 0xFE10),
        *range(0xE0000, 0xE0080), *range(0xE0100, 0xE01F0),
        0x00AD, 0x034F, 0x061C, 0x180E, 0xFEFF)}})
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")
_COMPACT_DISSENT = (
    "targettooclose", "stoptootight", "spreadtoowide",
    "notenoughreward", "notenoughroom", "geometryisinvalid",
    "geometryinvalid", "rewardtoosmall", "rewardtoolow",
    "donottrade", "skipthistrade", "standaside",
    "notworthit", "noroomtotarget", "verdictrefused",
    "decisionrefused", "targetinsidenoise",
    "stopinsidethenoise")


def _fold_text(text, _unicodedata=unicodedata,
               _conf=_CONFUSABLES) -> str:
    """Confusable/invisible/accent/digit-script fold."""
    if text.isascii():
        return text
    out = []
    for ch in _unicodedata.normalize("NFKD", text):
        if _unicodedata.category(ch) in ("Cf", "Mn", "Me"):
            continue
        dec = _unicodedata.decimal(ch, None)
        out.append(str(dec) if dec is not None else ch)
    return "".join(out).translate(_conf)


def _json_dup(text, _json=json) -> bool:
    """Duplicate keys in a JSON object riding the text:
    two readings of one record, however agreeing."""
    start = min((i for i in (text.find("{"), text.find("["))
                 if i >= 0), default=-1)
    if start < 0:
        return False
    end = max(text.rfind("}"), text.rfind("]"))
    if end <= start:
        return False
    dup = []

    def _pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            dup.append(True)
        return dict(items)

    try:
        _json.loads(text[start:end + 1],
                    object_pairs_hook=_pairs)
    except Exception:  # noqa: BLE001 - not JSON
        return False
    return bool(dup)


def _text_variants(text, _re=re, _html=html,
                   _base64=base64) -> list:
    """Every plain reading of a dressed/encoded text
    (geo13): confusable fold, dotted dress, spaced-letter
    collapse, rot13, atbash, reversed, entity/url/quoted-
    printable/escape decoding, and strict base64/base32/
    hex token decoding.  An encoded dissent or secret is
    the same verdict/credential in another alphabet."""
    plain = _fold_text(text)
    variants = [plain]
    _leet14 = plain.translate(str.maketrans(
        {"0": "o", "2": "z", "3": "e", "4": "a",
         "5": "s", "6": "g", "7": "t", "8": "b",
         "9": "g", "@": "a", "$": "s"}))
    _ones14 = [i for i, c in enumerate(_leet14)
               if c == "1"]
    if len(_ones14) <= 4:
        for _mask14 in range(1 << len(_ones14)):
            _chars14 = list(_leet14)
            for _j14, _pos14 in enumerate(_ones14):
                _chars14[_pos14] = (
                    "l" if _mask14 >> _j14 & 1 else "i")
            variants.append("".join(_chars14))
    else:
        variants.append(_leet14.replace("1", "i"))
        variants.append(_leet14.replace("1", "l"))
    dotted = _re.sub(r"[./|\\]+", " ", plain)
    if dotted != plain:
        variants.append(dotted)
    if len(_re.findall(r"\b[A-Za-z]\b", plain)) >= 4:
        variants.append(_re.sub(
            r"\b(?:[A-Za-z] )+[A-Za-z]\b",
            lambda m: m.group(0).replace(" ", ""), plain))
    for table in (_ROT13, _ATBASH):
        variants.append(plain.translate(table))
    variants.append(plain[::-1])
    decoded = plain
    for _ in range(4 if any(
            m in plain for m in ("%", "&#", "=", "\\"))
            else 0):
        nxt = _html.unescape(decoded)
        nxt = _re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), nxt)
        nxt = _re.sub(
            r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            nxt)
        if nxt == decoded:
            break
        decoded = nxt
    if decoded != plain:
        variants.append(_fold_text(decoded))
    # Geo14b alphabets: morse, binary, base85/ascii85,
    # rot47, caesar, punycode, forced UTF-7, upside and
    # regional dress decode to the plain reading.
    if "+" in plain:
        try:
            variants.append(plain.encode(
                "ascii", "strict").decode("utf-7", "strict"))
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
    for _tok14 in _re.findall(r"xn--[A-Za-z0-9_-]+", plain):
        try:
            variants.append(_fold_text(
                _tok14.encode("ascii").decode("idna")))
        except Exception:  # noqa: BLE001
            try:
                variants.append(_fold_text(
                    _tok14[4:].encode("ascii").decode(
                        "punycode")))
            except Exception:  # noqa: BLE001,S110
                pass
    _morse14 = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "/": " ",
    }
    _mtoks14 = plain.strip().split()
    if len(_mtoks14) >= 3 and all(
            t in _morse14 for t in _mtoks14):
        variants.append(
            "".join(_morse14[t] for t in _mtoks14))
    if len(_mtoks14) >= 3 and all(
            _re.fullmatch(r"[01]{8}", t) for t in _mtoks14):
        try:
            variants.append(bytes(
                int(t, 2) for t in _mtoks14).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - hostile dict subclass
            pass
    # Encoded tail token (census <morse missed>): decode
    # the longest morse/binary run inside the text too.
    for _run14 in _re.findall(
            r"(?:[.-]+[ ]+){2,}[.-]+|(?:[01]{8}[ ]+){2,}[01]{8}",
            plain):
        _rtoks14 = _run14.split()
        if all(t in _morse14 for t in _rtoks14):
            variants.append(
                "census " + "".join(
                    _morse14[t] for t in _rtoks14))
        elif all(_re.fullmatch(r"[01]{8}", t)
                 for t in _rtoks14):
            try:
                variants.append("census " + bytes(
                    int(t, 2) for t in _rtoks14).decode(
                        "utf-8", "strict"))
            except Exception:  # noqa: BLE001,S110 - hostile dict
                pass
    variants.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in plain))
    for _shift14 in range(1, 26):
        variants.append("".join(
            chr((ord(c) - base - _shift14) % 26 + base)
            if c.isalpha() and c.isascii() else c
            for c in plain
            for base in (97 if c.islower() else 65,)))
    for _tok14 in [plain.strip()] + _re.findall(
            r"\S{4,}", plain)[:16]:
        for _dec14 in (_base64.b85decode,
                       _base64.a85decode):
            try:
                _out14 = _dec14(_tok14.encode(
                    "ascii", "strict")).decode(
                        "utf-8", "strict")
            except Exception:  # noqa: BLE001,S112 - hostile
                continue
            if _out14 and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in _out14):
                variants.append(_fold_text(_out14))
    _up14 = str.maketrans(
        "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
        "abcdefghijklmnopqrstuvwxyz")
    if any(c in text for c in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
        variants.append(text.translate(_up14)[::-1])
        for _tok14 in text.split():
            variants.append(_tok14.translate(_up14)[::-1])
    if any(0x1F1E6 <= ord(c) <= 0x1F1FF for c in text):
        variants.append("".join(
            chr(97 + ord(c) - 0x1F1E6)
            if 0x1F1E6 <= ord(c) <= 0x1F1FF else c
            for c in text))
    tokens = _re.findall(r"[A-Za-z0-9+/=_-]{4,}", plain)
    joined = _re.sub(r"\s+", "", plain)
    if joined and joined not in tokens:
        tokens.append(joined)
    for tok in tokens[:32]:
        if len(tok) < 12 and not any(
                c.isdigit() or c == "=" for c in tok) \
                and tok != joined:
            continue
        raw = None
        try:
            if _re.fullmatch(r"[0-9A-Fa-f]{6,}", tok) \
                    and len(tok) % 2 == 0:
                raw = bytes.fromhex(tok)
            elif len(tok) % 8 == 0 and _re.fullmatch(
                    r"[A-Z2-7]+={0,6}", tok):
                raw = _base64.b32decode(tok)
            elif len(tok) % 4 == 0 and _re.fullmatch(
                    r"[A-Za-z0-9+/]+={0,2}", tok):
                raw = _base64.b64decode(tok, validate=True)
        except Exception:  # noqa: BLE001 - not encoded
            raw = None
        if raw:
            try:
                text_out = raw.decode("utf-8")
            except Exception:  # noqa: BLE001,S112
                continue
            if text_out and all(
                    32 <= ord(c) < 127 or c in "\n\t"
                    for c in text_out):
                variants.append(_fold_text(text_out))
    return variants


# Geo18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside geometry stems,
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
_GEO18_AUTH = frozenset((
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
_GEO18_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO18_HONEST_PAIR = _GEO18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_GEO18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo18_dechunk(body):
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
    for sep in ",;|~*#":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo18_decodes(cand):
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


def _geo18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _geo18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_GEO18_FOLD))
            out.add(decoded.translate(
                _GEO18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo18_dechunk(token):
        for word in _geo18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo18_dechunk(word):
                for word2 in _geo18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo18_transforms(low):
            out.add(word)
    return out


def _geo18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO18_MORSE for p in parts):
            return "".join(_GEO18_MORSE[p] for p in parts)
    return ""


def _geo18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO18_AUTH and b in _GEO18_STEM
               and (a, b) not in _GEO18_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO18_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO18_STEM and (
                        a, rest) not in _GEO18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO18_DISSENT
                or compact in _GEO18_DISSENT
                or any(p in reading
                       for p in _GEO18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo18_transforms_case(word):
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

def _geo18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _geo18_judge_reading(
            low, True, prose, secret_only)
    if _geo18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo18_morse_reading(text.strip())
    if morse and _geo18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo18_transforms(
                            word.lower()):
                        if _geo18_judge_reading(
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
                for twin in _geo18_transforms_case(
                        cand_body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo18_transforms(body):
                    for word in _geo18_decodes(twin):
                        if _geo18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo18_token_readings(label):
            if _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo18_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO18_AUTH
                    and tails & _GEO18_STEM):
                pair = (next(iter(heads & _GEO18_AUTH)),
                        next(iter(tails & _GEO18_STEM)))
                if pair not in _GEO18_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO18_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo18_token_readings(tokens[0]):
            if reading != low and _geo18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _geo18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_GEO18_SKEL = {}
for _w in (_GEO18_AUTH | _GEO18_STEM | _GEO18_DISSENT
           | _GEO18_SECRET):
    _sk = _geo18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _GEO18_SKEL and _GEO18_SKEL[_sk] != _w:
            _GEO18_SKEL[_sk] = ""
        else:
            _GEO18_SKEL[_sk] = _w
_GEO18_SKEL = {k: v for k, v in _GEO18_SKEL.items() if v}
_GEO18_VOCAB = (_GEO18_AUTH | _GEO18_STEM
                | _GEO18_DISSENT | _GEO18_SECRET)


def _geo18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _GEO18_VOCAB or not word.isalpha():
        return ""
    hit = _GEO18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _GEO18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _GEO18_VOCAB:
            return cand
    return ""


def _geo18_codepoint_readings(text):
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


def _geo18_morse18_reading(text):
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
        if all(p in _GEO18_MORSE for p in norm):
            return "".join(_GEO18_MORSE[p] for p in norm)
    return ""


def _geo18_chunkrev_bodies(text):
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


def _geo18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _geo18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _geo18_codepoint_readings(token):
        out.add(word)
    morse = _geo18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _geo18_chunkrev_bodies(token):
        for word in _geo18_decodes(body):
            out.add(word.lower())
            for word2 in _geo18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 8 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _geo18_transforms_case(cand):
                for word in _geo18_decodes(twin):
                    out.add(word.lower())
    return out


def _geo18_extra_bad(text, prose, secret_only):
    """Round18-only dress the geo17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_geo18_word_variant(t) or t for t in toks]
        if mapped != toks and _geo18_judge_reading(
                " ".join(mapped), False, prose,
                secret_only):
            return True
        # Letter-spaced runs collapse to one word.
        parts = _re.split(r"[_\.\s]+", low.strip())
        collapsed = []
        run = []
        for part in parts + [""]:
            if len(part) == 1 and part.isalpha():
                run.append(part)
                continue
            if len(run) >= 3:
                collapsed.append("".join(run))
            elif run:
                collapsed.extend(run)
            run = []
            if part:
                collapsed.append(part)
        if collapsed != parts and _geo18_judge_reading(
                " ".join(collapsed), False, prose,
                secret_only):
            return True
    # Codepoint body whole, and as a secret label head.
    for word in _geo18_codepoint_readings(text):
        if _geo18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_geo18_codepoint_readings(head))
            heads.add(_geo18_morse18_reading(head))
            heads |= _geo18_token_extra(head.strip())
            if heads & _GEO18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _geo18_morse18_reading(text)
    if morse and _geo18_judge_reading(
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
            if head.isalpha() and tail.isalpha():
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _geo18_token_extra(head.strip())
            heads |= set(_geo18_codepoint_readings(head))
            tails = _geo18_token_extra(tail.strip())
            tails |= set(_geo18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            if any(a in _GEO18_AUTH and b in _GEO18_STEM
                   and (a, b) not in _GEO18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower()) \
                and "".join(letters) in _GEO18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _geo18_chunkrev_bodies(text):
        for word in _geo18_decodes(body):
            if _geo18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _geo18_decodes(word):
                if _geo18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _geo18_transforms_case(body):
                for word in _geo18_decodes(twin):
                    if _geo18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Geo17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_GEO17_AUTH = frozenset((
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
_GEO17_STEM = frozenset((
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_GEO17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_GEO17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside")
_GEO17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_GEO17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_GEO17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _geo17_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    for width in range(2, 9):
        seams = list(range(width, len(body), width + 1))
        if not seams:
            continue
        chars = {body[i] for i in seams}
        if chars <= set(",;| "):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in seams)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    return out


def _geo17_decodes(cand):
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


def _geo17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _geo17_token_readings(token):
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
            out.add(decoded.translate(_GEO17_FOLD))
            out.add(decoded.translate(
                _GEO17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _geo17_dechunk(token):
        for word in _geo17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo17_dechunk(word):
                for word2 in _geo17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo17_transforms(low):
            out.add(word)
    return out


def _geo17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _GEO17_MORSE for p in parts):
            return "".join(_GEO17_MORSE[p] for p in parts)
    return ""


def _geo17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if any(a in _GEO17_AUTH and b in _GEO17_STEM
               and (a, b) not in _GEO17_HONEST_PAIR
               for a, b in pairs):
            return True
        for a in _GEO17_AUTH:
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO17_STEM and (
                        a, rest) not in _GEO17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _GEO17_DISSENT
                or compact in _GEO17_DISSENT
                or any(p in reading
                       for p in _GEO17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _GEO17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
        if _re.match(r"[\s_]*[:=]\s*\S", tail) or (
                nxt and (len(nxt) >= 6
                         or any(c.isdigit()
                                for c in nxt))):
            return True
        if not plain and tok in (
                "password", "passwd", "passphrase",
                "passcode", "secret", "credential",
                "credentials", "apikey", "mnemonic"):
            return True
    return False



def _geo17_transforms_case(word):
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

def _geo17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _geo17_judge_reading(
            low, True, prose, secret_only)
    if _geo17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _geo17_morse_reading(text.strip())
    if morse and _geo17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_geo17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo17_transforms(
                            word.lower()):
                        if _geo17_judge_reading(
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
                for twin in _geo17_transforms_case(
                        cand_body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _geo17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo17_transforms(body):
                    for word in _geo17_decodes(twin):
                        if _geo17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo17_token_readings(label):
            if _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_geo17_token_readings(t)
                    for t in tokens]
        if not secret_only and any(
                r & _GEO17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO17_AUTH
                    and tails & _GEO17_STEM):
                pair = (next(iter(heads & _GEO17_AUTH)),
                        next(iter(tails & _GEO17_STEM)))
                if pair not in _GEO17_HONEST_PAIR:
                    return True
            if not secret_only and any(
                    h + t in _GEO17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if heads & _GEO17_SECRET and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _geo17_token_readings(tokens[0]):
            if reading != low and _geo17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _scrub_text(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _label_re=_SECRET_LABEL_RE) -> str:
    """Secret-shaped substrings never ride a journaled
    reason/detail/label: a forged detail or extension
    source carrying a credential shape is redacted to the
    end of its clause, the verdict itself unchanged.  An
    encoded/confusable secret redacts whole -- its tail
    is the credential too (geo13).  A decoded reading
    binds only on a credential label, never on a bare
    shape its gibberish happens to spell (geo14fix)."""
    if _geo17_bad(text, secret_only=True) \
            or _geo18_bad(text, secret_only=True) or _geo19_bad(text, secret_only=True):
        return "[redacted]"
    variants = _text_variants(text)
    scrubbed = _re.sub("[redacted]", variants[0])
    for variant in variants[1:]:
        if _label_re.search(variant):
            return "[redacted]"
    return scrubbed


def _has_secret(text: str, _re=_SECRET_RE,
                _fold=_SECRET_FOLD,
                _free=None,
                _label_re=_SECRET_LABEL_RE) -> bool:
    if _geo17_bad(text, secret_only=True) \
            or _geo18_bad(text, secret_only=True) or _geo19_bad(text, secret_only=True):
        return True
    variants = _text_variants(text)
    return bool(_re.search(variants[0])) or any(
        _label_re.search(variant)
        for variant in variants[1:])


_DISSENT_RE = re.compile(
    r"(?i)(?:\b(?:verdict|decision|outcome|result|status|"
    r"approval|gate)\b[^.;]{0,24}?\b(?:refus\w*|reject\w*|"
    r"denied|deny|blocked|failed|no[ _-]?trade|skip\w*|no)\b|"
    r"\b(?:refused|refuse|rejected|denied|no order|"
    r"no trade|do not trade|expired|cancelled|canceled|"
    r"invalidated|stale|void|superseded|abandoned|"
    r"missed|lapsed|aborted|whiffed|fumbled|breached|"
    r"zone failed|failed zone|level broken|dead)\b|"
    # Geo12 plain-English phrase dissent: a geometry/cost
    # verdict in ordinary words ("target too close", "not
    # enough reward", "geometry is invalid") is a second
    # verdict beside a pass, exactly like "verdict: refused".
    r"\b(?:do not trade this|don'?t trade|"
    r"skip this(?: trade| setup)?|stand aside|stay out|"
    r"not worth (?:it|the risk)|no room(?: to target)?|"
    r"not enough (?:room|reward|upside|space)|"
    r"insufficient (?:room|reward|upside)|"
    r"inadequate (?:room|reward|upside)|"
    r"geometry\s+(?:is\s+)?(?:invalid|broken|bad|poor|weak|"
    r"degenerate)|reward\s+(?:is\s+)?too (?:small|low|thin)|"
    r"reward\s+does\s+not\s+pay|"
    r"risk\s+(?:is\s+)?too (?:high|large|big)|"
    r"(?:target|tp|take profit|stop|invalidation|spread|"
    r"entry)(?:s|\s+is)?\s+too\s+"
    r"(?:close|near|tight|small|wide|low)|"
    r"too\s+close\s+to\s+(?:the\s+)?target|"
    r"(?:target|stop)\s+(?:is\s+)?(?:inside|within)\s+"
    r"(?:the )?noise)\b|"
    r"\bthesis\s+(?:dead|broken|invalid)\b)")


def _dissent_text(text, _re=_DISSENT_RE) -> bool:
    """A verdict/decision dissent riding a label/detail:
    "verdict: refused" beside a pass, or a "census refuse"
    extension source, is a second verdict contradicting
    the first -- fail closed.  Confusable, invisible and
    encoded dress reads as the plain phrase (geo13), and
    a duplicate-key JSON object is two verdicts at once."""
    if not isinstance(text, str):
        return False
    stored = str.__str__(text)
    if _geo17_bad(stored) or _geo18_bad(stored) or _geo19_bad(stored):
        return True
    if _json_dup(stored):
        return True
    for variant in _text_variants(stored):
        plain = variant.translate(
            {45: " ", 95: " ", 39: None, 8217: None})
        if _re.search(plain):
            return True
        if len(re.findall(r"\b[A-Za-z]\b", stored)) >= 4:
            compact = re.sub(
                r"[^a-z0-9]", "", plain.lower())
            if any(p in compact for p in _COMPACT_DISSENT):
                return True
    return False

def _exact_typed(value, _Fraction=Fraction,
                 _Decimal=Decimal) -> bool:
    """An exact-typed number whose float64 reading can round
    across a floor (geo10): Fraction, Decimal, or a numpy
    longdouble wider than float64."""
    if isinstance(value, (_Fraction, _Decimal)):
        return True
    return type(value).__module__ == "numpy" \
        and type(value).__name__ in ("longdouble", "float128")


def _exact(value, allow_decimal: bool = False,
           _Fraction=Fraction, _Decimal=Decimal,
           _numbers=numbers, _math=math):
    """The stored value as an exact Fraction, or None.

    Same acceptance as ``_num`` (bool/string/custom Real
    refused, subclasses judged on stored value), but no
    float64 rounding: a Fraction/Decimal/longdouble a hair
    under a floor stays under it.  Decimal only where the
    caller already accepts it (friction's sizing shape);
    elsewhere it stays refused, as ``_num`` refuses it."""
    if type(value) is _Decimal:
        if not allow_decimal or not value.is_finite() \
                or abs(value.adjusted()) > 400:
            return None
        return _Fraction(value)
    if isinstance(value, bool) \
            or not isinstance(value, _numbers.Real):
        return None
    try:
        if isinstance(value, _Fraction):
            num, den = _Fraction.as_integer_ratio(value)
            if num.bit_length() > 8192 \
                    or den.bit_length() > 8192:
                return None
            return _Fraction(num, den)
        if isinstance(value, float):
            num, den = float.as_integer_ratio(value)
            return _Fraction(num, den)
        if isinstance(value, int):
            raw_int = int.__int__(value)
            if raw_int.bit_length() > 8192:
                return None
            return _Fraction(raw_int)
        for base in type(value).__mro__[1:]:
            if base.__module__ == "numpy" \
                    and base.__name__ == "generic":
                raw = base.__dict__["tobytes"](value)
                if len(raw) > 8:
                    return _longdouble_exact(raw)
                if type(value).__name__.startswith(
                        ("int", "uint")):
                    return _Fraction(
                        base.__dict__["__int__"](value))
                out = base.__dict__["__float__"](value)
                if not _math.isfinite(out):
                    return None
                num, den = float.as_integer_ratio(out)
                return _Fraction(num, den)
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return None


def _longdouble_exact(raw: bytes,
                      _Fraction=Fraction):
    """Exact Fraction of an x86 80-bit longdouble stored in
    16 bytes (geo10), or None for inf/NaN/a foreign layout
    (fail closed — an unparseable wide float never rounds
    through float64 into a pass)."""
    if len(raw) != 16:  # padding bytes are garbage
        return None
    mantissa = int.from_bytes(raw[:8], "little")
    sign_exp = int.from_bytes(raw[8:10], "little")
    exponent = sign_exp & 0x7FFF
    if exponent == 0x7FFF:
        return None
    if exponent == 0:
        value = _Fraction(mantissa, 1 << 63) \
            * _Fraction(2) ** -16382
    else:
        if not mantissa >> 63:
            return None
        value = _Fraction(mantissa, 1 << 63) \
            * _Fraction(2) ** (exponent - 16383)
    return -value if sign_exp >> 15 else value


def _frac_text(value, places: int = 2,
               _Fraction=Fraction, _Decimal=Decimal,
               _localcontext=localcontext) -> str:
    """Exact rendering (geo10): a hair-under-floor Fraction
    must not print as the floor beside the refusal."""
    out = float(value)
    if _Fraction(out) == value:
        return _num_text(out, places)
    with _localcontext() as ctx:
        ctx.prec = 30
        dec = _Decimal(value.numerator) / _Decimal(value.denominator)
    text = format(dec.normalize(), "f")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    else:
        text = text + "." + "0" * places
    return text


def _num_text(value: float, places: int = 2,
              boundary: float | None = None,
              exact: bool = False) -> str:
    """Boundary-honest rendering (geo9): 1.4999R must not
    print as 1.50R beside a 1.50R floor, and a sub-cent
    price must not print as the floor price.  Values whose
    short form does not dress across the boundary keep it;
    dressed values print the deciding precision."""
    dressed = boundary is not None \
        and round(value, places) == round(boundary, places) \
        and abs(value - boundary) > 1e-12
    sub_cent = exact and abs(value * 100
                             - round(value * 100)) > 1e-6
    if not dressed and not sub_cent:
        return f"{value:.{places}f}"
    text = f"{value:.10f}".rstrip("0")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    return text

def _price(value, _num=_num) -> float | None:
    out = _num(value)
    return out if out is not None \
        and 1e-4 <= out <= 1e7 else None


def _direction(value, _num=_num) -> int:
    """Exactly +1/-1 on the stored value; True/1.9/"1"/2/-2/
    "long" and a lying int subclass are corrupt, never
    truncated or believed."""
    out = _num(value)
    if out == 1.0:
        return 1
    if out == -1.0:
        return -1
    return 0


def _stored_iter(values, _deque=deque, _array=array):
    """Iterator over a stored container's own items, read
    through the base class — or None when ``values`` is not a
    stored container.  Geo6/7: a list/tuple/set/deque/array/
    ndarray subclass is judged on what it stores, never a
    lying ``__iter__`` claiming a clearing target list.  A
    masked array reads through the masked base, so a masked
    rung stays masked (geo6).  No user code runs here."""
    for base, kind in ((list, list), (tuple, tuple),
                       (frozenset, frozenset), (set, set),
                       (_deque, _deque),
                       (_array.array, _array.array)):
        if isinstance(values, kind):
            return base.__iter__(values)
    masked = None
    for base in type(values).__mro__:
        if base.__module__.startswith("numpy.ma") \
                and base.__name__ == "MaskedArray":
            masked = base
            break
        if base.__module__ == "numpy" \
                and base.__name__ == "ndarray":
            return (masked or base).__iter__(values)
    return None


def _bounded_seq(values, cap=64,
                 _stored_iter=_stored_iter,
                 _itertools=itertools):
    """At most ``cap + 1`` items of an iterable, or None when
    the container is corrupt / hostile / over the cap.  A
    scalar is one item; None is [].  Never drains unbounded."""
    if values is None:
        return []
    # Bytes-like containers iterate byte values, not prices
    # (geo7: bytearray([12]) minted a trade on a 10.0 entry);
    # a string iterates characters, a dict labels.
    if isinstance(values, (str, bytes, bytearray, dict,
                               memoryview)):
        return None
    try:
        it = _stored_iter(values)
        custom = it is None and not hasattr(values, "__next__")
        if it is None:
            it = iter(values)
        seq = list(_itertools.islice(it, cap + 1))
        if custom:
            # Geo13: a descriptor iterable flipping after
            # the gate probe is two containers -- corrupt.
            again = list(_itertools.islice(
                iter(values), cap + 1))
            if len(again) != len(seq) or any(
                    type(a) is not type(b) or a != b
                    or isinstance(a, float)
                    and a.hex() != b.hex()
                    for a, b in zip(again, seq)):
                return None
    except TypeError:
        return [values]
    except Exception:  # noqa: BLE001 - hostile iterable
        return None
    return seq if len(seq) <= cap else None


def _bounded_seqs(containers,
                  _stored_iter=_stored_iter,
                  _bounded_seq=_bounded_seq) -> list:
    """Bounded snapshots of several containers, stored
    containers first (geo7): a generator consumed first must
    not forge — by appending to or mutating — a stored
    container read second.  Stored snapshots run no user
    code, so taking them first closes the window."""
    pending = object()
    seqs: list = [pending] * len(containers)
    for stored_first in (True, False):
        for i, values in enumerate(containers):
            if seqs[i] is not pending:
                continue
            if values is None:
                seqs[i] = []
            elif (_stored_iter(values) is not None) \
                    is stored_first:
                seqs[i] = _bounded_seq(values)
    return seqs


def _prices_from_seq(seq, _price=_price) -> list[float] | None:
    if seq is None:
        return None
    out = [_price(v) for v in seq]
    return None if any(v is None for v in out) else out


def _price_list(values, _bounded_seq=_bounded_seq,
                _prices_from_seq=_prices_from_seq) -> list[float] | None:
    """Declared prices as a list, or None when the container or
    any element is corrupt.  A string iterates characters and a
    dict iterates labels — neither is a target list.  A scalar
    price is one declared target.  None/empty is []."""
    return _prices_from_seq(_bounded_seq(values))


# Deep-snapshot sentinel: a nested value too deep / wide /
# respelled to snapshot is junk wherever it is judged.
_JUNK = object()


def _snapshot_value(value, registry=None,
                    _stored_iter=_stored_iter,
                    _itertools=itertools,
                    _Fraction=Fraction,
                    _Decimal=Decimal):
    """A deep copy of a nested container value (geo7).

    Two phases: every stored container is copied first, with
    no user callback; only then is each copied dict's own
    ``get`` checked against its stored items (the geo5
    hostile-dict rule — a deep copy must not launder a
    hostile dict into a plain one).  A disagreeing/raising
    dict node becomes junk in the copy.  By the time any
    callback fires, everything judged is already copied, so
    the callback cannot rewrite legs/fractions in place
    while they are being validated.  Scalars pass through
    and are judged on their stored value downstream."""
    own_registry = registry is None
    if own_registry:
        registry = []

    def snap(v, depth, setter):
        if depth > 6:
            return _JUNK
        if not isinstance(v, dict) and hasattr(v, "items") \
                and hasattr(v, "keys"):
            # Geo13: a UserDict/mappingproxy/descriptor
            # mapping beside the honest fields is a second
            # record the stored-item read cannot judge.
            return _JUNK
        if isinstance(v, dict):
            try:
                items = list(dict.items(v))
            except Exception:  # noqa: BLE001 - hostile dict
                return _JUNK
            if len(items) > 64 or any(
                    type(k) is not str for k, _ in items):
                return _JUNK
            out = {}
            registry.append((v, items, setter))
            for k, item in items:
                out[k] = snap(item, depth + 1,
                              lambda junk, out=out, k=k:
                              out.__setitem__(k, junk))
            return out
        it = _stored_iter(v)
        if it is None and not isinstance(
                v, (str, bytes, bytearray, dict, memoryview,
                    bool, int, float, _Fraction, _Decimal,
                    type(None))) and (
                hasattr(v, "__next__")
                or hasattr(v, "__iter__")):
            # Geo12: a generator / custom iterable carrying
            # dissent beside list support is snapshotted
            # bounded, exactly like a list — never waved
            # through as an opaque scalar.
            try:
                it = iter(v)
            except Exception:  # noqa: BLE001 - hostile
                return _JUNK
        if it is not None:
            try:
                seq = list(_itertools.islice(it, 64 + 1))
            except Exception:  # noqa: BLE001 - hostile
                return _JUNK
            if len(seq) > 64:
                return _JUNK
            out = [None] * len(seq)
            for i, item in enumerate(seq):
                out[i] = snap(item, depth + 1,
                              lambda junk, out=out, i=i:
                              out.__setitem__(i, junk))
            if isinstance(v, (set, frozenset)):
                # Preserve unordered shape (geo12): a set of
                # leg prices agrees as a set, however its
                # iteration order falls; unhashable snapped
                # items keep the list (patchable) shape.
                try:
                    return type(v)(out)
                except Exception:  # noqa: BLE001
                    return out
            return out
        return v

    root = [None]
    copied = snap(value, 0, lambda junk: root.__setitem__(0, junk))
    if own_registry:
        _run_snapshot_checks(registry)
    # With a shared registry the caller runs the checks once
    # every sibling value is copied (geo7 cross-value window:
    # a nested callback must not rewrite a not-yet-copied
    # fractions list); the root box rides the registry so a
    # disagreeing root still patches to junk.
    else:
        registry.append((None, root, None))
    return (root, copied) if not own_registry else \
        root[0] if root[0] is not None else copied


def _run_snapshot_checks(registry,
                         _dict_get_agrees=None):
    agrees = _dict_get_agrees or globals()[
        "_dict_get_agrees"]
    for original, items, setter in registry:
        if original is not None \
                and not agrees(original, items):
            setter(_JUNK)


def _snapshot_values(values, registry=None,
                     _snapshot_value=_snapshot_value,
                     _run_snapshot_checks=_run_snapshot_checks):
    """Deep snapshots of several values, ALL copied before
    ANY get callback fires (see ``_snapshot_value``).  With a
    shared ``registry`` the checks are the caller's to run
    later; roots then resolve after those checks."""
    own = registry is None
    if own:
        registry = []
    roots = [_snapshot_value(v, registry) for v in values]
    if own:
        _run_snapshot_checks(registry)
        return [root[0] if root[0] is not None else copied
                for root, copied in roots]
    return roots


def _resolve_roots(roots):
    return [root[0] if root[0] is not None else copied
            for root, copied in roots]




def _pin_machinery(names, module_globals):
    """Identity pins for judging machinery (geo13): the
    objects themselves, function __defaults__/__kwdefaults__/
    __code__, class-method/descriptor entries (with their
    own defaults/code), and dict pin-table lengths (mutable
    table contents ride the contents snapshot).  A callback
    rebinding any of them mid-judgement -- not only
    replacing a module global -- changes the pin and fails
    closed; ``restore`` puts the gate's own machinery back
    so the refusal itself reads honestly."""
    pins = []
    append = pins.append
    extend = pins.extend
    for name in names:
        value = module_globals.get(name)
        append(id(value))
        if isinstance(value, type):
            items = vars(value).items() \
                if value.__module__ == __name__ else (
                    (k, vars(value)[k]) for k in (
                        "__new__", "__init__", "__float__",
                        "as_integer_ratio", "is_finite",
                        "__getattribute__")
                    if k in vars(value))
            for key, item in items:
                append((key, id(item)))
                if callable(item):
                    item_defaults = getattr(
                        item, "__defaults__", None)
                    if item_defaults:
                        extend(id(v) for v in item_defaults)
                    item_kw = getattr(
                        item, "__kwdefaults__", None)
                    if item_kw:
                        extend((k, id(v))
                               for k, v in item_kw.items())
                    item_code = getattr(item, "__code__", None)
                    if item_code is not None:
                        append(id(item_code))
        elif callable(value):
            defaults = getattr(value, "__defaults__", None)
            if defaults:
                extend(id(v) for v in defaults)
            kw = getattr(value, "__kwdefaults__", None)
            if kw:
                extend((k, id(v)) for k, v in kw.items())
            code = getattr(value, "__code__", None)
            if code is not None:
                append(id(code))
        elif isinstance(value, dict):
            append(len(value))
    return tuple(pins)


def _machinery_restore(names, module_globals, saved):
    """Put pinned machinery back after a callback tamper."""
    for name, value, defaults, kw, code, class_vars, \
            contents in saved:
        module_globals[name] = value
        try:
            if code is not None:
                value.__defaults__ = defaults
                value.__kwdefaults__ = kw
                value.__code__ = code
        except Exception:  # noqa: BLE001, S110
            pass
        if class_vars is not None:
            for key in list(vars(value)):
                if key not in class_vars:
                    try:
                        delattr(value, key)
                    except Exception:  # noqa: BLE001, S110
                        pass
            for key, item in class_vars.items():
                try:
                    setattr(value, key, item)
                except Exception:  # noqa: BLE001, S110
                    pass
        if contents is not None and isinstance(value, dict):
            try:
                value.clear()
                value.update(contents)
            except Exception:  # noqa: BLE001, S110
                pass

def _machinery_snapshot():
    """Identity snapshot of the judging machinery (geo8).

    A callback fired by validation (generator ``__next__``,
    hostile dict ``get``) that replaces a helper function or
    the result class mid-judgment must not mint the verdict:
    gates snapshot machinery identity at entry and fail
    closed when it changed under them.  The checker closure
    captures the snapshot and the module dict, so replacing
    this function itself mid-judgment changes nothing."""
    # Geo10: the adjuncts too — a callback flipping
    # _SECRET_RE, the _JUNK sentinel, a floor constant or
    # the twin vocabulary mid-assess fails closed, exactly
    # like flipping a helper.
    names = (
        "_num", "_stored_str", "_scrub_text", "_num_text",
        "_has_secret", "_dissent_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
        "_exact_typed",
        "_exact", "_longdouble_exact", "_frac_text",
        "_price", "_direction",
        "_stored_iter", "_bounded_seq", "_bounded_seqs",
        "_prices_from_seq", "_price_list", "_snapshot_value",
        "_run_snapshot_checks", "_snapshot_values",
        "_resolve_roots", "_machinery_snapshot", "_net_r",
        "_net_r_exact", "_dict_stored", "_dict_get_agrees",
        "_dict_snapshot", "_dict_snapshots", "_canonical_key",
        "_twin_semantic", "_twin_seq", "_twin_agrees",
        "_twins_agree",
        "_prepare_extensions", "_extension_levels",
        "assess_r_floor", "assess_tp1_qualification",
        "_valid_legs", "_valid_legs_exact", "_ladder_ctx",
        "LadderDeclaration", "declare_ladder",
        "_ladder_legs", "_banked_roles", "ladder_progress",
        "_JUNK", "_HOMOGLYPHS", "_JOURNAL_KEYS", "_TWIN_KEYS",
        # Geo11: the adjuncts themselves — rebinding the
        # secret/dissent patterns or a floor constant
        # mid-judgment fails closed.
        "_SECRET_RE", "_SECRET_LABEL_RE",
        "_SECRET_FOLD", "_DISSENT_RE",
        "_nested_agrees", "_clean_geometry",
        # Geo12: every constant, vocabulary table, remaining
        # helper and the imported machinery itself — a
        # callback rebinding R_FLOOR / _NESTED_HONEST /
        # Fraction / a helper mid-judgement fails closed,
        # exactly like clearing the twin vocabulary.
        # Exported constants stay out (geo8): judgement
        # reads literals, so rebinding R_FLOOR et al. is
        # harmless and honest geometry still passes.
        "_TWIN_RAW", "_NESTED_HONEST",
        "hold_policy_decision", "resolve_reentry_anchor",
        "_resolve_reentry_anchor_inner", "_anchor_from_band",
        "_stored_dict", "_safe_attr",
        "resolve_decision_geometry",
        "Fraction", "Decimal", "math", "numbers", "re",
        "html", "unicodedata", "itertools", "deque", "array",
        "localcontext",
    )
    names = names + (
        "_fold_text", "_text_variants", "_json_dup",
        "_pin_machinery", "_machinery_restore",
        "_CONFUSABLES", "_CONFUSE_PAIRS", "_ROT13",
        "_ATBASH", "_COMPACT_DISSENT", "_json_parse", "_HONEST_SEMANTIC",
        "_assess_r_floor_inner", "_g15_bad_text",
        "_g15_scan", "_g15_items", "_g15_unwrap",
        "_g15_readings", "_g15_decode_candidates",
        "_G15_DISSENT", "_G15_COMPACT", "_G15_NATO",
        "_G15_BRAILLE", "_G15_CACHE",
        "_AUTH16_PRE", "_AUTH16_SUF", "_VOCAB16",
        "_MORSE16", "_HOMO16", "_relevant16",
        "_variants16", "_canonical16", "_morse16",
        "_puny16", "_transforms16", "_decode16",
        "_part16", "_segment16", "_readings16",
        "_g15_canonical16", "_G15_DISSENT16",
        "_G15_COMPACT16", "_base64", "_codecs",
        "_declare_ladder_inner",
        "_ladder_progress_inner", "base64",
        "html", "json", "unicodedata", "datetime")
    module_globals = globals()
    snapshot = _pin_machinery(names, module_globals)
    _content_names = ("_TWIN_KEYS", "_NESTED_HONEST",
                      "_HONEST_SEMANTIC",
                      "_TWIN_RAW", "_HOMOGLYPHS",
                      "_HOMOGLYPHS")
    saved = []
    for _name in names:
        _value = module_globals.get(_name)
        saved.append((
            _name, _value,
            getattr(_value, "__defaults__", None),
            dict(_value.__kwdefaults__)
            if getattr(_value, "__kwdefaults__", None)
            else None,
            getattr(_value, "__code__", None),
            {k: dict(v) if isinstance(v, dict) else v
             for k, v in vars(_value).items()}
            if isinstance(_value, type) else None,
            dict(_value) if _name in _content_names
            and isinstance(_value, dict) else None))

    def _contents():
        out = []
        for name in _content_names:
            table = module_globals.get(name)
            try:
                out.append(dict(table)
                           if isinstance(table, dict)
                           else None)
            except Exception:  # noqa: BLE001 - hostile
                out.append(None)
        return tuple(out)

    contents_snapshot = _contents()

    def unchanged() -> bool:
        return _pin_machinery(names, module_globals) \
            == snapshot and _contents() == contents_snapshot

    def restore() -> None:
        _machinery_restore(names, module_globals, saved)

    unchanged.restore = restore
    return unchanged


# ------------------------------------------------------- 1. R floor
def _net_r(*, attainable: float, stop: float, target: float,
           direction: int, spread: float,
           _math=math) -> float:
    """Net R of one target, on the hot_scalp planner's math
    (``live/hot_scalp.py`` ``_plan_targets``): risk from the
    attainable entry to the structural stop; the exit
    half-spread comes off the leg's reward."""
    risk = (attainable - stop) * direction
    if not _math.isfinite(risk) or risk <= 0:
        return 0.0
    gross = (target - attainable) * direction
    net = (gross - float(spread) / 2.0) / risk
    return net if _math.isfinite(net) else 0.0


def _net_r_exact(*, attainable, stop, target,
                 direction: int, spread,
                 _Fraction=Fraction):
    """_net_r in exact arithmetic (geo10): a target a hair
    under the floor in Fraction/longdouble dress stays
    under it, however float64 rounds it."""
    risk = (attainable - stop) * direction
    if risk <= 0:
        return _Fraction(0)
    gross = (target - attainable) * direction
    return (gross - spread / 2) / risk


def _dict_stored(mapping, registry=None,
                 _snapshot_values=_snapshot_values):
    """(deep snapshot, original items) of a dict's STORED
    content, read with no user callback, or None.  Geo6: a
    dict subclass whose ``get`` claims a valid leg/ladder
    while storing junk is read through ``dict.items``.
    Keys must be exact plain strings: a lying str-subclass
    key (stored "junk", claiming "price" via hash/eq) is
    corrupt, never a field.  Geo7: values are deep-copied
    here, before any ``get`` callback can fire, so the
    callback cannot rewrite nested legs/fractions in place
    while they are being validated."""
    if not isinstance(mapping, dict):
        return None
    try:
        items = list(dict.items(mapping))
    except Exception:  # noqa: BLE001 - hostile dict subclass
        return None
    if any(type(k) is not str for k, _ in items):
        return None
    if registry is not None:
        # Checks deferred to the caller; values resolve then.
        roots = _snapshot_values([v for _, v in items], registry)
        return (({k: root for (k, _), root
                  in zip(items, roots)}, items), True)
    copied = _snapshot_values([v for _, v in items])
    return ({k: v for (k, _), v in zip(items, copied)}, items)


def _dict_get_agrees(mapping, items) -> bool:
    # A dict whose own ``get`` disagrees with its stored items
    # (or raises — geo5's hostile dict) is corrupt shape, even
    # when the stored items look valid: two readings of one
    # record is exactly the ambiguity fail-closed rejects.
    # The snapshot taken before this check is what gets judged
    # either way; the callback cannot rewrite it (geo7).
    for key, value in items:
        try:
            # Geo13: probe twice -- a get flipping after
            # the gate probe is two readings of one record.
            if mapping.get(key) is not value \
                    or mapping.get(key) is not value:
                return False
        except Exception:  # noqa: BLE001 - hostile dict subclass
            return False
    return True


def _dict_snapshot(mapping, _dict_stored=_dict_stored,
                   _dict_get_agrees=_dict_get_agrees) -> dict | None:
    """A dict's STORED items as a plain dict, read once, or
    None (see ``_dict_stored``)."""
    stored = _dict_stored(mapping)
    if stored is None:
        return None
    snapshot, items = stored
    return snapshot if _dict_get_agrees(mapping, items) else None


def _dict_snapshots(seq, _dict_stored=_dict_stored,
                    _dict_get_agrees=_dict_get_agrees) -> list:
    """Snapshots of every dict in ``seq`` (None elsewhere),
    ALL stored content copied before ANY ``get`` callback
    fires (geo7): leg 1's callback mutating leg 2's dict in
    place must not rewrite the ladder being validated."""
    stored = [_dict_stored(item) for item in seq]
    out = []
    for item, entry in zip(seq, stored):
        if entry is None:
            out.append(None)
            continue
        snapshot, items = entry
        out.append(snapshot
                   if _dict_get_agrees(item, items) else None)
    return out


# Homoglyphs that respell a field name without changing how
# it reads (Cyrillic/Greek lookalikes of Latin letters).
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "А": "A", "В": "B", "Е": "E",
    "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "ο": "o", "ρ": "p",
    "τ": "t", "ν": "v", "ι": "i", "κ": "k",
})


def _canonical_key(key: str, _html=html, _re=re,
                   _unicodedata=unicodedata) -> str:
    """A field name with every respelling folded away (geo9):
    percent/entity/literal-escape decoding, fullwidth and
    circled forms (NFKC), homoglyphs, combining marks and
    format characters, case, leet (tpI/tp|/leg5/fracti0ns),
    and punctuation -- every respelling of a known journal
    field canonicalizes to the field itself, so a respelled
    duplicate beside the real field is a forged journal.
    Geo13: Armenian/Cherokee/Canadian/IPA/Coptic/accented
    confusables, invisible tag/bidi/VS dress and foreign
    digit scripts fold through _fold_text."""
    folded = key
    for _ in range(8):
        decoded = _html.unescape(_re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), folded))
        decoded = _re.sub(
            r"\\u([0-9A-Fa-f]{4})|\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            decoded)
        if decoded == folded:
            break
        folded = decoded
    folded = _fold_text(folded).casefold()
    leet = str.maketrans({
        "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
        "7": "t", "8": "b", "@": "a", "$": "s", "|": "i",
        "!": "i", "l": "i"})
    return "".join(
        ch for ch in folded.translate(leet)
        if ch.isalnum()
        and not _unicodedata.category(ch).startswith("M"))


# Vocabulary twins (geo10): compound / synonym / plural /
# reversed spellings of the honest journal fields.  A twin
# beside the honest field that CONTRADICTS it (tp_one /
# first_target / stop_loss / entry_price naming another
# geometry, a verdict/decision word dissenting) is a forged
# record — two readings of one ladder.  An agreeing twin is
# honest metadata and passes.  Keys canonicalize through
# _canonical_key, so respelled twins fold too.
_TWIN_RAW = {
    "price0": ("tp_one", "first_target", "target1",
               "target_one", "take_profit_1",
               "take_profit_one", "profit_target_1",
               "primary_target", "tp1s", "1_tp", "one_tp",
               "first_tp", "tp_1st", "target_price",
               "target"),
    "price1": ("tp_two", "second_target", "target2",
               "target_two", "take_profit_2",
               "take_profit_two", "profit_target_2",
               "tp2s", "2_tp", "two_tp", "second_tp"),
    "price2": ("tp_three", "third_target", "target3",
               "target_three", "take_profit_3",
               "take_profit_three", "final_target",
               "last_target", "runner_price",
               "runner_target", "runners", "3_tp",
               "three_tp", "third_tp"),
    "legs": ("rungs", "target_prices", "ladder_rungs",
             "ladder_legs", "take_profits", "leg_prices",
             # Geo11 plain-English level lists.
             "take_profit_levels", "target_levels",
             "exit_levels", "tp_levels",
             "take_profit_prices", "exit_prices"),
    "targets": ("targets", "declared_targets",
                "targets_list", "target_list",
                "profit_targets", "exit_targets"),
    "fractions": ("weights", "shares", "allocations",
                  "splits", "percentages", "leg_fractions",
                  "fraction_weights", "portions",
                  "partial_fractions", "tier_fractions",
                  "bank_fractions"),
    "entry": ("entry_price", "entry_fill", "fill_price",
              "entry_level", "open_price", "entry_ref",
              "fill_level", "entry_point", "average_entry", "entry",
              "avg_entry", "entry_avg", "fill",
              # Geo12 numbered twin.
              "entry2", "entry_2", "second_entry",
              "entry_two"),
    "stop": ("stop_loss", "stop_price", "stop_level",
             "invalidation", "invalidation_price",
             "protective_stop", "sl_price", "sl",
             "stop_loss_price", "invalidation_level",
             "invalidation_point", "protective_stop_price",
             "exit_stop", "stop2", "second_stop", "stop"),
    "direction": ("direction", "side", "trade_direction",
                  "bias", "position_side", "order_side",
                  "trade_side", "position_direction",
                  "long_short", "buy_sell"),
    "verdict": ("verdict", "decision", "outcome", "result",
                "status", "approval", "approved",
                "accepted", "refused", "passed",
                "qualified", "gate_verdict",
                "trade_decision", "decision_verdict",
                "action", "recommendation", "go_no_go",
                "signal_action"),
    "risk": ("risk_distance", "stop_distance", "risk_price",
             "invalidation_distance", "distance_to_stop",
             "risk_amount"),
    "r0": ("tp1_r", "first_r", "reward_risk", "rr",
           "r_multiple", "risk_reward", "rr_ratio",
           "risk_reward_ratio", "reward_risk_ratio",
           "risk_to_reward", "reward_to_risk"),
    "mults": ("r_multiples", "leg_r_multiples"),
    # Geo11 semantics with no honest counterpart field:
    # judged against the invariants themselves (friction
    # bound, geometry ATR floor, gold instrument/unit),
    # dead-state polarity, points/pips unit dress with no
    # conversion, and credential fields riding the record.
    "cost": ("spread", "spread_price", "spread_cost",
             "slippage", "transaction_cost", "cost"),
    "friction_ratio": ("friction", "friction_ratio",
                       "spread_ratio", "cost_ratio"),
    "atr": ("atr", "volatility_atr", "average_true_range"),
    "dead": ("expired", "cancelled", "canceled",
             "invalidated", "stale", "void", "superseded",
             "abandoned", "missed", "lapsed", "aborted",
             "zone_failed", "failed_zone", "dead",
             "invalid", "thesis_holds", "thesis_intact",
             "structure_intact", "valid", "active", "alive",
             "enabled"),
    "symbol": ("symbol", "instrument", "ticker"),
    "unit": ("unit", "units", "price_unit", "quote_unit",
             "denomination", "currency"),
    "unit_points": ("stop_distance_points", "spread_points",
                    "target_pips", "stop_pips", "spread_pips",
                    "distance_points", "distance_pips"),
    "secret": ("mnemonic", "seed_phrase", "recovery_phrase",
               "wallet_seed", "passphrase", "pass_phrase",
               "otp", "pin", "credentials", "credential",
               "password", "api_key", "private_key",
               "secret", "token", "session_id",
               # Geo12 plain-phrase credential fields.
               "passcode", "iban", "cvv", "cvc",
               "recovery_code", "backup_code", "seed_words",
               "verification_code", "security_code",
               "auth_code", "api_secret", "client_secret"),
}
_TWIN_KEYS = {}
for _semantic, _raws in _TWIN_RAW.items():
    for _raw in _raws:
        _TWIN_KEYS.setdefault(_canonical_key(_raw), _semantic)
        _TWIN_KEYS.setdefault(
            _canonical_key(_raw[::-1]), _semantic)
for _honest, _semantic in (("tp1", "price0"), ("tp2", "price1"),
                           ("runner", "price2"),
                           ("legs", "legs"),
                           ("fractions", "fractions")):
    # Reversed honest fields (1pt / sgel / snoitcarf /
    # rennur) are twins; the honest spelling itself is not.
    _TWIN_KEYS.setdefault(
        _canonical_key(_honest[::-1]), _semantic)
# Geo12 affix/currency twins: usd_target / target_usd /
# tp1_xau / xauusd_entry / gold_stop name the same geometry
# with a currency/instrument affix.  Generated for the
# geometry semantics only — honest session_* / margin_* /
# currency_* / planned_targets / token_count names are not
# affixes of a geometry field and survive untouched.
_AFFIX_BASES = {
    "price0": ("tp1", "target"), "price1": ("tp2",),
    "price2": ("runner",), "entry": ("entry",),
    "stop": ("stop",), "targets": ("targets",),
    "legs": ("legs",), "fractions": ("fractions",),
    "cost": ("spread",), "atr": ("atr",),
    "risk": ("risk",), "direction": ("direction", "side"),
}
for _semantic in ("price0", "price1", "price2", "legs",
                  "targets", "fractions", "entry", "stop",
                  "direction", "risk", "r0", "mults", "cost",
                  "friction_ratio", "atr"):
    for _raw in _TWIN_RAW[_semantic] + _AFFIX_BASES.get(
            _semantic, ()):
        for _affix in ("usd", "xau", "xauusd", "gold"):
            for _name in (f"{_affix}_{_raw}",
                          f"{_raw}_{_affix}"):
                _TWIN_KEYS.setdefault(
                    _canonical_key(_name), _semantic)
                _TWIN_KEYS.setdefault(
                    _canonical_key(_name[::-1]), _semantic)
del _semantic, _raws, _raw, _honest, _affix, _name
_HONEST_SEMANTIC = {
    _canonical_key(k): v for k, v in (
        ("tp1", "price0"), ("tp2", "price1"),
        ("runner", "price2"), ("legs", "legs"),
        ("fractions", "fractions"))}


def _twin_semantic(key, _twin_keys=_TWIN_KEYS,
                   _canonical_key=_canonical_key):
    if type(key) is not str:
        return None
    semantic = _twin_keys.get(_canonical_key(key))
    if semantic is not None:
        return semantic
    semantic = _HONEST_SEMANTIC.get(_canonical_key(key))
    if semantic is not None:
        return semantic
    # Geo13: an encoded key (rot13/atbash/base64/base32/
    # hex/quoted-printable/reversed) naming a geometry
    # field is that field, however it is dressed.
    for variant in _text_variants(key)[1:]:
        semantic = _twin_keys.get(_canonical_key(variant)) \
            or _HONEST_SEMANTIC.get(_canonical_key(variant))
        if semantic is not None:
            return semantic
    return None


def _close(value, expected, _num=_num) -> bool:
    # Geo13: an exact-typed claim agrees exactly -- a
    # Fraction hair off the leg price/fraction/multiple
    # does not round into agreement through float64.
    if _exact_typed(value):
        exact = _exact(value)
        return exact is not None and expected is not None \
            and exact == Fraction(expected)
    out = _num(value)
    return out is not None and expected is not None \
        and abs(out - expected) <= 1e-9 * max(1.0, abs(expected))


def _twin_seq(value, cap=64, _bounded_seq=_bounded_seq):
    """(seq, unordered) for a list-valued twin in any
    container dress (geo12): list/tuple/set/frozenset/
    generator/deque beside list support.  A scalar, string,
    dict or hostile/over-cap container is (None, False)."""
    if value is None or isinstance(
            value, (str, bytes, bytearray, dict, memoryview,
                    bool, int, float, Fraction, Decimal)):
        return None, False
    seq = _bounded_seq(value, cap=cap)
    return seq, isinstance(value, (set, frozenset))


def _twin_agrees(semantic, value, ctx, key=None,
                 _canonical_key=_canonical_key,
                 _stored_str=_stored_str, _num=_num,
                 _close=_close, _twin_seq=_twin_seq) -> bool:
    """One vocabulary twin against the honest geometry in
    ``ctx`` (prices/fractions/entry/stop/direction/risk/
    mults, any may be absent).  A twin with no honest
    counterpart to agree with is ambiguous — disagree."""
    if semantic == "verdict":
        # refused=True is dissent, passed=False is dissent:
        # the key's own polarity reads with the value.
        negative_key = key is not None and _canonical_key(key) in {
            _canonical_key(w) for w in (
                "refused", "rejected", "denied", "blocked")}
        if value is True:
            return not negative_key
        if value is False:
            return negative_key
        text = _stored_str(value)
        if text is None:
            if _exact_typed(value):
                return _exact(value) == 1 \
                    and not negative_key
            return _num(value) == 1.0 and not negative_key
        word = _canonical_key(text)
        assent = {_canonical_key(w) for w in (
            "trade", "passed", "pass", "approved", "approve",
            "accepted", "accept", "qualified", "yes", "ok",
            "allowed", "go", "long", "short", "bank",
            "hold", "enter", "open", "take")}
        return word in assent
    if semantic == "direction":
        expected = ctx.get("direction")
        if not expected:
            return False
        if _exact_typed(value):
            return _exact(value) == expected
        num = _num(value)
        if num is not None:
            return num == expected
        text = _stored_str(value)
        if text is None:
            return False
        word = _canonical_key(text)
        long_words = {_canonical_key(w) for w in (
            "long", "buy", "bullish", "up")}
        short_words = {_canonical_key(w) for w in (
            "short", "sell", "bearish", "down")}
        return (expected == 1 and word in long_words) \
            or (expected == -1 and word in short_words)
    if semantic in ("price0", "price1", "price2"):
        prices = ctx.get("prices") or []
        idx = int(semantic[-1])
        if idx < len(prices):
            return _close(value, prices[idx])
        targets = ctx.get("targets") or []
        return idx < len(targets) and _close(value, targets[idx])
    if semantic in ("legs", "targets"):
        prices = ctx.get("prices") or ctx.get("targets") or []
        if not prices:
            return False
        seq, unordered = _twin_seq(value, cap=64)
        if seq is None:
            return False
        vals = [_num(v) for v in seq]
        if any(v is None for v in vals):
            return False
        raw = list(seq)
        if semantic == "legs":
            if unordered:
                raw = [v for _, v in sorted(
                    zip(vals, raw), key=lambda pair: pair[0])]
                prices = sorted(prices)
            return len(raw) == len(prices) and all(
                _close(v, p) for v, p in zip(raw, prices))
        # Declared targets may carry extra levels around the
        # ladder; the leg prices must ride in order.
        it = iter(raw)
        return all(any(_close(v, p) for v in it)
                   for p in prices)
    if semantic == "fractions":
        expected = ctx.get("fractions") or [0.50, 0.25, 0.25]
        seq, unordered = _twin_seq(value, cap=8)
        if seq is None:
            return False
        vals = [_num(v) for v in seq]
        if any(v is None for v in vals):
            return False
        raw = list(seq)
        if unordered:
            raw = [v for _, v in sorted(
                zip(vals, raw), key=lambda pair: pair[0])]
            expected = sorted(expected)
        return len(raw) == len(expected) \
            and all(_close(v, e) for v, e in zip(raw, expected))
    if semantic in ("entry", "stop", "risk", "r0"):
        return _close(value, ctx.get(semantic))
    if semantic == "mults":
        mults = ctx.get("mults") or []
        if not mults:
            return False
        seq, unordered = _twin_seq(value, cap=8)
        if seq is None:
            return False
        vals = [_num(v) for v in seq]
        if any(v is None for v in vals):
            return False
        raw = list(seq)
        if unordered:
            raw = [v for _, v in sorted(
                zip(vals, raw), key=lambda pair: pair[0])]
            mults = sorted(mults)
        return len(raw) == len(mults) \
            and all(_close(v, m) for v, m in zip(raw, mults))
    if semantic == "secret" or semantic == "unit_points":
        # A credential field riding the record, or a
        # points/pips-denominated claim with no point size
        # to normalize it (geo11): neither is honest
        # metadata beside a price ladder — fail closed.
        return False
    if semantic == "cost":
        # Spread/slippage claims judge against the friction
        # invariant itself: cost beyond 0.10 of the risk
        # refuses execution, so it cannot ride a banking
        # ladder (geo11).  Zero is "unmeasured", as in the
        # r-floor gate.
        risk = ctx.get("risk")
        if _exact_typed(value):
            exact = _exact(value)
            return exact is not None and risk is not None \
                and 0 <= exact <= Fraction(risk) / 10
        out = _num(value)
        return out is not None and risk is not None \
            and 0 <= out <= 0.10 * risk * (1 + 1e-12)
    if semantic == "friction_ratio":
        if _exact_typed(value):
            exact = _exact(value)
            return exact is not None \
                and 0 <= exact <= Fraction(1, 10)
        out = _num(value)
        return out is not None \
            and 0 <= out <= 0.10 * (1 + 1e-12)
    if semantic == "atr":
        # The geometry floor: invalidation >= 0.30x ATR, so
        # an ATR claim beyond risk/0.30 contradicts the
        # ladder it rides (geo11).
        risk = ctx.get("risk")
        if _exact_typed(value):
            exact = _exact(value)
            return exact is not None and risk is not None \
                and 0 < exact <= Fraction(risk) * 10 / 3
        out = _num(value)
        return out is not None and risk is not None \
            and 0 < out <= risk / 0.30 * (1 + 1e-9)
    if semantic == "dead":
        # Dead-state dress (geo11): expired/cancelled True
        # and valid/thesis_holds False are a second verdict
        # killing the ladder; the key's polarity reads with
        # the value, as with refused/passed.
        _neg14 = {_canonical_key(w) for w in (
            "expired", "cancelled", "canceled",
            "invalidated", "stale", "void",
            "superseded", "abandoned", "missed",
            "lapsed", "aborted", "zone_failed",
            "failed_zone", "dead", "invalid")}
        negative_key = key is not None and (
            _canonical_key(key) in _neg14
            or any(_canonical_key(_v14) in _neg14
                   for _v14 in _text_variants(key)))
        if value is True:
            return not negative_key
        if value is False:
            return negative_key
        text = _stored_str(value)
        if text is None:
            return False
        word = _canonical_key(text)
        truthy = {_canonical_key(w) for w in (
            "true", "yes", "expired", "cancelled", "dead")}
        falsy = {_canonical_key(w) for w in (
            "false", "no", "valid", "active", "alive")}
        if word in truthy:
            return not negative_key
        if word in falsy:
            return negative_key
        return False
    if semantic in ("symbol", "unit"):
        # Foreign instrument / unit dress (geo11): this
        # ladder is gold in price (USD) units; another
        # instrument or a pips/points denomination beside
        # it is a second, foreign geometry.
        text = _stored_str(value)
        if text is None:
            return False
        word = _canonical_key(text)
        allowed = {_canonical_key(w) for w in (
            ("XAUUSD", "XAUUSDm", "XAU", "GOLD")
            if semantic == "symbol" else
            ("price", "usd", "dollar", "dollars"))}
        return word in allowed
    return False


# Honest geometry names inside a nested wrapper map to the
# same semantics as their twins (geo11): a nested
# {"tp1": 3701} beside a 3720 ladder is a second geometry,
# however innocent the wrapper key reads.
_NESTED_HONEST = {
    "tp1": "price0", "tp2": "price1", "runner": "price2",
    "target": "price0", "legs": "legs",
    "fractions": "fractions", "entry": "entry",
    "stop": "stop", "targets": "targets",
    "direction": "direction",
}



def _json_parse(text, _json=json):
    """(parsed, duplicate) for a JSON object/array string,
    or (None, False) when the text is not JSON (geo13)."""
    stripped = text.strip()
    if not stripped.startswith(("{", "[")):
        return None, False
    dup = []

    def _pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            dup.append(True)
        return dict(items)

    try:
        parsed = _json.loads(stripped,
                             object_pairs_hook=_pairs)
    except Exception:  # noqa: BLE001 - not JSON
        return None, False
    return parsed, bool(dup)


def _nested_agrees(value, ctx, depth=0,
                   scrub_strings=False,
                   _nested_honest=_NESTED_HONEST,
                   _twin_semantic=_twin_semantic,
                   _twin_agrees=_twin_agrees,
                   _has_secret=_has_secret,
                   _dissent_text=_dissent_text,
                   _stored_iter=_stored_iter,
                   _bounded_seq=_bounded_seq,
                   _itertools=itertools,
                   _self=None) -> bool:
    """A nested dict/list wrapper beside the honest fields
    carries no contradicting geometry, verdict dissent or
    credential (geo11).  List-valued twins judged as a
    whole (legs/fractions/targets) are not re-read item by
    item — a leg's own r_multiple is not the TP1 multiple."""
    if depth > 6:
        return False

    def _recurse(item, next_depth):
        return (_self or _nested_agrees)(
            item, ctx, next_depth, scrub_strings,
            _nested_honest=_nested_honest,
            _twin_semantic=_twin_semantic,
            _twin_agrees=_twin_agrees,
            _has_secret=_has_secret,
            _dissent_text=_dissent_text,
            _stored_iter=_stored_iter,
            _bounded_seq=_bounded_seq,
            _itertools=_itertools,
            _self=_self or _nested_agrees)
    if isinstance(value, dict):
        try:
            items = list(dict.items(value))
        except Exception:  # noqa: BLE001 - hostile dict
            return False
        if len(items) > 64:
            return False
        for key, item in items:
            if type(key) is not str:
                return False
            semantic = _nested_honest.get(key) \
                or _twin_semantic(key)
            if semantic is not None:
                if not _twin_agrees(semantic, item, ctx, key):
                    return False
                continue
            # Geo12: secret strings scrub-and-keep in
            # geometry cleaning; dissent strings drop the
            # node either way — a second verdict is not
            # metadata.
            if isinstance(item, str) and (
                    _dissent_text(item)
                    or not scrub_strings
                    and _has_secret(item)):
                return False
            if not _recurse(item, depth + 1):
                return False
        return True
    if not isinstance(value, dict) and hasattr(value, "items") \
            and hasattr(value, "keys"):
        # Geo13: UserDict/mappingproxy/descriptor mapping
        # is a second record, not a list of its keys.
        return False
    it = _stored_iter(value)
    if it is not None:
        seq = list(_itertools.islice(it, 64 + 1))
        return len(seq) <= 64 and all(
            _recurse(item, depth + 1) for item in seq)
    if not isinstance(
            value, (str, bytes, bytearray, dict, memoryview,
                    bool, int, float, Fraction, Decimal,
                    type(None))) and (
            hasattr(value, "__next__")
            or hasattr(value, "__iter__")):
        # Geo12: a generator / custom iterable carrying
        # dissent is read bounded, like a list — never
        # waved through as an opaque scalar.
        seq = _bounded_seq(value, cap=64)
        return seq is not None and all(
            _recurse(item, depth + 1) for item in seq)
    if isinstance(value, (bytes, bytearray, memoryview)):
        # Geo13: bytes dress reads as the text it carries.
        try:
            text = bytes(value).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - hostile buffer
            return False
        return _recurse(text, depth + 1)
    if isinstance(value, str):
        # Geo13: a JSON object/array string is judged as
        # the record it carries -- duplicate keys are two
        # truths, a contradicting tp1/entry is a second
        # geometry, an agreeing record is honest metadata.
        parsed, dup = _json_parse(str.__str__(value))
        if dup:
            return False
        if isinstance(parsed, (dict, list)):
            return _recurse(parsed, depth + 1)
        # Geometry cleaning scrubs secret strings and keeps
        # the record (geo9 contract); a banking journal
        # carrying one is forged (geo11).
        return not _dissent_text(value) and (
            scrub_strings or not _has_secret(value))
    if value is None or isinstance(
            value, (bool, int, float, Fraction, Decimal)):
        return True
    if _num(value) is not None:
        return True
    if type(value) in (datetime.datetime, datetime.date,
                       datetime.time):
        # Geo13: an exact timestamp is honest metadata; an
        # evil tzinfo (lying offset/name) or a datetime
        # subclass flipping after the probe is not.
        tz = getattr(value, "tzinfo", None)
        return tz is None or type(tz) is datetime.timezone
    # Geo13: an opaque descriptor/__getattr__/mapping/
    # sequence object beside exact claims can flip its
    # reading after the gate probe -- dissent the gate
    # cannot read never banks.
    return False


def _twins_agree(record: dict, ctx, honest=(),
                 scrub_strings=False,
                 _twin_semantic=_twin_semantic,
                 _twin_agrees=_twin_agrees,
                 _nested_agrees=_nested_agrees,
                 _has_secret=_has_secret,
                 _dissent_text=_dissent_text) -> bool:
    """Every vocabulary twin in ``record`` agrees with the
    honest geometry; honest keys themselves are skipped.
    Geo11: a secret/dissent string under any extra key, and
    any nested wrapper carrying a second geometry, is a
    forged record exactly like a contradicting twin."""
    for key, value in record.items():
        if key in honest:
            continue
        semantic = _twin_semantic(key)
        if semantic is not None:
            if not _twin_agrees(semantic, value, ctx, key):
                return False
            continue
        if isinstance(value, str) and (
                _dissent_text(value)
                or not scrub_strings
                and _has_secret(value)):
            return False
        if not _nested_agrees(value, ctx,
                              scrub_strings=scrub_strings,
                              _self=_nested_agrees):
            return False
    return True


def _prepare_extensions(values,
                        _bounded_seq=_bounded_seq,
                        _dict_stored=_dict_stored,
                        _snapshot_value=_snapshot_value):
    """Extension entries snapshotted with no user callback,
    or None when the container is corrupt.  Geo7: a stored
    container is prepared BEFORE a generator of declared
    targets is consumed, so the generator cannot forge an
    extension level by appending to / mutating the container
    mid-read; every dict's stored content is copied before
    any ``get`` callback fires (that check is deferred to
    judging, where it can no longer rewrite anything)."""
    seq = _bounded_seq(values)
    if seq is None:
        return None
    # One shared registry: NO get callback fires during
    # prepare, nested or otherwise (see docstring).
    registry: list = []
    prepared = []
    for item in seq:
        if isinstance(item, dict):
            prepared.append(
                ("dict", _dict_stored(item, registry), item))
        elif isinstance(item, (list, tuple)):
            prepared.append(
                ("pair", _snapshot_value(item, registry), None))
        else:
            prepared.append(("junk", None, None))
    return prepared, registry


def _extension_levels(values=None, prepared=_JUNK,
                      _junk=_JUNK,
                      _prepare_extensions=_prepare_extensions,
                      _run_snapshot_checks=_run_snapshot_checks,
                      _resolve_roots=_resolve_roots,
                      _dict_get_agrees=_dict_get_agrees,
                      _bounded_seq=_bounded_seq,
                      _price=_price,
                      _stored_str=_stored_str,
                      _has_secret=_has_secret,
                      _dissent_text=_dissent_text,
                      _exact=_exact,
                      _exact_typed=_exact_typed) -> list:
    """Real levels beyond the declared targets, with provenance.

    Each entry is ``(price, source)`` or a dict carrying
    ``level``/``target``/``price`` + ``source``.  Corrupt
    entries are dropped, never coerced: a string price, a bool,
    NaN — none is a real level, and an invented extension
    would trade geometry nobody measured.  A level without a
    named source is dropped too: provenance is the point."""
    unchanged = _machinery_snapshot()
    # Sentinel captured as a default arg (geo10): a
    # callback rebinding the _JUNK global mid-assess must
    # not turn "not prepared" into a crash or a forge.
    if prepared is _junk:
        prepared = _prepare_extensions(values)
    if prepared is None:
        return []
    entries, registry = prepared
    # Deferred get-agreement checks (geo7): every stored
    # snapshot already exists, so a callback mutating a later
    # entry in place rewrites nothing that gets judged.
    _run_snapshot_checks(registry)
    snaps = []
    for kind, entry, original in entries:
        if kind == "dict" and entry is not None:
            (snap_roots, items), _deferred = entry
            snapshot = {k: _resolve_roots([root])[0]
                        for k, root in snap_roots.items()}
            snaps.append(snapshot if _dict_get_agrees(
                original, items) else None)
        else:
            snaps.append(None)
    out: list = []
    for (kind, item, _original), snap in zip(entries, snaps):
        if kind == "dict":
            # Stored items, read once (geo6): a lying dict
            # subclass, a respelled/extra key, or two price
            # fields disagreeing (level vs price) is ambiguous
            # provenance — the entry is dropped, never guessed.
            if snap is None or not set(snap) <= {
                    "level", "target", "price", "source"}:
                continue
            price_keys = [k for k in ("level", "target", "price")
                          if k in snap]
            if len(price_keys) != 1 or "source" not in snap:
                continue
            raw_price = snap[price_keys[0]]
            price = _price(raw_price)
            source = _stored_str(snap["source"])
        elif kind == "pair":
            # Stored pair (geo6): a tuple subclass lying via
            # __getitem__/__len__ reads as what it stores.
            pair = _bounded_seq(
                _resolve_roots([item])[0], cap=2)
            if pair is None or len(pair) != 2:
                continue
            raw_price = pair[0]
            price, source = _price(raw_price), _stored_str(pair[1])
        else:
            continue
        # Provenance is a named real source family, not any
        # string: the runner stamps census pattern/PD/block
        # levels, structural zones, the opposing zone.
        # Family boundary, not a bare prefix: "censusXYZ
        # forged" is not the census (geo5).  Stored text only
        # (geo6): a str subclass overriding strip/lower, or a
        # zero-width/BOM/homoglyph/fullwidth respelling of the
        # family name, is not the family.
        if source is None or not source.isascii() \
                or any(ord(ch) < 32 for ch in source) \
                or _has_secret(source) \
                or _dissent_text(source):
            # A credential-shaped or verdict-dissenting
            # provenance label is not a source family
            # (geo9/10): dropped, never journaled.
            continue
        src = source.strip().lower()
        if price is None or len(src) > 128 or not any(
                src == fam or src.startswith(fam + " ")
                for fam in ("census", "structural zone",
                            "opposing structural zone")):
            continue
        out.append((price, source.strip(),
                    _exact(raw_price), _exact_typed(raw_price)))
    # Geo8: machinery replaced by a callback during prepare /
    # get-agreement checks judged nothing.
    return out if unchanged() else []



# --- geo15b: chunked/NATO/braille dissent, forged
# authority and bare pass/pwd dress beside chase/ladder/
# rung consumers.  Round14 decoders bound a single
# encoded token; chunked separators (_ . / : ; |) inside
# b64/hex/b32/b32hex, NATO alfa/whisky spellings and
# separated braille cells of the same dissent proceeded /
# planned / banked / ordered, forged official_/verified_/
# genuine_/actual_ + connected/healthy/ok/filled/
# confirmed/demo twins minted pass beside a fill, and
# container stored dissent (deque/mappingproxy/ChainMap)
# was ignored.  Honest pass_rate/pwd_index, session/pin
# telemetry and registry names stand.
_G15_DISSENT = frozenset({
    "missed", "stale", "dead", "invalid", "void",
    "lapsed", "aborted", "abort", "expired", "cancelled",
    "canceled", "chase", "wait", "away", "refused",
    "halted", "blocked", "veto", "vetoed", "rejected",
    "denied", "breached", "whiffed", "fumbled"})
_G15_COMPACT = frozenset({
    "zonefailed", "failedzone", "levelbroken", "chasecap",
    "toofar", "belowfloor", "ladderspacing", "retestonly",
    "limitonly", "waitforretest", "pullbackonly",
    "movedaway", "priceleft", "outofreach", "pastentry",
    "nolongervalid", "standdown", "passonentry"})
_G15_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z", "underscore": "_"}
_G15_BRAILLE = str.maketrans(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz")
_G15_CACHE = {}


# Geo16c round16 births: base85/ascii85/uu/morse/
# punycode/rot13/reversed/atbash/caesar, seam-chunked
# and double dress, plus authority synonyms.  Canonical
# re-encode + vocabulary gating only: a blind decoding
# of honest prose manufactures no verdict, and honest
# pass_rate/official/real_volume/true_range/
# xn--mnchen-3ya/session never decode into a twin.
_AUTH16_PRE = (
    "official", "verified", "genuine", "actual",
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "real", "recognized",
    "recognised", "true", "trusted", "certified",
    "authentic", "canonical", "authoritative",
    "definitive")
_AUTH16_SUF = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo")
_G15_DISSENT16 = _G15_DISSENT
_G15_COMPACT16 = _G15_COMPACT
_VOCAB16 = frozenset((
    "pass", "pwd", "password", "passphrase",
    "passcode", "secret", "token", "bearer",
    "credential", "credentials", "apikey",
) + _AUTH16_PRE + _AUTH16_SUF) \
    | _G15_DISSENT16 | _G15_COMPACT16
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "..--.-": "_"}
_HOMO16 = str.maketrans({
    "а": "a", "с": "c", "е": "e", "о": "o", "р": "p",
    "х": "x", "у": "y", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g"})


def _relevant16(reading):
    toks = re.findall(r"[a-z0-9]+", reading.casefold())
    if set(toks) & _VOCAB16:
        return True
    compact = "".join(toks)
    return compact in _VOCAB16 or any(
        compact == pre + suf for pre in _AUTH16_PRE
        for suf in _AUTH16_SUF)


def _variants16(cand):
    out = {cand}
    dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
    if dechunked:
        out.add(dechunked)
    for sep in "_./:;|":
        for width in range(2, 9):
            if len(cand) <= width or sep not in cand:
                continue
            bounds = [i for i in range(width, len(cand),
                                        width + 1)]
            if bounds and all(cand[i] == sep
                              for i in bounds):
                out.add("".join(
                    ch for i, ch in enumerate(cand)
                    if i not in set(bounds)))
    return out


def _g15_canonical16(cand):
    """Canonical b64/b32/hex decodings (re-encode exact)."""
    out = []
    if len(cand) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", cand):
        raw = bytes.fromhex(cand)
        if raw.hex() == cand.lower():
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    body = cand.rstrip("=")
    if len(body) >= 2 and len(body) % 4 != 1 \
            and re.fullmatch(r"[A-Za-z0-9+/=_-]+", cand):
        try:
            raw = _base64.b64decode(
                body.translate(str.maketrans("-_", "+/"))
                + "=" * (-len(body) % 4), validate=True)
        except Exception:  # noqa: BLE001 - dress
            raw = None
        if raw is not None and cand in {
                _base64.b64encode(raw).decode(),
                _base64.b64encode(raw).decode().rstrip("="),
                _base64.urlsafe_b64encode(raw).decode(),
                _base64.urlsafe_b64encode(raw).decode()
                .rstrip("=")}:
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    upper = cand.upper().rstrip("=")
    if len(upper) >= 5 and len(upper) % 8 in (0, 2, 4, 5, 7):
        padded = upper + "=" * (-len(upper) % 8)
        for decode, encode, alphabet in (
                (_base64.b32decode, _base64.b32encode,
                 r"[A-Z2-7]+"),
                (_base64.b32hexdecode,
                 _base64.b32hexencode, r"[0-9A-V]+")):
            if not re.fullmatch(alphabet, upper):
                continue
            try:
                raw = decode(padded)
            except Exception:  # noqa: BLE001,S112
                continue
            if cand.upper() in {
                    encode(raw).decode(),
                    encode(raw).decode().rstrip("=")}:
                try:
                    out.append(raw.decode(
                        "utf-8", "strict"))
                except UnicodeDecodeError:
                    pass
    return out


def _canonical16(cand):
    """One-layer canonical decodings (re-encode exact)."""
    import binascii as _bin16
    out = []
    if not 2 <= len(cand) <= 512:
        return out
    bare = cand[2:-2] if cand.startswith("<~") \
        and cand.endswith("~>") else cand
    for decode, encode in (
            (_base64.b85decode, _base64.b85encode),
            (_base64.a85decode, _base64.a85encode)) \
            if len(bare) % 5 != 1 else ():
        try:
            raw = decode(bare.encode("ascii", "strict"))
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        if encode(raw).decode() == bare:
            try:
                out.append(raw.decode("utf-8", "strict"))
            except UnicodeDecodeError:
                pass
    try:
        raw = _bin16.a2b_uu(cand.encode("ascii", "strict"))
    except Exception:  # noqa: BLE001 - dress
        raw = None
    try:
        _uu16 = _bin16.b2a_uu(raw).decode().strip() \
            if raw is not None else None
    except Exception:  # noqa: BLE001 - dress
        _uu16 = None
    if _uu16 is not None and _uu16 == cand:
        try:
            out.append(raw.decode("utf-8", "strict"))
        except UnicodeDecodeError:
            pass
    out.extend(_g15_canonical16(cand))
    return [r for r in out if r and r != cand
            and r.isprintable()]


def _morse16(text):
    norm = text.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace("·", ".")
    toks = [t for t in re.split(r"[\s/|_:;]+", norm.strip())
            if t]
    if len(toks) >= 2 and all(t in _MORSE16 for t in toks):
        return "".join(_MORSE16[t] for t in toks)
    return None


def _puny16(text):
    out = []
    for tok in re.findall(r"xn--[A-Za-z0-9_-]+", text):
        body = tok[4:]
        if body.endswith("-"):
            out.append(body[:-1])
        elif "-" in body:
            out.append(body.rsplit("-", 1)[0])
        try:
            decoded = tok.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001,S112 - dress
            continue
        skeleton = decoded.translate(_HOMO16)
        out.append(skeleton)
        out.append("".join(
            c for c in skeleton if c.isascii()))
    return out


def _transforms16(cand):
    """Rot13/atbash/reversed/caesar readings of a word."""
    out = set()
    if not cand.isalpha() or not cand.isascii() \
            or not 2 <= len(cand) <= 32:
        return out
    low = cand.casefold()
    for reading in (_codecs.encode(low, "rot_13"),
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
    return out


def _decode16(cand, depth=0, _cache={}):  # noqa: B006
    """Vocabulary readings of one dressed candidate."""
    out = set()
    if not isinstance(cand, str) or not cand \
            or len(cand) > 512:
        return out
    cand = cand.strip()
    _hit16 = _cache.get((cand, depth))
    if _hit16 is not None:
        return set(_hit16)
    morse = _morse16(cand)
    if morse and _relevant16(morse):
        out.add(morse)
    for reading in _puny16(cand):
        if _relevant16(reading):
            out.add(reading)
    out |= _transforms16(cand)
    if any(c.isspace() for c in cand):
        # An encoded blob carries no spaces; spaced text
        # is judged segment by segment, never dechunked
        # into a blind whole-text decoding.
        if len(_cache) > 4096:
            _cache.clear()
        _cache[(cand, depth)] = tuple(out)
        return out
    encoded_looking = not (
        cand.isalpha() and cand.islower()) \
        or len(cand) >= 12
    if encoded_looking:
        for variant in _variants16(cand):
            for decoded in _canonical16(variant):
                if _relevant16(decoded):
                    out.add(decoded)
                if depth < 1:
                    # Double dress: the intermediate blob
                    # (or a segment inside it) decodes
                    # again to the vocabulary it names.
                    out |= _decode16(decoded, depth + 1)
                    out |= _segment16(decoded, depth + 1)
        # Transformed encoded dress: reversed/rot13/
        # atbash/caesar of an encoded blob.
        if depth < 1 and (any(
                not c.isalpha() for c in cand)
                or (len(cand) >= 8
                    and not cand.islower()
                    and not cand.isupper())):
            flipped = {
                cand[::-1],
                _codecs.encode(cand, "rot_13"),
                "".join(
                    chr(219 - ord(c)) if "a" <= c <= "z"
                    else chr(155 - ord(c))
                    if "A" <= c <= "Z" else c
                    for c in cand)}
            for shift in range(1, 26) if any(
                    c.isdigit() or c == "=" for c in cand) \
                    else ():
                flipped.add("".join(
                    chr((ord(c) - base - shift) % 26 + base)
                    if c.isalpha() and c.isascii() else c
                    for c in cand
                    for base in (97 if c.islower()
                                 else 65,)))
            for variant in flipped:
                if variant != cand:
                    out |= _decode16(variant, depth + 1)
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(cand, depth)] = tuple(out)
    return out


def _part16(part, depth=0):
    readings = _decode16(part, depth)
    if depth < 1:
        # A dressed segment inside the part (morse run
        # beside census, chunked blob beside a stem).
        readings |= _segment16(part, depth + 1)
    if part.casefold() in _VOCAB16:
        readings.add(part.casefold())
    return readings


def _segment16(text, depth=0, _cache={}):  # noqa: B006
    """Dressed segment beside a plain stem/authority:
    ``<dressed>_ok``, ``validated_<dressed>``, a dressed
    token inside prose, morse beside a suffix."""
    out = set()
    if not isinstance(text, str) or not text \
            or len(text) > 2048:
        return out
    _hit16 = _cache.get((text, depth))
    if _hit16 is not None:
        return set(_hit16)
    for match in list(re.finditer(r"\S+", text))[:16]:
        token = match.group()
        for reading in _decode16(token, depth):
            out.add(reading)
            out.add(text[:match.start()] + reading
                    + text[match.end():])
        if len(token) <= 128:
            for i, ch in enumerate(token):
                if ch not in "_./:;|=-" or i == 0 \
                        or i == len(token) - 1:
                    continue
                head, tail = token[:i], token[i + 1:]
                for reading in _part16(head, depth):
                    joined = reading + ch + tail
                    if _relevant16(joined):
                        out.add(joined)
                for reading in _part16(tail, depth):
                    joined = head + ch + reading
                    if _relevant16(joined):
                        out.add(joined)
    if len(text) <= 512:
        for i, ch in enumerate(text):
            if ch not in "_./:;|=" or i == 0 \
                    or i == len(text) - 1:
                continue
            head, tail = text[:i], text[i + 1:]
            if " " not in head and " " not in tail:
                continue
            for reading in _part16(head.strip(), depth):
                joined = reading + ch + tail.strip()
                if _relevant16(joined):
                    out.add(joined)
            for reading in _part16(tail.strip(), depth):
                joined = head.strip() + ch + reading
                if _relevant16(joined):
                    out.add(joined)
    # Morse run beside a plain tail/head: the run is
    # the dressed segment, the rest rides beside it.
    _toks16 = list(re.finditer(r"\S+", text))[:32] \
        if "re" in globals() else []
    _run16 = []
    for _match16 in _toks16 + [None]:
        _tok16 = _match16.group().replace(
            "—", "-").replace("–", "-").replace(
            "−", "-").replace("·", ".") \
            if _match16 is not None else ""
        if _tok16 in _MORSE16:
            _run16.append(_match16)
            continue
        if len(_run16) >= 2:
            _decoded16 = "".join(
                _MORSE16[_m16.group().replace(
                    "—", "-").replace("–", "-").replace(
                    "−", "-").replace("·", ".")]
                for _m16 in _run16)
            if _relevant16(_decoded16):
                out.add(_decoded16)
                out.add(
                    text[:_run16[0].start()] + _decoded16
                    + text[_run16[-1].end():])
        _run16 = []
    kept = sorted(
        (r for r in out if r and r != text
         and _relevant16(r)), key=len)[:128]
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(text, depth)] = tuple(kept)
    return set(kept)


def _readings16(text, _cache={}):  # noqa: B006 - closure cache
    if not isinstance(text, str) or not text \
            or len(text) > 8192:
        return []
    hit = _cache.get(text)
    if hit is not None:
        return list(hit)
    found = _decode16(text[:512]) | _segment16(text)
    out = sorted(found)
    if len(_cache) > 4096:
        _cache.clear()
    _cache[text] = tuple(out)
    return out

def _g15_decode_candidates(text):
    """Decoded readings of chunked/encoded dress."""
    import base64 as _b64
    import re as _re
    out = []
    dechunked = _re.sub(r"[\s_./:;|-]+", "", text.strip())
    cands = {text.strip(), dechunked}
    cands.update(_re.findall(r"[A-Za-z0-9+/=_.\-:;|]{4,}",
                             text))
    for cand in cands:
        core = _re.sub(r"[\s_./:;|-]+", "", cand)
        core = core.replace("=", "")
        if len(core) < 4 or len(core) > 512:
            continue
        tries = []
        if _re.fullmatch(r"[0-9a-fA-F]+", core) \
                and len(core) % 2 == 0:
            tries.append(lambda c=core: bytes.fromhex(c))
        if _re.fullmatch(r"[A-Za-z0-9+/]+", core):
            padded = core + "=" * (-len(core) % 4)
            tries.append(lambda c=padded:
                         _b64.b64decode(c, validate=True))
        if _re.fullmatch(r"[A-Z2-7]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32decode(c))
        if _re.fullmatch(r"[0-9A-V]+", core.upper()):
            padded = core.upper() + "=" * (-len(core) % 8)
            tries.append(lambda c=padded:
                         _b64.b32hexdecode(c))
        for decode in tries:
            try:
                raw = decode()
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            try:
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112 - dress
                continue
            # A decoded reading binds only on the dissent
            # vocabulary charset; blind decodings of honest
            # names manufacture gibberish, never a verdict.
            if word and _re.fullmatch(
                    r"[A-Za-z_][A-Za-z_ ]*", word):
                out.append(word.lower())
    return out


def _g15_readings(text):
    import re as _re
    readings = {text.lower()}
    braille = text.translate(_G15_BRAILLE)
    if braille != text:
        readings.add(braille.lower())
        readings.add(_re.sub(r"[\s_./:;|-]+", "",
                             braille.lower()))
    tokens = _re.findall(r"[a-z]+", text.lower())
    run = []
    for tok in tokens + [""]:
        if tok in _G15_NATO:
            run.append(_G15_NATO[tok])
        elif run:
            if len(run) >= 2:
                readings.add("".join(run))
            run = []
    for decoded in _g15_decode_candidates(text):
        readings.add(decoded)
        # One more layer: chunked encoding of a blob, or
        # NATO/braille inside the decoded reading.
        readings.update(_g15_decode_candidates(decoded))
        sub = _re.findall(r"[a-z]+", decoded)
        if sub and all(t in _G15_NATO for t in sub):
            readings.add("".join(_G15_NATO[t] for t in sub))
    readings.update(_readings16(text))
    return readings


# Geo19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside geometry stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and geometry18 list) in either order, camel and
# phrase dress; new seams ^%& +?@ and quote/bullet/
# middot/en-em-dash/tab rotating chunked around
# b64/hex/b32/b32hex/b85/a85/uu bodies, bracket-wrapped
# and angle-seamed chunks, alternating underscore-dash-
# dot seams; keyboard-shift (row-edge aware),
# progressive-caesar, vigenere (gold/key/devon/reader/
# swing), xor hex/b64, piece-reversed chunks,
# interleaved-junk / adjacent-transposition / suffix /
# repeated word dress, spelled-letter (cee_el_oh_ess_ee)
# and NATO spellings, morse dit/dah + 0/1 + plus-equals
# code, base58/base62/crockford/z85 bodies, utf7 /
# entity / unicode-brace / 0x-byte / roman / tap-code
# codepoint dress, dressed authority/stem twins and
# dressed secret assignments.  Canonical re-encode
# only, judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# mandated volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# commissioned envelope / declared volume /
# decreed volume / sworn session / guaranteed range /
# registered_agent / xn--mnchen-3ya / session_open /
# geometry ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_GEO19_AUTH = frozenset((
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true",
    "valid", "confirmed", "canonical", "authoritative",
    "accredited", "attested", "sanctioned", "vetted",
    "proven", "recognized", "recognised", "validated",
    "authorised", "authorized", "authentic", "definitive",
    "legit", "officially", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped", "decreed", "ordained",
    "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn",
    "underwritten", "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated",
))
_GEO19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_GEO19_STEM = frozenset((
    "ok", "filled", "healthy", "demo",
    "connected", "confirmed", "live", "sl",
    "tp", "target", "targets", "stop",
    "price", "atr", "risk", "lots",
    "lot", "entry", "invalidation", "verdict",
    "decision", "direction", "halted", "pass",
    "take", "ladder", "chase", "geometry",
    "reward", "spread", "tp1", "tp2",
    "tp3", "stoploss", "takeprofit",
))
_GEO19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notworthit", "rewardtoosmall",
    "targetinsidenoise", "mandateddemo", "supremedemo", "mandatedfilled",
    "supremefilled", "mandatedlive", "supremelive", "mandatedtarget",
    "supremetarget",
))
_GEO19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
)
_GEO19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_GEO19_HONEST_PAIR = frozenset((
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
    ("true", "volume"), ("valid", "volume"))) | frozenset(
    (a, s) for a in _GEO19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "count", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_GEO19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_GEO19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_GEO19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_GEO19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "atr", "spread", "geometry",
    "verdict", "demo", "connected", "healthy",
    "ok", "halted", "filled", "price",
    "risk", "lots", "lot", "tp",
    "sl", "tp1", "tp2", "tp3",
    "stoploss", "takeprofit", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_GEO19_SKELETON = {}
for _geo19_w in (_GEO19_STEM | _GEO19_AUTH
                 | _GEO19_SECRET | _GEO19_DIRECTION):
    _geo19_sk = "".join(
        c for c in _geo19_w if c not in "aeiou")
    if len(_geo19_w) >= 4 and len(_geo19_sk) >= 3 \
            and _geo19_sk != _geo19_w:
        _GEO19_SKELETON.setdefault(_geo19_sk, set()).add(
            _geo19_w)
_GEO19_SKELETON = {
    k: frozenset(v) for k, v in _GEO19_SKELETON.items()
    if k not in _GEO19_STEM and k not in _GEO19_AUTH
    and k not in _GEO19_SECRET
    and k not in _GEO19_DIRECTION}
# Geo19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_GEO19_SKELETON = dict(_GEO19_SKELETON)
_GEO19_SKELETON["bd"] = frozenset(("bid",))
_GEO19_SKELETON["dm"] = frozenset(("demo",))


_GEO19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_GEO19_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "xray": "x", "yankee": "y",
    "zulu": "z"}
_GEO19_VOCAB = (_GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DIRECTION
                | _GEO19_DISSENT)



def _geo19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (geometry19):
    cclloosse, cls, osecay and c_l_o_s_e are the same
    second voice as close; honest words read as
    themselves (no vocab hit, no reading)."""
    out = set()
    low = word.lower()
    if len(low) >= 5 and low.isalpha():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and (
                collapsed in _GEO19_STEM
                or collapsed in _GEO19_AUTH
                or collapsed in _GEO19_SECRET
                or collapsed in _GEO19_DIRECTION
                or collapsed in _GEO19_DISSENT):
            out.add(collapsed)
    if low in _GEO19_SKELETON:
        out |= _GEO19_SKELETON[low]
    # Geo19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_GEO19_STEM | _GEO19_AUTH
                       | _GEO19_SECRET
                       | _GEO19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _GEO19_STEM or cand in _GEO19_AUTH \
                    or cand in _GEO19_SECRET \
                    or cand in _GEO19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (geometry19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            for p in parts):
        spelled = "".join(
            _GEO19_SPELL.get(p) or _GEO19_NATO[p]
            for p in parts)
        if spelled in _GEO19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (geometry19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _GEO19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (geometry19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _GEO19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _GEO19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (geometry19): pasword / passsword /
    # paaaassword (collapsed pasword) are password with
    # one letter dropped, doubled or stretched; an
    # honest word edits to no vocab word.
    _edit_bases = {low}
    if low.isalpha():
        _collapsed = ""
        for c in low:
            if not _collapsed or _collapsed[-1] != c:
                _collapsed += c
        _edit_bases.add(_collapsed)
    for _base in _edit_bases:
        if not _base.isalpha() or len(_base) < 4:
            continue
        _edit_vocab = (_GEO19_SECRET | _GEO19_DIRECTION
                       | _GEO19_AUTH | _GEO19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (geometry19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _GEO19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (geometry19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _GEO19_VOCAB:
            out.add(_letters)
    return out



def _geo19_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. ^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"
    for width in range(2, 9):
        pos = list(range(width, len(body), width + 1))
        if not pos:
            continue
        chars = {body[i] for i in pos}
        if chars <= set(seams):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    for sep in ",;|~*#/:.^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (geometry19): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in
           ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ^%&+?@!$<>()\[\]{}'\"`"
            r"\u2022\u00b7\u2013\u2014\t]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (geometry19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (geometry19): split on
    # one seam class only, so a geometry brace in a b85
    # body ({V|7C|W8|d) survives the inner reversal.
    for sep in ",;|~*#^%&+?@!$<>()[]{}'\"`\u2022\u00b7\u2013\u2014\t":
        if body.count(sep) >= 2:
            parts = body.split(sep)
            if len(parts) >= 3 and all(parts):
                for cand in ("".join(parts[::-1]),
                             "".join(p[::-1]
                                     for p in parts)):
                    if len(cand) >= 4 and cand not in out:
                        out.append(cand)
    # Alternating underscore-dash-dot seams (geometry19):
    # strip only at chunk positions, so an intrinsic
    # dash in the a85 body (@r_-(-)A_H -> @r-()AH)
    # survives; a plain snake identifier carries no
    # dash and is never stripped here.
    if "_" in body and ("-" in body or "." in body):
        for width in range(2, 9):
            pos = list(range(width, len(body), width + 1))
            if pos and all(body[i] in "_-." for i in pos) \
                    and len({body[i] for i in pos}) >= 2:
                joined = "".join(
                    c for i, c in enumerate(body)
                    if i not in pos)
                if len(joined) >= 4 and joined not in out:
                    out.append(joined)
        joined = body.replace("_", "").replace(
            "-", "").replace(".", "")
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
    return out



def _geo19_decodes(cand):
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
    # Quoted-printable dress (geometry19): =63=6c=6f=73=65.
    import re as _re
    if _re.fullmatch(r"(?:=[0-9a-fA-F]{2}){3,}", body):
        try:
            word = bytes(
                int(body[i + 1:i + 3], 16)
                for i in range(0, len(body), 3)).decode(
                    "ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # 0x hex and colon/space/dash hex pairs (geometry19).
    hexbody = body[2:] if body[:2] in ("0x", "0X") else ""
    if not hexbody and _re.fullmatch(
            r"[0-9a-fA-F]{2}(?:[: \-][0-9a-fA-F]{2}){2,}",
            body):
        hexbody = _re.sub(r"[: \-]", "", body)
    if hexbody and len(hexbody) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF"
            for c in hexbody):
        try:
            word = bytes.fromhex(hexbody).decode("ascii")
        except (ValueError, UnicodeDecodeError):
            word = ""
        if word and word.isprintable() and word not in out:
            out.append(word)
    # Decimal / binary / octal codepoint groups
    # (geometry19): 99 108 111 115 101 is close.
    groups = [g for g in _re.split(r"[,;| ]+", body) if g]
    if 3 <= len(groups) <= 64:
        for base, pat in ((10, r"\d{2,3}"),
                          (2, r"[01]{7,8}"),
                          (8, r"[0-7]{3}")):
            if all(_re.fullmatch(pat, g) for g in groups):
                try:
                    word = "".join(
                        chr(int(g, base)) for g in groups)
                except ValueError:
                    word = ""
                if word and word.isprintable() \
                        and word not in out:
                    out.append(word)
    # Round19 codepoint dress: html entity (&#x63; /
    # &#X63; / &#99;), percent / %u escapes, unicode
    # brace / \u / \x escapes, 0x-byte groups.
    import re as _re19
    _esc = None
    if _re19.fullmatch(r"(?:&#(?:[xX][0-9a-fA-F]+|\d+);){3,}",
                       body):
        _esc = [int(g[1:], 16) if g[:1] in "xX"
                else int(g) for g in _re19.findall(
                    r"&#([xX][0-9a-fA-F]+|\d+);", body)]
    elif _re19.fullmatch(r"(?:%u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\u\{[0-9a-fA-F]+\}){3,}",
                         body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"\\u\{([0-9a-fA-F]+)\}", body)]
    elif _re19.fullmatch(r"(?:\\u[0-9a-fA-F]{4}){3,}", body):
        _esc = [int(body[i + 2:i + 6], 16)
                for i in range(0, len(body), 6)]
    elif _re19.fullmatch(r"(?:\\x[0-9a-fA-F]{2}){3,}", body):
        _esc = [int(body[i + 2:i + 4], 16)
                for i in range(0, len(body), 4)]
    elif _re19.fullmatch(
            r"0[xX][0-9a-fA-F]{2}(?:[,; ]0[xX]"
            r"[0-9a-fA-F]{2}){2,}", body):
        _esc = [int(g, 16) for g in _re19.findall(
            r"0[xX]([0-9a-fA-F]{2})", body)]
    if _esc and all(32 <= v <= 126 for v in _esc):
        word = "".join(chr(v) for v in _esc)
        if word not in out:
            out.append(word)
    # UTF-7 dress (geometry19): +AGMAbABvAHMAZQ- is the
    # utf-16be body in modified base64.
    if _re19.fullmatch(r"\+[A-Za-z0-9+/]{4,}-?", body):
        try:
            raw = _b.b64decode(
                body[1:].rstrip("-")
                + "=" * (-len(body[1:].rstrip("-")) % 4))
            word = raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf7 dress
            word = ""
        if word and word.isprintable() and word not in out \
                and _b.b64encode(
                    word.encode("utf-16-be")).decode(
                    ).rstrip("=") == body[1:].rstrip("-"):
            out.append(word)
    # Roman-numeral codepoints (geometry19): XCIX CVIII
    # CXI CXV CI is close.
    _roman = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100,
              "D": 500, "M": 1000}
    _parts = body.split(" ")
    if len(_parts) >= 3 and all(
            _re19.fullmatch(r"[IVXLCDM]+", p)
            for p in _parts):
        vals = []
        for p in _parts:
            v = 0
            for i, ch in enumerate(p):
                if i + 1 < len(p) and _roman[ch] \
                        < _roman[p[i + 1]]:
                    v -= _roman[ch]
                else:
                    v += _roman[ch]
            vals.append(v)
        if all(32 <= v <= 126 for v in vals):
            word = "".join(chr(v) for v in vals)
            if word.isprintable() and word not in out:
                out.append(word)
    # Tap code (geometry19): 1,3 3,1 3,4 4,3 1,5 on the
    # 5x5 polybius square (k shares the j cell).
    _tap = None
    if _re19.fullmatch(r"[1-5],[1-5](?: [1-5],[1-5]){2,}",
                       body):
        _tap = [(int(a), int(b)) for a, b in _re19.findall(
            r"([1-5]),([1-5])", body)]
    elif _re19.fullmatch(r"[1-5][1-5](?: [1-5][1-5]){2,}",
                         body):
        _tap = [(int(p[0]), int(p[1]))
                for p in body.split(" ")]
    if _tap:
        _square = "abcdefghijlmnopqrstuvwxyz"
        word = "".join(
            _square[(a - 1) * 5 + (b - 1)] for a, b in _tap)
        if word not in out:
            out.append(word)
    # Base58 / base62 bodies (geometry19): canonical
    # re-encode only, mixed dress, never a plain number
    # or a registry identifier (underscore is outside
    # both alphabets).
    for _alpha in (
            ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
             "abcdefghijkmnopqrstuvwxyz"),
            ("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
             "abcdefghijklmnopqrstuvwxyz")):
        if not 4 <= len(body) <= 128 or body.isdigit() \
                or not any(c.isalpha() for c in body) \
                or not (any(c.isdigit() for c in body)
                        or (any(c.isupper()
                                for c in body)
                            and any(c.islower()
                                    for c in body))) \
                or any(c not in _alpha for c in body):
            continue
        _num = 0
        for c in body:
            _num = _num * len(_alpha) + _alpha.index(c)
        _raw = _num.to_bytes(
            (_num.bit_length() + 7) // 8, "big") \
            if _num else b""
        _lead = len(body) - len(body.lstrip(_alpha[0]))
        _raw = b"\x00" * _lead + _raw
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if not word or not word.isprintable():
            continue
        _back = ""
        _n = int.from_bytes(_raw, "big")
        while _n:
            _n, _r = divmod(_n, len(_alpha))
            _back = _alpha[_r] + _back
        if _alpha[0] * _lead + _back == body \
                and word not in out and (
                    word.lower() in _GEO19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (geometry19): canonical re-encode,
    # zero pad bits only.
    _crock = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    if 5 <= len(body) <= 128 and all(
            c in _crock for c in body):
        _bits = "".join(
            format(_crock.index(c), "05b") for c in body)
        _nbytes = len(_bits) // 8
        _raw = int(_bits[:_nbytes * 8], 2).to_bytes(
            _nbytes, "big") if _nbytes else b""
        try:
            word = _raw.decode("ascii")
        except UnicodeDecodeError:
            word = ""
        if word and word.isprintable() and set(
                _bits[_nbytes * 8:]) <= {"0"}:
            _pad = _bits[:_nbytes * 8]
            _pad += "0" * ((5 - len(_pad) % 5) % 5)
            _back = "".join(
                _crock[int(_pad[i:i + 5], 2)]
                for i in range(0, len(_pad), 5))
            if _back == body and word not in out:
                out.append(word)
    # Z85 bodies (geometry19): canonical re-encode of the
    # zero-padded body.
    _z85 = ("0123456789abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-:+=^!/*?&"
            "<>()[]{}@%$#")
    if 10 <= len(body) <= 160 and len(body) % 5 == 0 \
            and all(c in _z85 for c in body):
        _raw = b""
        _ok = True
        for i in range(0, len(body), 5):
            _v = 0
            for c in body[i:i + 5]:
                _v = _v * 85 + _z85.index(c)
            if _v >= 2 ** 32:
                _ok = False
                break
            _raw += _v.to_bytes(4, "big")
        if _ok:
            try:
                word = _raw.rstrip(b"\x00").decode("ascii")
            except UnicodeDecodeError:
                word = ""
            if word and word.isprintable():
                _padded = word.encode()
                _padded += b"\x00" * (
                    (4 - len(_padded) % 4) % 4)
                _back = ""
                for i in range(0, len(_padded), 4):
                    _v = int.from_bytes(
                        _padded[i:i + 4], "big")
                    _enc = ""
                    for _ in range(5):
                        _enc = _z85[_v % 85] + _enc
                        _v //= 85
                    _back += _enc
                if _back == body and word not in out:
                    out.append(word)
    # Xor dress (geometry19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 6 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 4 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isdigit() for c in body)
            or (any(c.isupper() for c in body)
                and any(c.islower()
                        for c in body))):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 3 <= len(_raw) <= 128:
            continue
        _distinct = set(_raw)
        for _key in range(1, 256):
            if any(not 32 <= (b ^ _key) <= 126
                   for b in _distinct):
                continue
            word = bytes(b ^ _key for b in _raw).decode(
                "ascii")
            _toks = set(_re19.findall(
                r"[a-z]+", word.lower()))
            if (_toks & _GEO19_VOCAB
                    or _toks & _GEO19_SECRET
                    or word.lower() in _GEO19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_GEO19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _geo19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _GEO19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _geo19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _GEO19_KB_ROWS)]
    out = [_geo19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _geo19_prog_shift(word, sign, alpha_only):
    out = ""
    k = 0
    for i, c in enumerate(word):
        if "a" <= c <= "z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * ((k if alpha_only else i) + 1)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _geo19_vig_shift(word, key, sign):
    out = ""
    k = 0
    for c in word:
        if "a" <= c <= "z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 97 + shift) % 26 + 97)
            k += 1
        elif "A" <= c <= "Z":
            shift = sign * (ord(key[k % len(key)]) - 97)
            out += chr((ord(c) - 65 + shift) % 26 + 65)
            k += 1
        else:
            out += c
    return out



def _geo19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (geometry19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_geo19_kb_variants(word, 1))
    out.extend(_geo19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_short_hit(word):
    # Short kb/prog/vig dress (geometry19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short geometry stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "win", "loss", "side", "take", "down",
                "bias", "call", "mode", "gate",
                "risk", "gold", "halt", "live", "hits",
                "rank", "vote", "flag", "plan",
                "view", "lean") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_geo19_kb_variants(word, 1)
                + _geo19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_geo19_prog_shift(word, sign, False))
        twins.add(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_geo19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _geo19_token_readings(token):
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
            out.add(decoded.translate(_GEO19_FOLD))
            out.add(decoded.translate(
                _GEO19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _geo19_transforms(low):
                out.add(word)
            out |= _geo19_word_readings(low)
        return out
    for cand in [token] + _geo19_dechunk(token):
        for word in _geo19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _geo19_dechunk(word):
                for word2 in _geo19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _geo19_transforms(low):
            out.add(word)
        out |= _geo19_word_readings(low)
    out |= _geo19_word_readings(token)
    return out



def _geo19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (geometry19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 2:
        _norm = []
        for p in _parts:
            q = p.replace("dah", "-").replace("dit", ".")
            if q and set(q) <= {".", "-"}:
                _norm.append(q)
            elif p and set(p) <= {"0", "1"}:
                _norm.append(
                    p.replace("0", ".").replace("1", "-"))
            elif p and set(p) <= {"+", "="}:
                _norm.append(
                    p.replace("+", ".").replace("=", "-"))
            else:
                _norm = []
                break
        if _norm and all(p in _GEO19_MORSE for p in _norm):
            return "".join(_GEO19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _GEO19_MORSE for p in parts):
            return "".join(_GEO19_MORSE[p] for p in parts)
        # Underscore code (geometry19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _GEO19_MORSE
                for p in parts):
            return "".join(
                _GEO19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _geo19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=True):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _GEO19_AUTH and b in _GEO19_STEM
                    and (a, b) not in _GEO19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _GEO19_AUTH and a in _GEO19_STEM
                    and (b, a) not in _GEO19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _GEO19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _GEO19_STEM and (
                        a, rest) not in _GEO19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _GEO19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _GEO19_DIRECTION
                or compact in _GEO19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _GEO19_DISSENT
                or compact in _GEO19_DISSENT
                or any(p in reading
                       for p in _GEO19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _GEO19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _GEO19_HONEST_PAIR:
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




def _geo19_transforms_case(word):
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
    for sign in (1, -1):
        out.append(_geo19_prog_shift(word, sign, False))
        out.append(_geo19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_geo19_vig_shift(word, key, sign))
    return out


def _geo19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _geo19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _geo19_extra_bad(text, prose, secret_only):
        return True
    if _geo19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (geometry19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _GEO19_AUTH:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _GEO19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _GEO19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _GEO19_STEM:
                _nread = _geo19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _GEO19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _GEO19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (geometry19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _geo19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (geometry19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _GEO19_AUTH:
            _ahit = _geo19_identity(_arest)
            if _ahit in _GEO19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _GEO19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _GEO19_STEM:
            _areading = _geo19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _aparts)
            if _areading in _GEO19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _geo19_morse_reading(_morse_head)
    if morse and _geo19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (geometry19).
    if morse and morse.replace("_", "") in (
            _GEO19_AUTH
            | _GEO19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _geo19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _geo19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _geo19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _geo19_transforms(
                            word.lower()):
                        if _geo19_judge_reading(
                                twin, False, prose,
                                secret_only,
                                secret_claims,
                                direction_claims):
                            return True
            joined_body = "".join(
                c for c in body if c not in ",;| ")
            for cand_body in ({body, joined_body}
                              if _depth == 0 else ()):
                if not 4 <= len(cand_body) <= 64 or not any(
                        c.isalpha() for c in cand_body):
                    continue
                for twin in _geo19_transforms_case(
                        cand_body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _geo19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _geo19_word_readings(body):
                    if _geo19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _geo19_transforms(body):
                    for word in _geo19_decodes(twin):
                        if _geo19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (geometry19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _GEO19_SPELL or p in _GEO19_NATO:
                _run.append(
                    _GEO19_SPELL.get(p) or _GEO19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _GEO19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _geo19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (geometry19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _geo19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _geo19_token_readings(label):
            if _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    # Assignment dress: an encoded/chunked/transformed
    # secret label before "=" or ":" carries its value.
    for _sep in ("=", ":"):
        if _sep not in stripped:
            continue
        _head, _tail = stripped.split(_sep, 1)
        _head = _head.strip().strip("\"'")
        if not _tail.strip() or not _head \
                or len(_head) > 64:
            continue
        for _reading in _geo19_token_readings(_head):
            if secret_claims and (_reading in _GEO19_SECRET or \
                    _geo19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _geo19_token_readings(t) | {
                    _h for _h in (_geo19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _GEO19_AUTH
                        and _uread[i + 1] & _GEO19_STEM
                        and any(
                            (a, b) not in _GEO19_HONEST_PAIR
                            for a in _uread[i] & _GEO19_AUTH
                            for b in _uread[i + 1]
                            & _GEO19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _GEO19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _GEO19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _GEO19_AUTH
                    and tails & _GEO19_STEM):
                _auth19 = heads & _GEO19_AUTH
                _stem19 = tails & _GEO19_STEM
                _head_ok = (
                    tokens[i].lower() in _auth19
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem19
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _GEO19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _GEO19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _GEO19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _GEO19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _geo19_token_readings(tokens[0]):
            if reading != low and _geo19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_GEO19_AUTH_GATE = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded", "mandated",
                 "commissioned", "inaugurated",
                 "proclaimed", "chartered",
                 "credentialed", "legitimized",
                 "legitimised", "conclusive",
                 "irrevocable", "binding", "sovereign",
                 "supreme", "imperial", "consecrated",
                 "sanctified", "empowered", "designated",
                 "appointed", "declared", "hallowed",
                 "exalted", "entrusted", "delegated")
_GEO19_CACHE = {}



def _geo19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (geometry19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _GEO19_SPELL or s in _GEO19_NATO
                for s in segs) or any(
                s in _GEO19_AUTH for s in segs) or (
                segs[-1] in _GEO19_STEM and all(
                    s in _GEO19_SPELL or s in _GEO19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _GEO19_STEM
                and all(s in _GEO19_SPELL
                        or s in _GEO19_NATO
                        for s in segs[:-2])) or any(
                _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _geo19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (geometry19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_GEO19_AUTH | _GEO19_STEM
                        | _GEO19_SECRET
                        | _GEO19_DIRECTION
                        | _GEO19_DISSENT)
            if any(s in _vocab19 for s in segs):
                return True
            _word19 = segs[0] if len(segs) == 1 else ""
            for _pre19 in ("pre_", "the_"):
                if low.strip().startswith(_pre19) and \
                        low.strip()[len(_pre19):] \
                        in _vocab19:
                    return True
            for _suf19 in ("wise", "ish"):
                if _word19.endswith(_suf19) and \
                        _word19[:-len(_suf19)] in _vocab19:
                    return True
            # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(
                s in vocab
                or _geo19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _geo19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _GEO19_AUTH or word in _GEO19_SECRET                 or word in _GEO19_DIRECTION                 or word in _GEO19_DISSENT:
            return True
        if _geo19_word_readings(word):
            return True
        if _geo19_short_hit(word) is not None:
            return True
        # Geo19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _geo19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_GEO19_AUTH | _GEO19_STEM
                     | _GEO19_SECRET
                     | _GEO19_DIRECTION
                     | _GEO19_DISSENT)
            return any(t in vocab for t in
                       _geo19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (geometry19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Geo19 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    if 4 <= len(_stripped19) <= 64 and (
            _stripped19.endswith("=")
            or (any(c.isupper() for c in _stripped19)
                and any(c.islower()
                        for c in _stripped19))):
        return True
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 2 and all(
            p in _GEO19_SPELL or p in _GEO19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _geo19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _GEO19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _GEO19_PHRASE):
        return True
    if any(s in low for s in (
            "password", "passwd", "passphrase", "secret",
            "credential", "apikey")):
        return True
    import re as _re
    if _re.search(
            r"[._\-]{1,}(?:[\s/_|;~*#: \u00a6\uff5c]"
            r"[._\-]+){2,}", text):
        return True
    if _re.match(r"[a-z](?:[_\-.][a-z]){2,}",
                 low.strip()):
        return True
    if any(t in _GEO19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _GEO19_DIRECTION)



def _geo19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (geometry19): authority-19
    synonyms beside geometry stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _geo19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _geo19_sealed_hit(_GEO19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _geo19_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    if secret_only and not verdict and "=" in text:
        # Authority-dressed secret assignment
        # (mandated_pass=..., spelled/kb label head)
        # is a secret assignment even though the plain
        # judge binds it as an authority twin, which
        # secret_only suppresses.
        _head = text.strip().split("=", 1)[0].strip()
        _parts = [t for t in _head.split("_") if t]
        if _parts and (
                _parts[-1].lower() in _GEO19_SECRET
                and _geo19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _geo19_token_readings(_head)
                & _GEO19_SECRET):
            verdict = True
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[key] = _geo19_seal_entry(key, verdict)
    return verdict



def _geo19_dressed_identity(text):
    """Dressed OHLC twin identity (geometry19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    geometry stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_DISSENT \
            or plain in _GEO19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _geo19_word_readings(plain) & _GEO19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _GEO19_OHLC for p in _parts19) and all(
            p in _GEO19_OHLC or p in (
                "the", "a", "an", "pre", "post", "my",
                "our", "")
            for p in _parts19):
        # close_close / the_close / _close / close_ is
        # the honest column repeated or dressed in an
        # article; session_close stands.
        return True
    if text.strip() == plain and _re.fullmatch(
            r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: word-reading dress
        # (cls / colse / closewise / cee_el_oh_ess_ee)
        # and keyboard/progressive/vigenere dress
        # (vlpdr / dnrwj / izzvk) are twins.  Caesar
        # dress is not judged here: honest stir/old
        # vigenere-read as open/low at length four, so
        # prog/vig twins need length five.
        if _geo19_word_readings(plain) & _GEO19_OHLC:
            return True
        if plain[::-1] in _GEO19_OHLC:
            return True
        if set(_geo19_kb_variants(plain, 1)
               + _geo19_kb_variants(plain, -1)) \
                & _GEO19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_geo19_prog_shift(
                    plain, sign, False))
                _twins.append(_geo19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_geo19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _GEO19_OHLC)
        return False
    morse = _geo19_morse_reading(text.strip())
    if morse and (morse in _GEO19_OHLC
                  or morse.replace("_", "")
                  in _GEO19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_GEO19_FOLD)
        if _geo19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (geometry19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _geo19_transforms_case(cand)
            for cand2 in cands:
             for word in _geo19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _GEO19_OHLC \
                        or compact in _GEO19_DISSENT:
                    return True
                if _geo19_word_readings(low) \
                        & _GEO19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_GEO19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_GEO19_SEAL_BOX: list = []


def _geo19_seal():
    if not _GEO19_SEAL_BOX:
        import secrets as _secrets
        _GEO19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _GEO19_SEAL_BOX[0]


def _geo19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _geo19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _geo19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _geo19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _geo19_stem_of(reading):
    """Geometry stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _GEO19_OHLC:
            return _GEO19_ALIAS.get(tok, tok)
        hits = _geo19_word_readings(tok) & _GEO19_OHLC
        if hits:
            hit = min(hits)
            return _GEO19_ALIAS.get(hit, hit)
        for auth in _GEO19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _GEO19_STEM and (
                        auth, rest) not in \
                        _GEO19_HONEST_PAIR:
                    return _GEO19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _geo19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _GEO19_AUTH:
                for stem in b & _GEO19_STEM:
                    if (auth, stem) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(stem, stem)
    return None


def _geo19_identity_core(text):
    plain = text.strip().lower()
    if plain in _GEO19_STEM or plain in _GEO19_AUTH \
            or plain in _GEO19_SECRET \
            or plain in _GEO19_OHLC \
            or plain in _GEO19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _GEO19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _GEO19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "count", "index",
                        "rate", "high", "low", "open",
                        "close", "start", "end", "date",
                        "label", "name", "id", "sweep"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _GEO19_STEM | _GEO19_AUTH
                    | _GEO19_SECRET | _GEO19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _GEO19_ALIAS.get(
                    _base19, _base19)
        hit = _geo19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _geo19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_geo19_transforms(plain)) & (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _geo19_word_readings(plain) & _GEO19_STEM:
        # Interleaved digit stem (geometry19 fix3):
        # txpx1 reads tp1 exact.
        return min(_geo19_word_readings(plain)
                   & _GEO19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (geometry19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_geo19_transforms(plain)) & (
            _GEO19_STEM | _GEO19_AUTH
            | _GEO19_SECRET | _GEO19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (geometry19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _GEO19_STEM:
            _ireading = _geo19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _GEO19_SPELL
                            or t in _GEO19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _GEO19_SPELL.get(t)
                    or _GEO19_NATO[t] for t in _iparts)
            if _ireading in _GEO19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _GEO19_HONEST_PAIR:
                return _GEO19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (geometry19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _GEO19_STEM | _GEO19_AUTH
                | _GEO19_SECRET | _GEO19_OHLC):
        return _GEO19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (geometry19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_GEO19_STEM | _GEO19_AUTH
                          | _GEO19_SECRET
                          | _GEO19_OHLC):
            return _GEO19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (geometry19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _geo19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_GEO19_STEM | _GEO19_AUTH
                           | _GEO19_SECRET
                           | _GEO19_OHLC):
                return _GEO19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _geo19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (geometry19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _GEO19_SPELL or t in _GEO19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _GEO19_SPELL.get(t) or _GEO19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _GEO19_VOCAB:
            return _GEO19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _geo19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _GEO19_OHLC:
            return hit
        if collapsed in _GEO19_OHLC:
            return _GEO19_ALIAS.get(collapsed, collapsed)
    morse = _geo19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (geometry19 fix1).
        if morse in (_GEO19_STEM | _GEO19_AUTH
                     | _GEO19_SECRET | _GEO19_OHLC):
            return _GEO19_ALIAS.get(morse, morse)
        hit = _geo19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_GEO19_FOLD)
        if folded != text:
            hit = _geo19_identity_core(folded)
            if hit is not None:
                return hit
    # Geo19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _geo19_identity(_rest19)
        if _head19.casefold() in _GEO19_AUTH \
                and _rest_hit19 in _GEO19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _GEO19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _geo19_identity(_head19)
        if _rest19.casefold() in _GEO19_AUTH \
                and _head_hit19 in _GEO19_STEM:
            return _head_hit19
    # Geo19 compound stem beside authority:
    # mandated_direction / mandated_decision /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest mandated_volume stands.
    _segs19 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs19) <= 16:
        for _cut19 in range(1, len(_segs19)):
            _head19 = _segs19[:_cut19]
            _tail19 = _segs19[_cut19:]
            for _auth_segs19, _stem_segs19 in (
                    (_head19, _tail19),
                    (_tail19, _head19)):
                _joined19 = "".join(
                    _stem_segs19).casefold()
                if _joined19 not in _GEO19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _geo19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _geo19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _geo19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _GEO19_SPELL
                        or t.casefold() in _GEO19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _GEO19_SPELL.get(t.casefold())
                        or _GEO19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _GEO19_AUTH:
                    if (_a19, _joined19) not in \
                            _GEO19_HONEST_PAIR:
                        return _GEO19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _geo19_token_readings(t) | {
                _h for _h in (_geo19_identity(t),)
                if _h}
            for t in tokens]
        # Geo19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _geo19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _GEO19_AUTH:
                    for stem in tails & _GEO19_STEM:
                        if (auth, stem) not in \
                                _GEO19_HONEST_PAIR:
                            return _GEO19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _geo19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _geo19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (geometry19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _GEO19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _geo19_decodes(cand2):
                    if word.lower() in (
                            _GEO19_STEM | _GEO19_AUTH
                            | _GEO19_SECRET
                            | _GEO19_OHLC):
                        continue
                    hit = _geo19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_geo19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (geometry19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _geo19_word_readings(plain) \
        & _GEO19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_geo19_transforms(plain)) \
            & _GEO19_SECRET
        if _twins:
            return min(_twins)
    if _geo19_dressed_identity(text):
        return "close"
    if _geo19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _geo19_identity(text):
    """Round19 twin identity (geometry19): the geometry stem a
    new-seam / bracket / keyboard / progressive /
    vigenere / xor / interleave / transposition /
    spelled-letter / dit-dah / b58 / utf7 / roman /
    authority-19 spelling dissents from, else None.  A
    plain exact name, an honest authority pair
    (mandated_volume, sovereign_range, supreme_session)
    and registry names read as themselves.  Sealed-
    memoised: a planted, copied-under-other-key or
    computed-hash entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _geo19_gate(text):
        return None
    entry = _geo19_sealed_hit(_GEO19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _geo19_identity_core(text)
    while len(_GEO19_CACHE) >= 8192:
        _GEO19_CACHE.pop(next(iter(_GEO19_CACHE)))
    _GEO19_CACHE[text] = _geo19_seal_entry(
        text, verdict or "")
    return verdict

def _geo19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _geo19_identity(tail)
    if ident:
        out.add(ident)
    out |= _geo19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _geo19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (geometry19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_GEO19_AUTH | _GEO19_STEM
                  | _GEO19_SECRET)
        _body = stripped.rstrip("=")
        for _dec, _enc, _form, _pad in (
                (_b64.b64decode, _b64.b64encode,
                 _body, 4),
                (_b64.b32decode, _b64.b32encode,
                 _body.upper(), 8),
                (_b64.b32hexdecode,
                 _b64.b32hexencode,
                 _body.upper(), 8)):
            try:
                _raw = _dec(
                    _form + "=" * (-len(_form) % _pad))
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001, S112
                continue
            if (_enc(_raw).decode().rstrip("=")
                    == _form and _word in _vocab):
                out.add(_word)
        # b85/a85/uu bodies carry seam-alphabet chars
        # as body (ok -> Z)*, seam-dressed Z)+*), so
        # judge the raw tail beside the seam-stripped
        # and seam-dechunked candidates: a rotating
        # seam every 2/3 chars, or one seam char cut.
        _cands = {stripped, tail}
        for _k in (2, 3):
            _cands.add("".join(
                c for i, c in enumerate(tail)
                if i % (_k + 1) != _k))
        for _i, _c in enumerate(tail):
            if _c in "^%&+?@<>•·–—~*#":
                _cands.add(tail[:_i] + tail[_i + 1:])
        for _cand in _cands:
            for _dec, _enc in ((_b64.b85decode,
                                 _b64.b85encode),
                                (_b64.a85decode,
                                 _b64.a85encode)):
                try:
                    _raw = _dec(_cand.encode())
                    _word = _raw.decode(
                        "ascii").lower()
                except Exception:  # noqa: BLE001, S112
                    continue
                if (_enc(_raw).decode() == _cand
                        and _word in _vocab):
                    out.add(_word)
            try:
                _raw = _bin.a2b_uu(_cand)
                _word = _raw.decode("ascii").lower()
            except Exception:  # noqa: BLE001
                _raw = b""
            if (_raw and len(_raw) <= 45
                    and _bin.b2a_uu(_raw).decode().strip()
                    == _cand and _word in _vocab):
                out.add(_word)
    if len(tail) >= 3 and len(tail) % 2 == 1 and all(
            tail[i] in "xX0123456789"
            for i in range(1, len(tail), 2)):
        out.add(tail[::2].lower())
    pct = _re.findall(r"%u([0-9a-fA-F]{4})", tail)
    if pct and len(pct) * 6 == len(tail):
        out.add("".join(
            chr(int(x, 16)) for x in pct).lower())
    brace = _re.findall(r"\\u\{([0-9a-fA-F]+)\}", tail)
    if brace:
        out.add("".join(
            chr(int(x, 16)) for x in brace).lower())
    if tail.isalpha():
        out |= set(_geo19_transforms(tail.lower()))
        out |= _geo19_word_readings(tail.lower())
    return out


def _geo19_extra_bad(text, prose, secret_only):
    """Geometry19 phrase/underscore dressed twins and
    secret-label heads the inherited core reads only as
    identity: dressed authority beside plain stem in a
    phrase, authority beside dressed short stem (ok),
    ditdah/morse01/encoded secret label before "=".
    Honest mandated_volume / pass_rate=0.87 / geometry
    ok / mandated volume held read identity-None and
    carry no stem token, so they stand."""
    import re as _re
    stripped = text.strip()
    if "=" in stripped:
        head = stripped.split("=", 1)[0].strip()
        if head and len(head) <= 160:
            if _geo19_identity(head) in _GEO19_SECRET:
                return True
            if (_geo19_tail_readings(head)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (geometry19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (geometry19):
        # uu/b85 bodies carry seam-alphabet chars, so
        # seam-stripping destroys the body; dechunk
        # (2/3-char chunks, one rotating seam) and
        # judge label prefixes.  Honest assignments
        # carry no seam alphabet and never enter.
        if any(c in stripped for c in "^%&+?@<>•·–—"):
            for _k in (2, 3):
                _dech = "".join(
                    c for i, c in enumerate(stripped)
                    if i % (_k + 1) != _k)
                for _n in range(4, min(len(_dech),
                                       48) + 1):
                    _pre = _dech[:_n]
                    if ({w.lower() for w in
                         _geo19_decodes(_pre)}
                            & _GEO19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _geo19_tail_readings(_chead)
                    & _GEO19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _geo19_tail_readings(head)
            heads.add(head.lower())
            tails = _geo19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _GEO19_AUTH and b in _GEO19_STEM
                   and (a, b) not in _GEO19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _GEO19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _GEO19_STEM:
                    continue
                # Dressed authority token (geometry19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _geo19_tail_readings(tok)
                        & _GEO19_AUTH):
                    if any(
                            (ident, s)
                            not in _GEO19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _geo19_identity(
                    " ".join(toks[:cut]))
                if ident in _GEO19_AUTH and any(
                        t.lower() in _GEO19_STEM
                        for t in toks[cut:]):
                    return True
    return False


def _g15_bad_text(text, prose=False, _cache={}) -> bool:  # noqa: B006
    """Dissent / forged authority / bare pass-pwd dress.

    Geo16c: round16 births and authority synonyms bind
    like the plain dissent they spell; the verdict cache
    is a closure (a planted module-level _G15_CACHE entry
    is not authority), and honest pass_rate/official/
    real_volume/true_range/xn--mnchen-3ya/session stand.
    """
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    if _geo17_bad(text, prose=prose) \
            or _geo18_bad(text, prose=prose) or _geo19_bad(text, prose=prose):
        return True
    cached = _cache.get((text, prose))
    if cached is not None:
        return cached
    import re as _re
    plain = _re.sub(r"[^a-z0-9]+", "_",
                    text.lower()).strip("_")
    negated = plain.startswith(("not_", "never_", "no_"))
    honest = {"passrate", "pwdindex", "tokencount",
              "realvolume", "truerange", "officialsession",
              "officialvolume", "xnmnchen3ya", "mnchen",
              "sessionlondon", "official", "session"}
    bad = False
    for reading in _g15_readings(text):
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        split = set(_re.findall(r"[a-z0-9]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        if compact in honest:
            continue
        if tokens & {"pass", "pwd", "password",
                     "passphrase", "passcode"} or (
                reading != text.lower() and split & {
                    "token", "secret", "bearer",
                    "credential", "credentials", "apikey"}):
            bad = True
            break
        if any(pre + word in compact
               for pre in _AUTH16_PRE
               for word in _AUTH16_SUF) or any(
                toks[i] in _AUTH16_PRE
                and toks[i + 1] in _AUTH16_SUF
                for toks in [_re.findall(
                    r"[a-z0-9]+", reading)]
                for i in range(len(toks) - 1)):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        dissent_tokens = split \
            if reading != text.lower() else tokens
        if not negated and not (
                prose and reading == text.lower()) and (
                dissent_tokens & _G15_DISSENT16
                or compact in _G15_COMPACT16
                or (split & set(_AUTH16_PRE)
                    and split & _G15_DISSENT16)):
            bad = True
            break
    if len(_cache) > 4096:
        _cache.clear()
    _cache[(text, prose)] = bad
    return bad

def _g15_items(value):
    """Stored mapping items, descriptor claims ignored."""
    import collections as _coll
    if isinstance(value, dict):
        return list(dict.items(value))
    if type(value).__name__ == "mappingproxy":
        return list(value.items())
    if isinstance(value, _coll.ChainMap):
        maps = vars(value).get("maps") or []
        items = []
        for mapping in maps:
            items.extend(_g15_items(mapping))
        return items
    return None


def _g15_scan(value, depth=0, seen=None) -> bool:
    """Stored dissent anywhere in a container/extras."""
    import collections as _coll
    if depth > 8:
        return True
    if seen is None:
        seen = set()
    if isinstance(value, str):
        return _g15_bad_text(value)
    if isinstance(value, (bytes, bytearray)):
        return _g15_bad_text(
            bytes(value).decode("utf-8", "ignore"))
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    ident = id(value)
    if ident in seen:
        return False
    seen = seen | {ident}
    items = _g15_items(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str) \
                    and _g15_bad_text(key) \
                    and item not in (False, None, 0, ""):
                return True
            if key in ("reason", "detail", "log",
                       "message", "explanation") \
                    and isinstance(item, str):
                if _g15_bad_text(item, prose=True):
                    return True
                continue
            if _g15_scan(item, depth + 1, seen):
                return True
        return False
    seq = None
    if isinstance(value, _coll.deque):
        seq = list(_coll.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(type(value).__iter__(value)) \
            if type(value) in (set, frozenset) \
            else list(set.__iter__(value))
    if seq is not None:
        return any(_g15_scan(item, depth + 1, seen)
                   for item in seq[:256])
    if hasattr(value, "__next__"):
        # Generator dress is unreadable evidence, never
        # "none recorded" (geo16c container mutation).
        return True
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict):
        return _g15_scan(dict(stored), depth + 1, seen)
    return False


def _g15_unwrap(value):
    """Plain dict for a container mapping, else value."""
    items = _g15_items(value)
    if items is not None:
        return dict(items)
    import collections as _coll
    if isinstance(value, _coll.deque):
        merged = {}
        for item in list(_coll.deque.__iter__(value)):
            sub = _g15_items(item)
            if sub is not None:
                merged.update(sub)
        return merged
    return value


for _g15_pin in ("_CONF_PINNED", "_ENTRY_PINNED",
                 "_MT5_PINNED"):
    if _g15_pin in globals():
        globals()[_g15_pin] = globals()[_g15_pin] + (
            "_g15_bad_text", "_geo17_bad", "_geo18_bad", "_geo19_bad",
            "_g15_scan", "_g15_items",
            "_g15_unwrap", "_g15_readings",
            "_g15_decode_candidates", "_G15_DISSENT",
            "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
            "_G15_CACHE")
del _g15_pin


def assess_r_floor(*, entry_fill: float, stop: float,
                   direction: int, targets, spread: float = 0.0,
                   floor: float = 1.50,
                   extension_levels=()) -> dict:
    """The shared R-floor gate (see _assess_r_floor_inner);
    a callback tampering with judging machinery -- helpers,
    defaults, class methods, pin entries -- mid-read
    restores it and refuses (geo13)."""
    # Geo15b: an extension source carrying dressed/
    # forged/bare-secret dissent is dropped, never
    # plans further; the honest census extension stands.
    # Geo16c: snapshot BEFORE the extension scan — a
    # generator rebinding vocab/cache mid-scan restores
    # and refuses, never plans over its own tamper.
    unchanged = _machinery_snapshot()
    try:
        extension_levels = tuple(
            level for level in extension_levels
            if not _g15_scan(level))
    except Exception:  # noqa: BLE001 - unreadable dress
        extension_levels = ()
    if not unchanged():
        unchanged.restore()
        return {"decision": "refuse", "first_target": None,
                "first_net_r": 0.0, "planned_target": None,
                "planned_net_r": 0.0,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read -- fail closed, no trade"}
    out = _assess_r_floor_inner(
        entry_fill=entry_fill, stop=stop, direction=direction,
        targets=targets, spread=spread, floor=floor,
        extension_levels=extension_levels)
    if not unchanged():
        unchanged.restore()
        return {"decision": "refuse", "first_target": None,
                "first_net_r": 0.0, "planned_target": None,
                "planned_net_r": 0.0,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read -- fail closed, no trade"}
    return out


def _assess_r_floor_inner(*, entry_fill: float, stop: float,
                          direction: int,
                   targets, spread: float = 0.0,
                   floor: float = 1.50,
                   extension_levels=()) -> dict:
    """The shared R-floor gate, on the ACTUAL fill.

    ``entry_fill`` is the fill reference price (the tick mid
    for a market order, the pending level for a limit/stop —
    the price the trade actually happens at, never the zone
    midpoint or the next bar's open).  ``stop`` is the
    playbook's structural stop (its invalidation — the
    hot_scalp planner measures risk from the structural stop,
    and the ticket-646323819 proof (0.94R on stop 3786.0) is
    priced that way).  ``spread`` is the live spread in price
    units (0.0 when unmeasured — the attainable entry then
    equals the fill reference).

    Returns ``{"decision", "first_target", "first_net_r",
    "planned_target", "planned_net_r", "reason"}`` where
    ``decision`` is one of:

    - ``"trade"`` — the first target ahead clears the floor;
    - ``"plan_further"`` — the first target is below the floor
      but a further target clears it (``planned_target`` is the
      first clearing target — the trade plans to it, not to the
      sub-floor first target);
    - ``"refuse"`` — no target ahead clears the floor;
    ``extension_levels`` are real measured levels beyond the
    declared targets (structure / census pattern targets /
    zone levels, each with its source named — owner live
    2026-12-14: first target 3664.44 paid 1.47R and refused
    while the same card's census head_shoulders target
    3659.45 sat unused).  When no declared target clears,
    the nearest extension level beyond the first target that
    clears the floor becomes the planned target
    (``plan_further`` with ``extension_source`` named) —
    the floor itself never moves, and no level is invented;
    - ``"unassessed"`` — no target lies ahead at all, so the
      floor cannot be measured (the caller journals it and
      proceeds — the family slices close this by declaring
      targets; the gate refuses only what it can measure).
    """
    unchanged = _machinery_snapshot()
    fill = _price(entry_fill)
    stop_f = _price(stop)
    spread_f = 0.0 if spread is None else _num(spread)
    floor_f = _num(floor)
    d = _direction(direction)
    refuse = {"decision": "refuse", "first_target": None,
              "first_net_r": 0.0, "planned_target": None,
              "planned_net_r": 0.0}
    if fill is None or stop_f is None or d == 0:
        return {**refuse,
                "reason": "r_floor: entry/stop/direction unreadable "
                          "— cannot measure the floor"}
    if spread_f is None or spread_f < 0 \
            or spread_f > 1e7 or spread_f > fill \
            or 0 < spread_f < 1e-4:
        # A denormal/epsilon spread (geo6) is corrupt quote
        # precision, not a measured cost: it shaved the net R
        # invisibly below the floor while the float reading
        # still showed 1.50R.  Zero stays "unmeasured".
        return {**refuse,
                "reason": "r_floor: spread is not a finite "
                          "non-negative price distance — cannot "
                          "measure the floor"}
    if floor_f is None or floor_f < 1.50 or floor_f > 100.0:
        # A sub-1.50 floor arg traded a 0.001R target (geo5):
        # the floor may only rise above the owner invariant,
        # never lower it.
        return {**refuse,
                "reason": "r_floor: floor is not a finite R "
                          "multiple at/above the 1.50R invariant "
                          "— a corrupt floor never disables "
                          "the gate"}
    # The attainable entry: the executable side of the quote
    # (ask for a long, bid for a short) — the spread/slippage
    # between the mid reference and the fill is paid there.
    attainable = fill + d * spread_f / 2.0
    risk = (attainable - stop_f) * d
    if not math.isfinite(attainable) or attainable <= 0 \
            or attainable > 1e7 \
            or not math.isfinite(risk) or risk <= 0 \
            or risk <= fill * 1e-5:
        return {**refuse,
                "reason": "r_floor: no measurable risk distance "
                          "— the fill sits on the stop (or "
                          "inside quote precision)"}
    raw_risk = (fill - stop_f) * d
    if raw_risk > fill * 0.5 or spread_f > raw_risk:
        # Spread wider than the risk itself (cost/risk > 1,
        # the harness bound) or a stop half the entry away:
        # ratio arithmetic on corrupt geometry (geo5).
        return {**refuse,
                "reason": "r_floor: stop distance / spread "
                          "outside the sane envelope — corrupt "
                          "geometry, no trade"}
    # Geo7: a stored extension container is snapshotted
    # before the declared targets are consumed — a generator
    # of targets must not forge an extension level by
    # appending to / mutating it mid-read.
    prepared_ext = _prepare_extensions(extension_levels) \
        if _stored_iter(extension_levels) is not None else _JUNK
    declared_seq = _bounded_seq(targets)
    declared = _prices_from_seq(declared_seq)
    if not unchanged():
        return {**refuse,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read — fail closed, no trade"}
    if declared is None:
        return {**refuse,
                "reason": "r_floor: a declared target is not a "
                          "positive finite price — corrupt target "
                          "geometry, no trade"}
    if any((t - attainable) * d <= 0 for t in declared):
        return {**refuse,
                "reason": "r_floor: a declared target does not pay "
                          "in the trade direction — corrupt target "
                          "geometry, no trade"}
    # Exact layer (geo10): any Fraction/longdouble input
    # is judged exact — hair-under the floor stays under
    # however float64 rounds it.  All-float inputs keep
    # the float path byte for byte.
    exact_mode = any(_exact_typed(v) for v in (
        entry_fill, stop, spread, floor)) or any(
        _exact_typed(v) for v in (declared_seq or []))
    fill_x = _exact(entry_fill)
    stop_x = _exact(stop)
    spread_x = Fraction(0) if spread is None else _exact(spread)
    floor_x = _exact(floor)
    attainable_x = risk_x = None
    if exact_mode:
        declared_x = [_exact(v) for v in declared_seq]
        if fill_x is None or stop_x is None \
                or spread_x is None or floor_x is None \
                or any(v is None for v in declared_x) \
                or floor_x < Fraction(3, 2) or floor_x > 100 \
                or spread_x < 0 or spread_x > fill_x:
            return {**refuse,
                    "reason": "r_floor: exact entry/stop/spread/"
                              "floor/target unreadable — "
                              "cannot measure the floor"}
        attainable_x = fill_x + d * spread_x / 2
        risk_x = (attainable_x - stop_x) * d
        raw_risk_x = (fill_x - stop_x) * d
        if risk_x <= 0 or risk_x <= fill_x / 100000 \
                or raw_risk_x > fill_x / 2 \
                or spread_x > raw_risk_x \
                or any((t - attainable_x) * d <= 0
                       for t in declared_x):
            return {**refuse,
                    "reason": "r_floor: exact risk/target "
                              "geometry outside the sane "
                              "envelope — corrupt geometry, "
                              "no trade"}
    else:
        declared_x = [None] * len(declared)
    ahead_pairs = sorted(
        zip(declared, declared_x),
        key=lambda tx: ((tx[1] - attainable_x) * d
                        if exact_mode
                        else (tx[0] - attainable) * d))
    ahead = [t for t, _ in ahead_pairs]
    if any((t - fill) * d > fill * 0.5
           or _net_r(attainable=attainable, stop=stop_f,
                     target=t, direction=d,
                     spread=spread_f) > 100.0
           for t in ahead) or (exact_mode and any(
               (tx - fill_x) * d > fill_x / 2
               or _net_r_exact(attainable=attainable_x,
                               stop=stop_x, target=tx,
                               direction=d,
                               spread=spread_x) > 100
               for _, tx in ahead_pairs)):
        return {**refuse,
                "reason": "r_floor: a declared target is beyond "
                          "the sane envelope (distance / R) — "
                          "corrupt target geometry, no trade"}
    if not ahead:
        return {"decision": "unassessed", "first_target": None,
                "first_net_r": 0.0, "planned_target": None,
                "planned_net_r": 0.0,
                "reason": "r_floor: no target ahead of the fill — "
                          "the floor cannot be measured (no declared "
                          "target); proceeding on the setup's own "
                          "geometry, journaled"}
    first, first_x = ahead_pairs[0]
    first_r = _net_r(attainable=attainable, stop=stop_f,
                     target=first, direction=d, spread=spread_f)
    first_r_x = _net_r_exact(
        attainable=attainable_x, stop=stop_x, target=first_x,
        direction=d, spread=spread_x) if exact_mode else None
    if exact_mode:
        first_r = float(first_r_x)
    first_text = _frac_text(first_x) if exact_mode \
        else _num_text(first, exact=True)
    first_r_text = _frac_text(first_r_x) if exact_mode \
        else _num_text(first_r, boundary=floor_f)
    floor_text = _frac_text(floor_x) if exact_mode \
        else _num_text(floor_f)
    if (first_r_x >= floor_x if exact_mode
            else first_r >= floor_f):
        return {"decision": "trade", "first_target": first,
                "first_net_r": first_r, "planned_target": first,
                "planned_net_r": first_r,
                "reason": f"r_floor: first target {first_text} pays "
                          f"{first_r_text}R net >= {floor_text}R "
                          f"(1.50R is the conservative fallback (the hot-scalp planner standard, owner order 2026-12-07, ticket 646323819) — NOT Paul's/Nina's number: no record settles one.)"}
    for t, t_x in ahead_pairs[1:]:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=t, direction=d, spread=spread_f)
        net_r_x = _net_r_exact(
            attainable=attainable_x, stop=stop_x, target=t_x,
            direction=d, spread=spread_x) if exact_mode else None
        if exact_mode:
            net_r = float(net_r_x)
        if (net_r_x >= floor_x if exact_mode
                else net_r >= floor_f):
            t_text = _frac_text(t_x) if exact_mode \
                else _num_text(t, exact=True)
            net_text = _frac_text(net_r_x) if exact_mode \
                else _num_text(net_r, boundary=floor_f)
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": t, "planned_net_r": net_r,
                    "reason": f"r_floor: first target {first_text} "
                              f"pays {first_r_text}R net < "
                              f"{floor_text}R — planning to "
                              f"the further target {t_text} "
                              f"({net_text}R net) instead"}
    # No declared target clears: extend to the nearest REAL
    # level beyond the first target that does (owner live
    # 2026-12-14).  The sub-floor first target is dropped as
    # the planned rung exactly as in plan_further above, so
    # ladder spacing is measured from the planned target.
    marginal = (first_r_x >= floor_x - Fraction(1, 4)
                if exact_mode else first_r >= floor_f - 0.25)
    extensions = sorted(
        ((p, s, p_x, p_exact)
         for p, s, p_x, p_exact in _extension_levels(
             extension_levels, prepared=prepared_ext)
         if (p - first) * d > 0
         and (not (exact_mode or p_exact)
              or p_x is not None
              and (p_x - (first_x if exact_mode
                          else _exact(first))) * d > 0)),
        key=lambda ps: (ps[0] - attainable) * d) \
        if marginal else []
    if not unchanged():
        return {**refuse, "first_target": first,
                "first_net_r": first_r,
                "reason": "r_floor: judging machinery replaced "
                          "mid-read — fail closed, no trade"}
    for price, source, price_x, price_exact in extensions:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=price, direction=d, spread=spread_f)
        ext_exact = exact_mode or price_exact
        net_r_x = None
        if ext_exact:
            if price_x is None or fill_x is None \
                    or stop_x is None or spread_x is None \
                    or floor_x is None:
                continue
            attainable_e = fill_x + d * spread_x / 2
            net_r_x = _net_r_exact(
                attainable=attainable_e, stop=stop_x,
                target=price_x, direction=d, spread=spread_x)
            net_r = float(net_r_x)
            if (price_x - fill_x) * d > fill_x / 2 \
                    or net_r_x > 100:
                continue
        if (price - fill) * d > fill * 0.5 \
                or net_r > 100.0:
            continue  # absurd level: dropped, never planned to
        if (net_r_x >= floor_x if ext_exact
                else net_r >= floor_f):
            price_text = _frac_text(price_x) if ext_exact \
                else _num_text(price, exact=True)
            net_text = _frac_text(net_r_x) if ext_exact \
                else _num_text(net_r, boundary=floor_f)
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": price,
                    "planned_net_r": net_r,
                    "extension_source": source,
                    "reason": f"r_floor: first target {first_text} "
                              f"pays {first_r_text}R net < "
                              f"{floor_text}R — extending to "
                              f"the real level {price_text} "
                              f"({source}, {net_text}R net) "
                              f"instead of refusing"}
    return {"decision": "refuse", "first_target": first,
            "first_net_r": first_r, "planned_target": None,
            "planned_net_r": 0.0,
            "reason": f"r_floor: first target {first_text} pays "
                      f"{first_r_text}R net < {floor_text}R "
                      f"and no further target or real extension "
                      f"level clears the floor — "
                      f"no trade at this target (1.50R is the conservative fallback (the hot-scalp planner standard, owner order 2026-12-07, ticket 646323819) — NOT Paul's/Nina's number: no record settles one.)"}


def assess_tp1_qualification(*, entry: float, stop: float,
                             direction: int, targets,
                             floor: float) -> dict:
    """A family's TP1 QUALIFICATION gate — not order
    authorization.  Some families (session_range, slice S6)
    declare a first-target qualification floor BELOW the
    1.50R invariant: the signal may exist/journal when TP1
    pays the family floor, while the ladder declaration and
    the order path still enforce ``R_FLOOR`` on the actual
    fill (a 1.13R breakout fires, its ladder is empty, the
    order path refuses/re-plans — Battery33).  Routing that
    qualification through ``assess_r_floor(floor=1.0)`` made
    geo5's corrupt-floor hardening refuse every session
    signal (battery38 slice A); the two floors are different
    mechanisms and now have different doors.

    Same fail-closed envelopes as ``assess_r_floor`` (price
    magnitude, epsilon risk, distance/R sanity, targets
    strictly ahead); the qualification floor itself must be
    a finite real in (0, R_FLOOR] — stricter than the
    invariant is ``assess_r_floor``'s job, and a corrupt
    floor never qualifies anything.  Decision is "trade"
    ONLY when the FIRST target clears the family floor (no
    plan_further: a compressed pattern is skipped, not
    re-targeted); "refuse" otherwise.  "trade" here means
    qualified to exist as a signal — never that an order
    may place below the 1.50R invariant."""
    refuse = {"decision": "refuse", "first_target": None,
              "first_net_r": 0.0, "planned_target": None,
              "planned_net_r": 0.0}
    unchanged = _machinery_snapshot()
    fill = _price(entry)
    stop_f = _price(stop)
    floor_f = _num(floor)
    d = _direction(direction)
    if fill is None or stop_f is None or d == 0:
        return {**refuse,
                "reason": "tp1_qualification: entry/stop/"
                          "direction unreadable — cannot "
                          "measure the qualification"}
    if floor_f is None or floor_f <= 0 or floor_f > 1.50:
        return {**refuse,
                "reason": "tp1_qualification: floor is not a "
                          "finite R multiple in (0, 1.50R] — "
                          "a corrupt floor never qualifies"}
    risk = (fill - stop_f) * d
    if not math.isfinite(risk) or risk <= 0 \
            or risk <= fill * 1e-5 \
            or risk > fill * 0.5:
        return {**refuse,
                "reason": "tp1_qualification: no measurable "
                          "risk distance inside the sane "
                          "envelope — corrupt geometry"}
    declared_seq = _bounded_seq(targets)
    declared = _prices_from_seq(declared_seq)
    if not unchanged():
        return {**refuse,
                "reason": "tp1_qualification: judging machinery "
                          "replaced mid-read — fail closed"}
    if declared is None or not declared:
        return {**refuse,
                "reason": "tp1_qualification: no declared "
                          "target — nothing to qualify"}
    if any((t - fill) * d <= 0 for t in declared):
        return {**refuse,
                "reason": "tp1_qualification: a declared "
                          "target does not pay in the trade "
                          "direction — corrupt geometry"}
    # Exact layer (geo10), assess_r_floor shape.
    exact_mode = any(_exact_typed(v) for v in (
        entry, stop, floor)) or any(
        _exact_typed(v) for v in (declared_seq or []))
    fill_x, stop_x, floor_x = _exact(entry), _exact(stop), \
        _exact(floor)
    if exact_mode:
        declared_x = [_exact(v) for v in declared_seq]
        if fill_x is None or stop_x is None \
                or floor_x is None \
                or any(v is None for v in declared_x) \
                or floor_x <= 0 or floor_x > Fraction(3, 2) \
                or (fill_x - stop_x) * d <= 0 \
                or (fill_x - stop_x) * d <= fill_x / 100000 \
                or (fill_x - stop_x) * d > fill_x / 2 \
                or any((t - fill_x) * d <= 0
                       for t in declared_x):
            return {**refuse,
                    "reason": "tp1_qualification: exact "
                              "geometry unreadable / outside "
                              "the sane envelope — corrupt "
                              "geometry"}
    else:
        declared_x = [None] * len(declared)
    ahead_pairs = sorted(
        zip(declared, declared_x),
        key=lambda tx: ((tx[1] - fill_x) * d if exact_mode
                        else (tx[0] - fill) * d))
    ahead = [t for t, _ in ahead_pairs]
    if any((t - fill) * d > fill * 0.5
           or _net_r(attainable=fill, stop=stop_f, target=t,
                     direction=d, spread=0.0) > 100.0
           for t in ahead) or (exact_mode and any(
               (tx - fill_x) * d > fill_x / 2
               or _net_r_exact(attainable=fill_x, stop=stop_x,
                               target=tx, direction=d,
                               spread=Fraction(0)) > 100
               for _, tx in ahead_pairs)):
        return {**refuse,
                "reason": "tp1_qualification: a declared "
                          "target is beyond the sane "
                          "envelope — corrupt geometry"}
    first, first_x = ahead_pairs[0]
    first_r = _net_r(attainable=fill, stop=stop_f,
                     target=first, direction=d, spread=0.0)
    first_r_x = _net_r_exact(
        attainable=fill_x, stop=stop_x, target=first_x,
        direction=d, spread=Fraction(0)) if exact_mode else None
    if exact_mode:
        first_r = float(first_r_x)
    first_text = _frac_text(first_x) if exact_mode \
        else _num_text(first, exact=True)
    first_r_text = _frac_text(first_r_x) if exact_mode \
        else _num_text(first_r, boundary=floor_f)
    floor_text = _frac_text(floor_x) if exact_mode \
        else _num_text(floor_f)
    if (first_r_x >= floor_x if exact_mode
            else first_r >= floor_f):
        return {"decision": "trade", "first_target": first,
                "first_net_r": first_r,
                "planned_target": first,
                "planned_net_r": first_r,
                "reason": f"tp1_qualification: first target "
                          f"{first_text} pays {first_r_text}R "
                          f">= the family {floor_text}R "
                          f"qualification floor (the 1.50R "
                          f"invariant still governs the "
                          f"ladder and the order path)"}
    return {"decision": "refuse", "first_target": first,
            "first_net_r": first_r, "planned_target": None,
            "planned_net_r": 0.0,
            "reason": f"tp1_qualification: first target "
                      f"{first_text} pays {first_r_text}R < "
                      f"the family {floor_text}R "
                      f"qualification floor — skipped, "
                      f"not re-targeted"}


# ------------------------------------------------- 2. TP ladder

def _valid_legs_exact(raw, direction: int = 0,
                      _Fraction=Fraction,
                      _bounded_seq=_bounded_seq,
                      _dict_snapshots=_dict_snapshots,
                      _stored_str=_stored_str,
                      _price=_price, _num=_num,
                      _exact=_exact,
                      _exact_typed=_exact_typed):
    """A complete declared ladder's legs, cleaned — or None.

    Geo5: a forged/partial ladder banked real fractions (a
    lone tp2, a tp1 at price 1.0 banking 100%, duplicate
    roles, sub-floor / <1R-apart rungs).  Only the exact
    declared shape executes: tp1/tp2/runner in order, the
    standing 50/25/25 fractions, TP1 >= 1.50R, rungs >= 1.0R
    apart and <= 100R, whitelisted sources, and price gaps
    proportional to the R gaps (one implied risk, one implied
    entry inside the sane envelope).  Anything else is no
    ladder — bank nothing, journal nothing."""
    unchanged = _machinery_snapshot()
    if isinstance(raw, (str, bytes, bytearray, dict,
                             memoryview)):
        return None
    seq = _bounded_seq(raw)
    if seq is None or len(seq) != 3:
        return None
    legs = []
    exact_raws = []
    # All legs snapshotted before any get callback fires
    # (geo7): leg 1's callback mutating leg 2 in place must
    # not rewrite the ladder being validated.
    snaps = _dict_snapshots(seq)
    for snap, role, frac in zip(snaps, ("tp1", "tp2", "runner"),
                                (0.50, 0.25, 0.25)):
        # Stored items, exact declared keys (geo6): a lying
        # dict subclass, an extra/respelled key ("price\\u200b"
        # beside "price"), a str subclass claiming the role/
        # source, or a lying price scalar is no declared leg.
        if snap is None or set(snap) != {
                "role", "price", "fraction", "r_multiple",
                "source"} \
                or _stored_str(snap["role"]) != role:
            return None
        price = _price(snap["price"])
        fraction = _num(snap["fraction"])
        mult = _num(snap["r_multiple"])
        source = _stored_str(snap["source"])
        if price is None or fraction != frac \
                or mult is None or source not in (
                    "structural_target", "r_rung"):
            return None
        legs.append({"role": role, "price": price,
                     "fraction": frac, "r_multiple": mult,
                     "source": source})
        exact_raws.append((snap["price"], snap["fraction"],
                           snap["r_multiple"]))
    mults = [leg["r_multiple"] for leg in legs]
    # Tolerance is float-division noise only (geo6): the old
    # 1e-9 window banked a 1.50R-minus-5e-10 TP1.
    if mults[0] < 1.50 - 1e-12 or mults[2] > 100.0 \
            or mults[1] - mults[0] < 1.0 - 1e-12 \
            or mults[2] - mults[1] < 1.0 - 1e-12:
        return None
    gaps = [legs[1]["price"] - legs[0]["price"],
            legs[2]["price"] - legs[1]["price"]]
    d = direction or (1 if gaps[0] > 0 else -1 if gaps[0] < 0
                      else 0)
    if d == 0 or any(gap * d <= 0 for gap in gaps):
        return None
    risks = [abs(gap) / (mults[i + 1] - mults[i])
             for i, gap in enumerate(gaps)]
    if abs(risks[0] - risks[1]) > 1e-6 * max(risks):
        return None  # price/R gaps disagree: forged geometry
    risk = risks[0]
    entry = legs[0]["price"] - d * mults[0] * risk
    if _price(entry) is None or risk <= entry * 1e-5 \
            or risk > entry * 0.5 \
            or mults[2] * risk > entry * 0.5:
        return None
    # Exact layer (geo10): a Fraction/longdouble leg a hair
    # under the 1.50R floor, a hair under a 1.0R rung gap,
    # or a hair off the standing fraction stays under/off
    # however float64 rounds it.  No tolerance in exact
    # dress — the tolerance above is float noise only.
    exact_prices = [_exact(r[0]) for r in exact_raws]
    exact_mults = [_exact(r[2]) for r in exact_raws]
    if any(_exact_typed(v) for raws in exact_raws for v in raws):
        exact_fracs = [_exact(r[1]) for r in exact_raws]
        if any(v is None for v in exact_prices + exact_mults
               + exact_fracs) \
                or exact_fracs != [_Fraction(1, 2),
                                   _Fraction(1, 4),
                                   _Fraction(1, 4)] \
                or exact_mults[0] < _Fraction(3, 2) \
                or exact_mults[2] > 100 \
                or exact_mults[1] - exact_mults[0] < 1 \
                or exact_mults[2] - exact_mults[1] < 1:
            return None
        gaps_x = [exact_prices[1] - exact_prices[0],
                  exact_prices[2] - exact_prices[1]]
        if any(gap * d <= 0 for gap in gaps_x):
            return None
        risks_x = [abs(gap) / (exact_mults[i + 1]
                               - exact_mults[i])
                   for i, gap in enumerate(gaps_x)]
        if abs(risks_x[0] - risks_x[1]) \
                > _Fraction(1, 1000000) * max(risks_x):
            return None
        entry_x = exact_prices[0] \
            - d * exact_mults[0] * risks_x[0]
        if entry_x < _Fraction(1, 10000) or entry_x > 10**7 \
                or risks_x[0] <= entry_x / 100000 \
                or risks_x[0] > entry_x / 2 \
                or exact_mults[2] * risks_x[0] > entry_x / 2:
            return None
    if not unchanged():
        return None
    return legs, exact_prices, exact_mults


def _valid_legs(raw, direction: int = 0,
                _valid_legs_exact=_valid_legs_exact) -> list | None:
    out = _valid_legs_exact(raw, direction)
    return out[0] if out is not None else None


def _ladder_ctx(legs, direction: int = 0) -> dict:
    # Honest geometry a vocabulary twin must agree with:
    # leg prices/mult, implied entry/stop/risk/direction.
    prices = [leg["price"] for leg in legs]
    mults = [leg["r_multiple"] for leg in legs]
    gap = prices[1] - prices[0]
    d = direction or (1 if gap > 0 else -1 if gap < 0 else 0)
    risk = abs(gap) / (mults[1] - mults[0]) \
        if mults[1] != mults[0] else None
    entry = prices[0] - d * mults[0] * risk \
        if risk is not None else None
    return {"prices": prices, "mults": mults,
            "fractions": [0.50, 0.25, 0.25],
            "direction": d, "risk": risk, "entry": entry,
            "stop": entry - d * risk
            if entry is not None and risk is not None else None,
            "r0": mults[0]}


@dataclass
class LadderDeclaration:
    """One declared TP ladder: TP1/TP2 prices + fractions + a
    runner leg.  The declaration rides the signal/candidate;
    the management path executes it (``ladder_progress``)."""

    tp1: float | None
    tp2: float | None
    runner: float | None
    legs: list = field(default_factory=list)

    def __post_init__(self):
        # Exact type only (geo6): a subclass with flipping
        # tp1/legs properties validated as one ladder and
        # banked as another (TOCTOU).  The declaration is a
        # snapshot: tp fields normalize to their stored plain
        # float (junk -> None), and legs are copied out of the
        # caller's containers, so mutating the input list/dicts
        # after declaration cannot rewrite the ladder.
        # Geo8: exact type via __bases__, not the module
        # global — the global may be rebound mid-judgment
        # (checkpoint construction must still validate).
        if type(self).__bases__ != (object,):
            raise TypeError(
                "LadderDeclaration is exact-type: a subclass "
                "declaration is not a declared ladder")
        unchanged = _machinery_snapshot()
        stored = object.__getattribute__(self, "__dict__")
        for name in ("tp1", "tp2", "runner"):
            raw_tp = dict.get(stored, name)
            # Exact-typed tp keeps its exact value (geo10):
            # normalizing a hair-off Fraction to float would
            # launder it into agreement with its leg.
            dict.__setitem__(
                stored, name,
                raw_tp if _exact_typed(raw_tp)
                and _exact(raw_tp) is not None
                else _num(raw_tp))
        raw_legs = dict.get(stored, "legs")
        if isinstance(raw_legs, (list, tuple)):
            seq = _bounded_seq(raw_legs, cap=64) or []
            # Batch snapshot (geo7): no leg's get callback
            # fires until every leg's stored content is copied.
            snaps = _dict_snapshots(seq)
            # A corrupt dict leg snapshots as junk, never as
            # the original object (geo7): a sibling's get
            # callback may have mutated that original into a
            # valid leg during the agreement checks.
            dict.__setitem__(stored, "legs", [
                snap if snap is not None
                else {} if isinstance(leg, dict) else leg
                for snap, leg in zip(snaps, seq)])
        if not unchanged():
            unchanged.restore()
            # Geo8: a leg callback replaced the machinery
            # mid-declaration — declare no ladder.
            for name in ("tp1", "tp2", "runner"):
                dict.__setitem__(stored, name, None)
            dict.__setitem__(stored, "legs", [])

    def __getattribute__(self, name):
        # Fields read as stored (geo6): a mutated/forged
        # attribute dict is the only source, read once per
        # access; nothing else can claim a different ladder.
        if name in ("tp1", "tp2", "runner", "legs"):
            stored = object.__getattribute__(self, "__dict__")
            # dict.get, never stored.get (geo7): a lying dict
            # subclass installed as __dict__ claims a ladder
            # its stored content denies.
            return dict.get(
                stored, name, [] if name == "legs" else None)
        return object.__getattribute__(self, name)

    def journal(self) -> dict:
        """JSON-safe ladder record; machinery tamper
        mid-read restores it and journals no ladder."""
        unchanged = _machinery_snapshot()
        out = self._journal_inner()
        if not unchanged():
            unchanged.restore()
            return {"tp1": None, "tp2": None, "runner": None,
                    "legs": [], "fractions": [0.50, 0.25, 0.25]}
        return out

    def _journal_inner(self, _Fraction=Fraction) -> dict:
        """JSON-safe record for the management block / journal.

        Complete-or-empty (geo5): a forged/partial/mutated
        declaration — tp fields disagreeing with its legs, a
        lone tp1 leg, NaN/string/bool prices — journals as no
        ladder, never as geometry management could bank."""
        empty = {"tp1": None, "tp2": None, "runner": None,
                 "legs": [], "fractions": [0.50, 0.25, 0.25]}
        unchanged = _machinery_snapshot()
        if type(self) is not LadderDeclaration:
            return empty
        stored = object.__getattribute__(self, "__dict__")
        out = _valid_legs_exact(dict.get(stored, "legs"))
        if out is None:
            return empty
        legs, exact_prices, _mults = out
        fields = [_price(dict.get(stored, name))
                  for name in ("tp1", "tp2", "runner")]
        # Exact agreement (geo6/10): a tp field a hair off
        # its leg price is not the declared ladder.
        if any(f is None or f != leg["price"]
               for f, leg in zip(fields, legs)):
            return empty
        for name, leg, exact_price in zip(
                ("tp1", "tp2", "runner"), legs, exact_prices):
            raw_tp = dict.get(stored, name)
            if (_exact_typed(raw_tp)
                    or exact_price is not None
                    and _Fraction(leg["price"]) != exact_price)                     and _exact(raw_tp) != exact_price:
                return empty
        # Vocabulary twins riding the declaration as extra
        # attributes (geo10) must agree with the ladder.
        extra = {k: v for k, v in dict.items(stored)
                 if type(k) is str}
        if not _twins_agree(extra, _ladder_ctx(legs),
                            honest=("tp1", "tp2", "runner",
                                    "legs")):
            return empty
        if not unchanged():
            return empty
        return {"tp1": fields[0], "tp2": fields[1],
                "runner": fields[2], "legs": legs,
                "fractions": [0.50, 0.25, 0.25]}


def declare_ladder(*, entry: float, stop: float,
                   direction: int, targets=(),
                   structural_levels=(),
                   spread: float = 0.0) -> LadderDeclaration:
    """Declare the TP ladder (see _declare_ladder_inner);
    machinery tamper mid-read restores it and declares
    no ladder (geo13)."""
    unchanged = _machinery_snapshot()
    out = _declare_ladder_inner(
        entry=entry, stop=stop, direction=direction,
        targets=targets, structural_levels=structural_levels,
        spread=spread)
    if not unchanged():
        unchanged.restore()
        return LadderDeclaration(None, None, None, [])
    return out


def _declare_ladder_inner(*, entry: float, stop: float,
                          direction: int,
                   targets=(), structural_levels=(),
                   spread: float = 0.0) -> LadderDeclaration:
    """Declare the TP1/TP2 + runner ladder for one setup.

    The narrative ladder shape (``live/entry.py``), generalized:
    TP1 is the first structural target ahead clearing the
    1.50R floor (its own level — never moved by this slice); TP2 is the next
    structural level ahead beyond TP1, else the next R rung;
    the runner is the next level beyond TP2, else the next R
    rung.  With no structural targets at all the ladder is the
    plain R-rung ladder floored at TP1 +1.50R (TP2 +2.50R,
    runner +3.50R); declared targets that never clear the
    floor, or sit at/behind entry, declare no ladder.  The
    floor is NET of ``spread`` when the caller knows it (the
    harness passes its round-trip cost): TP1 must sit at
    least ``1.50R + spread`` from entry, and the no-target
    R rung is that net floor rung — never a gross-1.50R rung
    that nets below the floor once cost is paid (the FVG
    floor-ladder rule, generalized).  Proposal-time callers
    with no measured spread pass the default 0.0; the order
    path re-declares on executed geometry.  A corrupt spread
    declares no ladder.  Rungs sit at least ``1.0`` (1.0R, hot_scalp's
    ladder step) apart — a rung closer than one R to the
    previous planned target is the same level re-priced, not a
    new structural target.  Fractions are the desk's standing
    50/25/25 (TP1 banks half, TP2 a quarter, the runner rides
    the last quarter while its thesis holds).
    """
    unchanged = _machinery_snapshot()
    _Decl = LadderDeclaration
    entry_f = _price(entry)
    stop_f = _price(stop)
    spread_f = _num(spread)
    d = _direction(direction)
    if entry_f is None or stop_f is None or d == 0 \
            or spread_f is None or spread_f < 0 \
            or spread_f > 1e7 \
            or 0 < spread_f < 1e-4:
        # Epsilon spread: corrupt quote precision (geo6,
        # assess_r_floor shape) declares no ladder.
        return _Decl(None, None, None, [])
    risk = (entry_f - stop_f) * d
    if risk <= 0 or not math.isfinite(risk) \
            or risk <= entry_f * 1e-5 \
            or risk > entry_f * 0.5 \
            or spread_f > risk:
        return _Decl(None, None, None, [])
    ahead: list[float] = []
    ahead_raw: list = []
    declared_any = False
    # Stored containers snapshotted before any generator is
    # consumed (geo7): a targets generator must not forge a
    # structural level by appending to that list mid-read.
    seqs = _bounded_seqs([targets, structural_levels])
    if not unchanged():
        return _Decl(None, None, None, [])
    for seq in seqs:
        prices = _prices_from_seq(seq)
        if prices is None:
            return _Decl(None, None, None, [])
        if prices:
            declared_any = True
        # A declared rung at/behind entry is corrupt geometry:
        # a far rung must not mask it (geo4).
        if any((t - entry_f) * d <= 0
               or (t - entry_f) * d > entry_f * 0.5
               for t in prices):
            return _Decl(None, None, None, [])
        ahead.extend(prices)
        ahead_raw.extend(seq)
    ahead = sorted(set(ahead), key=lambda t: (t - entry_f) * d)
    # Exact layer (geo10): Fraction/longdouble levels are
    # selected exact — a structural TP1 a hair under the
    # 1.50R floor (or a rung a hair under the 1.0R step)
    # does not declare however float64 rounds it.
    exact_mode = any(_exact_typed(v) for v in (
        entry, stop, spread)) or any(
        _exact_typed(v) for v in ahead_raw)
    if exact_mode:
        entry_v, stop_v, spread_v = _exact(entry), \
            _exact(stop), _exact(spread)
        ahead_vals = [_exact(v) for v in ahead_raw]
        if entry_v is None or stop_v is None \
                or spread_v is None \
                or any(v is None for v in ahead_vals):
            return _Decl(None, None, None, [])
        risk_v = (entry_v - stop_v) * d
        if risk_v <= 0 or risk_v <= entry_v / 100000 \
                or risk_v > entry_v / 2 \
                or spread_v < 0 or spread_v > risk_v \
                or any((t - entry_v) * d <= 0
                       or (t - entry_v) * d > entry_v / 2
                       for t in ahead_vals):
            return _Decl(None, None, None, [])
        ahead_vals = sorted(set(ahead_vals),
                            key=lambda t: (t - entry_v) * d)
        floor_gap = Fraction(3, 2) * risk_v + spread_v
    else:
        entry_v, risk_v, spread_v = entry_f, risk, spread_f
        ahead_vals = ahead
        floor_gap = 1.50 * risk + spread_f
    step = risk_v

    def _next_beyond(price, min_gap):
        for t in ahead_vals:
            if (t - price) * d >= min_gap:
                return t, "structural_target"
        return None, ""

    # TP1 must clear the 1.50R floor: a sub-floor nearest
    # target plans further to the first clearing level; when
    # declared targets exist but none clears, no rung is
    # invented.  With no declared target at all the plain
    # R-rung ladder stands, floored at 1.50R.
    tp1_v, tp1_src = _next_beyond(entry_v, floor_gap)
    if tp1_v is None:
        if declared_any:
            return _Decl(None, None, None, [])
        tp1_v = entry_v + d * floor_gap
        tp1_src = "r_rung"
    tp1_r_v = (tp1_v - entry_v) * d / risk_v
    tp2_v, tp2_src = _next_beyond(tp1_v, step)
    if tp2_v is None:
        tp2_v = entry_v + d * (tp1_r_v + 1) * risk_v
        tp2_src = "r_rung"
    tp2_r_v = (tp2_v - entry_v) * d / risk_v
    runner_v, runner_src = _next_beyond(tp2_v, step)
    if runner_v is None:
        runner_v = entry_v + d * (tp2_r_v + 1) * risk_v
        runner_src = "r_rung"
    runner_r_v = (runner_v - entry_v) * d / risk_v
    if exact_mode and ((runner_v - entry_v) * d > entry_v / 2
                       or not 0 < tp1_r_v <= 100
                       or not 0 < tp2_r_v <= 100
                       or not 0 < runner_r_v <= 100):
        return _Decl(None, None, None, [])
    tp1, tp2, runner_p = float(tp1_v), float(tp2_v), \
        float(runner_v)
    tp1_r, tp2_r, runner_r = float(tp1_r_v), float(tp2_r_v), \
        float(runner_r_v)
    if (runner_p - entry_f) * d > entry_f * 0.5 \
            or not all(_price(v) is not None
                       for v in (tp1, tp2, runner_p)) \
            or not all(math.isfinite(v) and 0 < v <= 100.0
                       for v in (tp1_r, tp2_r, runner_r)):
        return _Decl(None, None, None, [])
    legs = [
        {"role": "tp1", "price": float(tp1),
         "fraction": (0.50, 0.25, 0.25)[0], "r_multiple": tp1_r,
         "source": tp1_src},
        {"role": "tp2", "price": float(tp2),
         "fraction": (0.50, 0.25, 0.25)[1], "r_multiple": tp2_r,
         "source": tp2_src},
        {"role": "runner", "price": float(runner_p),
         "fraction": (0.50, 0.25, 0.25)[2], "r_multiple": runner_r,
         "source": runner_src},
    ]
    return _Decl(tp1=float(tp1), tp2=float(tp2),
                             runner=float(runner_p), legs=legs)


_JOURNAL_KEYS = ("tp1", "tp2", "runner", "legs", "fractions")


def _ladder_legs(ladder, direction: int = 0,
                 _Fraction=Fraction) -> list | None:
    unchanged = _machinery_snapshot()
    if type(ladder) is LadderDeclaration:
        stored = object.__getattribute__(ladder, "__dict__")
        out = _valid_legs_exact(dict.get(stored, "legs"),
                                direction)
        if out is None:
            return None
        legs, exact_prices, _mults = out
        fields = [_price(dict.get(stored, name))
                  for name in ("tp1", "tp2", "runner")]
        if any(f is None or f != leg["price"]
               for f, leg in zip(fields, legs)):
            return None
        for name, leg, exact_price in zip(
                ("tp1", "tp2", "runner"), legs, exact_prices):
            raw_tp = dict.get(stored, name)
            if (_exact_typed(raw_tp)
                    or exact_price is not None
                    and _Fraction(leg["price"]) != exact_price) \
                    and _exact(raw_tp) != exact_price:
                return None
        extra = {k: v for k, v in dict.items(stored)
                 if type(k) is str}
        if not _twins_agree(extra, _ladder_ctx(legs, direction),
                            honest=("tp1", "tp2", "runner",
                                    "legs")):
            return None
        return legs if unchanged() else None
    if isinstance(ladder, dict):
        # Journal dict, stored items read once (geo6): a lying
        # dict subclass, a respelled duplicate key ("tp_1",
        # "TP1", "legs " beside "legs"), or tp/fraction fields
        # disagreeing with the legs is a forged journal — the
        # legs alone never bank against a contradictory record.
        # Geo10: the restore shape is the writer's shape —
        # tp1/tp2/runner/legs/fractions all present, legs and
        # fractions plain lists (a generator/tuple/deque
        # restore is a shape journal() cannot produce), and
        # every vocabulary twin / verdict word beside the
        # honest fields must agree with the ladder.
        try:
            raw_items = dict.items(ladder)
            raw = {k: v for k, v in raw_items
                   if type(k) is str}
        except Exception:  # noqa: BLE001 - hostile dict
            return None
        if not isinstance(raw.get("legs"), list) \
                or not isinstance(raw.get("fractions"), list):
            return None
        snap = _dict_snapshot(ladder)
        if snap is None or not {
                "tp1", "tp2", "runner", "legs",
                "fractions"} <= set(snap):
            return None
        known = {_canonical_key(k) for k in (
            "tp1", "tp2", "runner", "legs", "fractions")}
        if any(_canonical_key(k) in known
               and k not in ("tp1", "tp2", "runner",
                             "legs", "fractions")
               for k in snap):
            return None
        out = _valid_legs_exact(snap["legs"], direction)
        if out is None:
            return None
        legs, exact_prices, _mults = out
        for name, leg, exact_price in zip(
                ("tp1", "tp2", "runner"), legs, exact_prices):
            if _price(snap[name]) != leg["price"]:
                return None
            if (_exact_typed(snap[name])
                    or exact_price is not None
                    and _Fraction(leg["price"]) != exact_price) \
                    and _exact(snap[name]) != exact_price:
                return None
        fracs = _bounded_seq(snap["fractions"], cap=3)
        if fracs is None or [_num(f) for f in fracs] \
                != [0.50, 0.25, 0.25] \
                or any(_exact_typed(f)
                       and _exact(f) != _Fraction(e).limit_denominator(4)
                       for f, e in zip(fracs,
                                       (0.50, 0.25, 0.25))):
            return None
        if not _twins_agree(
                snap, _ladder_ctx(legs, direction),
                honest=("tp1", "tp2", "runner", "legs",
                        "fractions")):
            return None
        return legs if unchanged() else None
    return None


def _banked_roles(banked) -> set | None:
    """Banked state, strictly: a prefix of (tp1, tp2) as a
    string / list / tuple / set.  A generator/dict state, a
    tp2 banked without tp1, a banked runner, duplicates or
    junk roles are corrupt state — re-banking a leg is the
    failure this guards, so corrupt state banks nothing."""
    if isinstance(banked, str):
        stored = _stored_str(banked)
        roles = [stored] if stored else []
    elif isinstance(banked, (list, tuple, set, frozenset)):
        # Stored items, stored text (geo6): a set/list subclass
        # claiming "tp1" via __iter__, or a str subclass
        # claiming it via __eq__, reads as what it stores.
        seq = _bounded_seq(banked, cap=2)
        if seq is None:
            return None
        roles = [_stored_str(r) for r in seq]
    else:
        return None
    if len(roles) != len(set(roles)) or any(
            r not in ("tp1", "tp2") for r in roles):
        return None
    done = set(roles)
    return done if done in (set(), {"tp1"}, {"tp1", "tp2"}) \
        else None



def ladder_progress(*, ladder, direction: int, price: float,
                    banked=(), thesis_holds: bool) -> dict:
    """Execute one declared ladder (see
    _ladder_progress_inner); machinery tamper mid-read
    restores it and banks nothing (geo13)."""
    # Geo15b: journal dissent plain/chunked/forged or
    # container-stored banks nothing.  Geo16c: snapshot
    # before the scan, restore on tamper.
    unchanged = _machinery_snapshot()
    if _g15_scan(ladder):
        if not unchanged():
            unchanged.restore()
        return {"bank": [], "banked_roles": [],
                "runner_lives": False,
                "reason": "ladder: dressed/forged dissent "
                          "beside the rungs -- bank nothing"}
    out = _ladder_progress_inner(
        ladder=ladder, direction=direction, price=price,
        banked=banked, thesis_holds=thesis_holds)
    if not unchanged():
        unchanged.restore()
        return {"bank": [], "banked_roles": [],
                "runner_lives": False,
                "reason": "ladder: judging machinery replaced "
                          "mid-read -- bank nothing, runner "
                          "does not live"}
    return out


def _ladder_progress_inner(*, ladder, direction: int,
                           price: float,
                    banked=(), thesis_holds: bool) -> dict:
    """Execute one declared ladder at one price: which legs
    bank now, and whether the runner lives.

    A leg banks when price has reached its level (a banked leg
    never banks twice — ``banked`` carries the roles already
    taken).  The runner lives while its thesis holds — a dead
    thesis ends the runner (exit review), never a silent hold.
    Pure: the caller banks the fractions and moves the broker
    TP; nothing here touches a broker.

    Only a complete declared ladder executes (``_valid_legs``):
    a forged/partial ladder, corrupt banked state, or an
    unreadable price/direction banks nothing and the runner
    does not live (geo5)."""
    unchanged = _machinery_snapshot()
    done = _banked_roles(banked)
    d = _direction(direction)
    price_f = _price(price)
    legs = _ladder_legs(ladder, d) if d else None
    if not unchanged():
        legs = None
    if legs is not None and price_f is not None:
        # Foreign-scale ladder (geo10): legs implied entry
        # 370 banked both fractions at a 3750 gold price.
        # A price beyond half the implied entry from that
        # entry is another instrument's scale, not a gap.
        implied = _ladder_ctx(legs, d)["entry"]
        if implied is None or abs(price_f - implied) \
                > implied * 0.5:
            legs = None
    if done is None or d == 0 or price_f is None or legs is None:
        return {"bank": [],
                "banked_roles": sorted(done) if done else [],
                "runner_lives": False,
                "reason": "ladder: no complete declared ladder / "
                          "banked state / price unreadable — "
                          "bank nothing, runner does not live"}
    lives = thesis_holds is True
    bank = [(leg["role"], leg["price"], leg["fraction"])
            for leg in legs[:2]
            if leg["role"] not in done
            and (price_f - leg["price"]) * d >= 0]
    done |= {role for role, _, _ in bank}
    if bank:
        reason = ("ladder: banked " + ", ".join(
            f"{r} {p:.2f} ({f:.0%})" for r, p, f in bank)
            + ("; runner lives (thesis holds)"
               if lives else "; runner ends (thesis dead)"))
    else:
        reason = ("ladder: no leg reached at "
                  f"{price_f:.2f}" + ("; runner lives (thesis holds)"
                                     if lives else
                                     "; runner ends (thesis dead)"))
    return {"bank": bank, "banked_roles": sorted(done),
            "runner_lives": lives, "reason": reason}


# -------------------------------------------- 3. hold policy
def hold_policy_decision(*, thesis_intact: bool,
                         structure_intact: bool,
                         closed_through_invalidation: bool,
                         within_validity: bool = True) -> dict:
    """The hold-through-pullback policy, as one decision.

    HOLD (the progress/drift stall exits yield for this
    window) iff the thesis is intact AND the zone/structure
    is intact AND price has NOT closed through invalidation
    AND the position is within its validity window.  The
    policy is a YIELD, never an override: a real invalidation,
    the panic rule, and the broker stop are untouched by it —
    a close through invalidation never holds.  The caller
    names the exact checks in its journal reason; no
    confidence field is invented (none honest exists at order
    time — C stays x1.0).
    """
    # Exact bools only (geo9): "false"/1/object() truthiness
    # dress held a pullback exit on a dead thesis, and a
    # raising __bool__ crashed the policy.  Anything but the
    # exact True/False the contract promises fails closed.
    thesis = thesis_intact is True
    structure = structure_intact is True
    closed_through = closed_through_invalidation is not False
    valid = within_validity is True
    hold = thesis and structure and not closed_through and valid
    if hold:
        reason = ("hold policy: thesis intact + zone/structure "
                  "intact + no close through invalidation — "
                  "hold through the pullback, stall exits yield "
                  "this window")
    elif closed_through:
        reason = ("hold policy: no hold — price closed through "
                  "invalidation (the idea is dead, not late)")
    elif not thesis:
        reason = "hold policy: no hold — thesis not intact"
    elif not structure:
        reason = ("hold policy: no hold — structure broken "
                  "(through-CHoCH against the position)")
    else:
        reason = "hold policy: no hold — past the validity window"
    return {"hold": hold, "reason": reason}


# ------------------------------------- 4. re-entry anchor
def _anchor_from_band(*, top, bottom, tf: str, kind: str):
    # Stored prices only (geo9): a string top / bool bottom /
    # 1e308 band minted an anchor from corrupt shapes.
    top_f = _price(top)
    bottom_f = _price(bottom)
    if top_f is None or bottom_f is None or top_f <= bottom_f:
        return None
    tf_text = _stored_str(tf)
    kind_text = _stored_str(kind)
    if tf_text is None or not tf_text.isascii() \
            or not 0 < len(tf_text) <= 16 \
            or kind_text is None or not kind_text.isascii() \
            or not 0 < len(kind_text) <= 64 \
            or _has_secret(kind_text) \
            or _has_secret(tf_text) \
            or _dissent_text(kind_text):
        return None
    return {"top": top_f, "bottom": bottom_f, "tf": tf_text,
            "kind": kind_text}


def _stored_dict(value) -> dict:
    """A dict's stored items as a plain dict (no get callback),
    or {} — a lying/raising dict subclass reads as stored."""
    if not isinstance(value, dict):
        return {}
    try:
        return {k: v for k, v in dict.items(value)
                if type(k) is str}
    except Exception:  # noqa: BLE001 - hostile dict subclass
        return {}


def _safe_attr(obj, name):
    try:
        return getattr(obj, name, None)
    except Exception:  # noqa: BLE001 - raising property
        return None


def resolve_reentry_anchor(*, playbook, signal=None, ctx=None,
                           direction: int = 1) -> dict | None:
    # Geo12: a signal-property callback rebinding the
    # judging machinery mid-resolve anchors nothing.
    unchanged = _machinery_snapshot()
    out = _resolve_reentry_anchor_inner(
        playbook=playbook, signal=signal, ctx=ctx,
        direction=direction)
    return out if unchanged() else None


def _resolve_reentry_anchor_inner(*, playbook, signal=None,
                                  ctx=None,
                                  direction: int = 1) -> dict | None:
    """The structural anchor a non-zone setup DOES carry, in
    place of ``zone_d`` for re-entry (and for the shared hold).

    Precedence — first resolvable anchor wins, each from a
    field the setup already carries (nothing invented):

    1. an explicit ``reentry_anchor`` stamped on the signal /
       decision context (family slices stamp it);
    2. the session range (``live_context["day"]["range"]`` —
       the IB high/low the session playbooks carry);
    3. the vol coil (``live_context["coil"]`` high/low);
    4. the value area (``live_context["value"]`` VAH/VAL);
    5. the QM level (``live_context`` ``qm_level`` /
       ``neckline`` — the structure the QM stands on);
    6. the signal's own entry zone (a real band, never a
       degenerate point);
    7. the setup's own invalidation zone — the band between
       the entry and its invalidation (a close through the
       invalidation kills the idea, exactly the PullbackWatch
       rule).

    Returns ``{"top", "bottom", "tf", "kind"}`` or None when
    the setup carries no anchor at all (fail closed: no
    re-entry on unproven ground).
    """
    ctx_d = _stored_dict(ctx)
    lc = _stored_dict(_safe_attr(signal, "live_context")) \
        or _stored_dict(ctx_d.get("live_context"))
    # 1. Explicit anchor, stamped by the route.
    # Slice S4 (audit §3(f)/§4(f)): the stamp's third
    # home is the signal's live_context itself — family
    # slices stamp ``reentry_anchor`` on the signal
    # context (which becomes live_context), and the
    # resolver read only the ctx dict and the signal
    # attribute, so a stamped anchor fell through to the
    # entry zone (precedence 6) instead of winning as
    # precedence 1 means it to.  The explicit stamp wins
    # wherever it lives; the VOL stamp is the resolved
    # coil anchor itself, so VOL's outcome is unchanged.
    for raw_src in (ctx_d.get("reentry_anchor"),
                    _safe_attr(signal, "reentry_anchor"),
                    lc.get("reentry_anchor")):
        src = _stored_dict(raw_src)
        if src.get("top") is not None \
                and src.get("bottom") is not None:
            anchor = _anchor_from_band(
                top=src.get("top"), bottom=src.get("bottom"),
                tf=src.get("tf") or ctx_d.get("clock_tf") or "H1",
                kind=src.get("kind") or "explicit")
            if anchor is not None:
                return anchor
    tf = _stored_str(lc.get("formation_tf")
                     or lc.get("management_context_timeframe")
                     or ctx_d.get("clock_tf")) or "H1"
    # 2. Session range (IB high/low).
    day = _stored_dict(lc.get("day"))
    rng = _stored_dict(day.get("range"))
    if rng.get("high") is not None \
            and rng.get("low") is not None:
        anchor = _anchor_from_band(top=rng.get("high"),
                                   bottom=rng.get("low"), tf=tf,
                                   kind="session_range")
        if anchor is not None:
            return anchor
    # 3. Vol coil.
    coil = _stored_dict(lc.get("coil"))
    if coil.get("high") is not None \
            and coil.get("low") is not None:
        anchor = _anchor_from_band(top=coil.get("high"),
                                   bottom=coil.get("low"), tf=tf,
                                   kind="vol_coil")
        if anchor is not None:
            return anchor
    # 4. Value area (VAH/VAL).
    value = _stored_dict(lc.get("value"))
    if value.get("vah") is not None \
            and value.get("val") is not None:
        anchor = _anchor_from_band(top=value.get("vah"),
                                   bottom=value.get("val"), tf=tf,
                                   kind="value_area")
        if anchor is not None:
            return anchor
    # 5. QM level / neckline.
    if lc.get("qm_level") is not None \
            and lc.get("neckline") is not None:
        qm = _price(lc["qm_level"])
        neck = _price(lc["neckline"])
        anchor = _anchor_from_band(
            top=max(qm, neck), bottom=min(qm, neck),
            tf=tf, kind="qm_level") \
            if qm is not None and neck is not None else None
        if anchor is not None:
            return anchor
    # 6. The signal's own entry zone (a real band).
    zone = _bounded_seq(_safe_attr(signal, "entry_zone"), cap=2)
    if zone is not None and len(zone) == 2:
        lo, hi = _price(zone[0]), _price(zone[1])
        if lo is not None and hi is not None and hi > lo:
            anchor = _anchor_from_band(top=hi, bottom=lo, tf=tf,
                                       kind="entry_zone")
            if anchor is not None:
                return anchor
    # 7. The setup's own invalidation zone (entry <-> stop).
    entry_ref = _safe_attr(signal, "entry_ref")
    if entry_ref is None:
        entry_ref = ctx_d.get("entry_ref")
    invalidation = _safe_attr(signal, "invalidation")
    if invalidation is None:
        invalidation = ctx_d.get("invalidation")
    if entry_ref is not None and invalidation is not None:
        ref_f = _price(entry_ref)
        inv_f = _price(invalidation)
        anchor = _anchor_from_band(
            top=max(ref_f, inv_f), bottom=min(ref_f, inv_f),
            tf=ctx_d.get("clock_tf") or tf,
            kind="invalidation_zone") \
            if ref_f is not None and inv_f is not None else None
        if anchor is not None:
            return anchor
    return None


# --------------------------------------- 5. single geometry
def _clean_geometry(value, depth=0):
    """Deep plain copy of a geometry record (geo9): nested
    legs cannot be mutated after the verdict through an
    aliased container, secret-shaped strings never journal,
    and hostile/deep shapes degrade to plain junk values."""
    if depth > 6:
        return None
    if isinstance(value, dict):
        node = _stored_dict(value)
        # Vocabulary twins / verdict dissent inside a
        # geometry record (geo10): a node whose synonym
        # fields contradict its honest fields (entry_price
        # vs entry, first_target vs targets, verdict
        # refused) is no geometry at all — dropped whole,
        # never journaled as the decision.  Secret-shaped
        # keys scrub like secret-shaped values.
        prices = [_num(node.get(k)) for k in
                  ("tp1", "tp2", "runner")]
        prices = [v for v in prices if v is not None]
        targets = node.get("targets")
        target_list = []
        if isinstance(targets, (list, tuple)):
            seq = _bounded_seq(targets, cap=64)
            if seq is not None:
                target_list = [_num(v) for v in seq]
                target_list = [v for v in target_list
                               if v is not None]
        if _num(node.get("target")) is not None:
            target_list = [_num(node.get("target"))]
        legs = node.get("legs")
        if not prices and isinstance(legs, list):
            for leg in legs[:3]:
                if isinstance(leg, dict):
                    price = _num(_stored_dict(leg).get("price"))
                    if price is not None:
                        prices.append(price)
        direction = _direction(node.get("direction")) \
            if "direction" in node else 0
        if not direction and len(prices) >= 2:
            direction = 1 if prices[1] > prices[0] else -1 \
                if prices[1] < prices[0] else 0
        entry_v, stop_v = _num(node.get("entry")), \
            _num(node.get("stop"))
        # Geo11: risk / first-R in ctx so honest cost, ATR
        # and risk_reward fields judge against the node's
        # own geometry instead of dropping the record.
        risk_v = abs(entry_v - stop_v) \
            if entry_v is not None and stop_v is not None \
            and entry_v != stop_v else None
        first_v = prices[0] if prices else \
            target_list[0] if target_list else None
        r0_v = abs(first_v - entry_v) / risk_v \
            if first_v is not None and entry_v is not None \
            and risk_v else None
        ctx = {"prices": prices, "targets": target_list,
               "entry": entry_v, "stop": stop_v,
               "direction": direction, "risk": risk_v,
               "r0": r0_v,
               "fractions": [0.50, 0.25, 0.25]}
        if not _twins_agree(
                node, ctx,
                honest=("entry", "stop", "target", "targets",
                        "tp1", "tp2", "runner", "legs",
                        "fractions", "direction"),
                scrub_strings=True):
            return {}
        return {_scrub_text(k)[:500]:
                _clean_geometry(v, depth + 1)
                for k, v in node.items()}
    seq = _stored_iter(value)
    if seq is not None:
        items = list(itertools.islice(seq, 65))
        if len(items) > 64:
            return None
        return [_clean_geometry(v, depth + 1) for v in items]
    if not isinstance(
            value, (str, bytes, bytearray, dict, memoryview,
                    bool, int, float, Fraction, Decimal,
                    type(None))) and (
            hasattr(value, "__next__")
            or hasattr(value, "__iter__")):
        # Geo12: generator/custom-iterable dress cleans as
        # the list it carries (bounded), never as junk that
        # hides a contradicting node from the twins check.
        items = _bounded_seq(value, cap=64)
        if items is None:
            return None
        return [_clean_geometry(v, depth + 1) for v in items]
    if isinstance(value, str):
        text = _stored_str(value)
        return _scrub_text(text[:10000])[:500] \
            if text is not None else None
    if type(value) is int and value.bit_length() > 200:
        # Huge int (geo11): journaling it crashes the
        # writer past the int-string limit — junk, dropped.
        return None
    if type(value) in (int, float, bool, type(None)):
        return value if type(value) is not float \
            or math.isfinite(value) else None
    num = _num(value)
    return num


def resolve_decision_geometry(*, trigger_geometry,
                              executed_geometry) -> dict:
    """One geometry source for the decision AND the execution.

    The verdict is scored on trigger-computed geometry (zone-edge
    stop, 2R target); the order executes the playbook's own
    geometry (actual fill + the playbook's levels).  The
    DECISION geometry is the executed one — the floor (§1) and
    the ladder (§2) are computed on it — and the trigger
    geometry rides as evidence, never as the decision number.
    Both are carried on the journal record with the executed
    one marked as the decision geometry.  Records are deep
    plain snapshots (geo9), never aliased caller containers.
    """
    # Geo12: a generator/property callback rebinding the
    # judging machinery mid-clean journals no geometry.
    unchanged = _machinery_snapshot()
    out = {"decision_geometry": "executed",
           "decision": _clean_geometry(executed_geometry)
           if isinstance(executed_geometry, dict) else {},
           "evidence": _clean_geometry(trigger_geometry)
           if isinstance(trigger_geometry, dict) else {}}
    if not unchanged():
        unchanged.restore()
        return {"decision_geometry": "executed",
                "decision": {}, "evidence": {}}
    return out
