"""Judgment (owner order 2026-11-27 — the formula core is
RETIRED, and no AI judges a trade).

"What you build is just code-set conditions you align
together for it to follow" — that shape is dead.  "You just
need to fix the code" (owner, 2026-11-27) — the brain
having to use a key is a drag, and an AI looking at the
market is not a system.  So the judgment is CODE, always.
No LLM/AI judges a trade (owner ruling 2026-10-23: LLM out
of the live decision path, explanation drafting only).

The judgment, in his words (2026-10-23): market-state
estimation → competing scenarios → evidence evaluation →
decision/abstention.

CODE (this module) — the verdict is the scenarios
competing on the market's own measured evidence:
- Market-state estimation: the measured evidence
  (``DecisionStructure``) — displacement vs absorption,
  acceptance-by-closes, follow-through, phase by structure,
  HTF bias, Asymmetry.  The measurement reads the bars at
  decision time through the organs that already measure them
  (live/displacement.py's thresholds, live/asymmetry.py's
  score, the funnel's HTF biases and regime label) — never
  a hand-set prior, weight, or bar.
- Competing scenarios: LONG and SHORT.  The evidence
  supports the scenario with more reads behind it.  A tie
  is a conflict; no reads is no evidence.  The support
  comparison is the competition — not a ratio bar.  A take
  needs at least 2 measured reads (a count floor, not a
  threshold on any one read).  The 26 Nov case is the
  proof it must be support, not unanimity: the evidence
  supported LONG 3-to-2 and the verdict followed LONG.
- Evidence evaluation: the decision follows the supported
  scenario — but only when the candle sequence has answered
  at the level (a reaction read for the candidate): a level
  is a question, the candle sequence is the answer.
  Confirmations are evidence, never vetoes.  The payoff is
  the structure's own geometry, recorded, never a verdict
  condition — "no target" is not a trade-existence fact.
- Decision/abstention: take when the supported scenario is
  the candidate's and the reaction has answered; abstain
  when the evidence supports neither, conflicts, fights
  the candidate, or the reaction has not answered.
- Hard stops ONLY for trade-existence facts.  The verdict
  must change when the evidence changes — the test proves
  it (same setup, two different market-structure inputs,
  verdict changes), and the 26 Nov screenshot case is the
  acceptance case (a pullback sell against an upward
  displacement reads BUY, not SELL).

EXPLANATION DRAFTING (execution/judgment_brain.py): a
brain, if one is configured, drafts a plain-words
explanation of a verdict ALREADY DECIDED — never the
decision.  The live order path never consults it.  The
GS_JUDGMENT_BRAIN_* env vars configure the drafting
provider only; they gate no trade decision.

Hard risk invariants stay OUTSIDE this model (the ruling):
the friction gate, RiskGuards/RiskPool and the drawdown
halt keep their own authority on the order path; a judgment
verdict never steers, sizes, gates or vetoes an order.

Evidence honesty rules (mirroring the funnel record's own
doctrine):
- Correlated evidence counts ONCE per correlation group (the
  record's ``evidence_groups``): ten prints of one detector
  are one vote, not ten.
- Counter-bias and counter-thesis evidence is WEIGHED, never
  a veto (M5 counter-D1 = penalty/evidence, never a hard
  block).
- Absent inputs stay absent: no targets -> the journey room
  is the continuation payoff; no score -> no score edge.
  Nothing is invented to fill a gap.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from itertools import islice as _islice

from .census_reads import (
    CENSUS_READ_NAMES,
)
from .census_reads import (
    census_reads as _census_reads,
)
from .funnel import (
    CATEGORY_DIRECTION,
    CATEGORY_INVALID_GEOMETRY,
    CATEGORY_QUALITY,
    CATEGORY_REGIME,
)

# The displacement organ's own thresholds (live/displacement.py):
# a leg of >= 1.5 ATR in <= 3 entry bars is displacement; >= 1.0
# ATR is weak displacement.  Imported, never re-picked here.
try:
    from ..live.displacement import (
        DISP_MAX_M15_BARS,
        DISP_MIN_ATR,
        DISP_WEAK_MIN_ATR,
    )
except Exception:  # noqa: BLE001 - organ unavailable in a bare import
    DISP_MIN_ATR = 1.5
    DISP_WEAK_MIN_ATR = 1.0
    DISP_MAX_M15_BARS = 3


# ------------------------------------------------------------ helpers
#: Confidence calibration (audit P1): ``confidence`` is the share
#: of measured reads behind the supported scenario — a report of
#: how many reads agreed, not a probability.  With no
#: out-of-sample calibration of the read-share against realized
#: outcomes, a full-agreement share must not read as certainty:
#: the reported confidence is capped at this named, conservative
#: value, and the record names the cap and the missing
#: calibration in ``confidence_basis``.  The cap cannot flip a
#: verdict — confidence decides nothing.
CONFIDENCE_UNCALIBRATED_CAP = 0.75

#: Expected-R cap (judgment4 audit): the geometric payoff is
#: recorded evidence, and a degenerate stop distance (or a
#: fabricated room) must not journal an astronomical or
#: non-finite R that poisons every mean it touches.  The
#: recorded value caps here and the basis names the cap.
EXPECTED_R_CAP = 20.0


def _f(value, default=None):
    # Exact numbers only (judge4a): a numeric string is not a
    # measurement the desk made -- "72" asymmetry, "40" ADR and
    # "10" stop distance were coerced into recorded evidence.
    # NaN/inf is likewise absent, never a measurement.
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return default
    try:
        # Underlying value: a float/int subclass __float__
        # override lies about the stored number (intel6c:
        # F(1.0) read as a 3900 entry and took).
        out = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return default
    return out if math.isfinite(out) else default


def _exact_f(value):
    """A real measured number: exact int/float, never bool,
    never a numeric string, finite — else absent.  For the
    fields that vote or denominate R (confluence score,
    room_r), coercion fabricates evidence."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    try:
        out = float.__float__(value) if isinstance(value, float) \
            else float(int.__int__(value))
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


#: Executor price envelope (geo4b): entry/stop/target outside
#: [1e-4, 1e7] is a corrupt universe (1e307 entry, 1e-300
#: entry both judged "take" on ratio arithmetic alone).
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7


def _price_f(value):
    out = _exact_f(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _geometry_ok(entry, stop, direction) -> bool:
    """Trade-existence geometry (geo4b): envelope prices, stop
    on the adverse side, distance above the float-noise
    epsilon floor and within magnitude (<= entry; a stop
    further than the price itself is corrupt).  The floor is
    1e-9 of entry, not the order path's 1e-5: judgment is the
    evidence layer (a merely tight stop still judges, its
    expected_r capped — judgment4 pin), while the executor /
    geometry floor enforce the tradable epsilon downstream."""
    if entry is None or stop is None or direction not in (1, -1):
        return False
    dist = (entry - stop) * direction
    return entry * 1e-9 < dist <= entry


def _direction(value) -> int:
    """Exactly +1/-1 (integral float ok); 1.9, True, "1", NaN
    are no direction — int() truncation fabricated a side."""
    f = _exact_f(value)
    return int(f) if f in (1.0, -1.0) else 0


def _bias(value):
    d = _direction(value)
    return d if d else None


_DROP_KEY = object()


def _plain_key(key):
    """A dict key's stored identity, or _DROP_KEY: a str
    subclass key whose __hash__/__eq__ claim "direction"
    while its stored text is "xirection" funded a take on
    a field the record never carried (judge7a evil keys).
    Non-scalar keys (a tuple subclass claiming a string
    identity) are dropped outright."""
    if isinstance(key, str):
        return str.__str__(key)
    if isinstance(key, bool) or key is None:
        return key
    if isinstance(key, int):
        return int.__int__(key)
    if isinstance(key, float):
        return float.__float__(key)
    return _DROP_KEY


def _dict(value) -> dict:
    # Plain copy of the underlying storage: a dict subclass
    # whose get() forges candidate/evidence fields is read
    # as what it actually holds (intel6c lying-dict take).
    # Keys are normalised to their stored text and the
    # first voice wins a normalised collision — a second
    # stored "direction" (hash-forged twin) never silently
    # overwrites the first (judge7a duplicate keys).
    # An oversized mapping is absent, never a truncated read
    # that could drop a dissent.
    if not isinstance(value, dict) or dict.__len__(value) > 10000:
        return {}
    out = {}
    for key, item in dict.items(value):
        plain = _plain_key(key)
        if plain is not _DROP_KEY and plain not in out:
            out[plain] = item
    return out


def _snapshot_plain(value, _depth=0, _stack=None):
    """Deep plain snapshot of an input record, taken before
    any foreign callback (frame tail/iterrows, chart-read
    to_dict) runs: those callbacks mutated the caller's
    reader/evidence dicts mid-measurement and the verdict
    read the mutation as evidence (judge7a TOCTOU).
    Scalars keep their stored values, containers become
    plain dicts/lists with normalised first-wins keys,
    unknown objects are absent."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        return float.__float__(value)
    if _depth > 32:
        return None
    _stack = set() if _stack is None else _stack
    if id(value) in _stack:
        return None
    if isinstance(value, dict):
        if dict.__len__(value) > 10000:
            return {}
        _stack = _stack | {id(value)}
        out = {}
        for key, item in dict.items(value):
            plain = _plain_key(key)
            if plain is not _DROP_KEY and plain not in out:
                out[plain] = _snapshot_plain(
                    item, _depth + 1, _stack)
        return out
    rows = None
    if isinstance(value, (list, tuple)):
        rows = _seq_items(value, 10000)
    elif isinstance(value, (set, frozenset)):
        rows = list(value) if len(value) <= 10000 else None
    if rows is not None:
        _stack = _stack | {id(value)}
        return [_snapshot_plain(item, _depth + 1, _stack)
                for item in rows]
    return None


#: Cyrillic/Greek/Armenian/small-cap glyphs that render as
#: Latin letters: a homoglyph spelling ("\u043eb", "\u0280\u1d07\u1d05")
#: is the same word a reader sees, so it is the same
#: piece/TF/read identity here (intel6c: "ob" + its Cyrillic
#: twin counted as two confluence pieces and voted; the twin
#: on the against side voted through its own opposition).
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0454": "e",
    "\u044f": "r", "\u0433": "r", "\u0434": "d", "\u0437": "e",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S", "\u0404": "E", "\u042f": "R",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03ba": "k", "\u03bd": "v",
    "\u03b5": "e", "\u03b9": "i", "\u03bc": "u", "\u03c9": "w",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0251": "a", "\u025b": "e", "\u0261": "g", "\u0269": "i",
    "\u0280": "r", "\u029f": "l", "\u1d00": "a", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0d": "m", "\u1d0f": "o", "\u1d18": "p", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u1d22": "z",
    "\u028f": "y", "\u029c": "h", "\u0262": "g", "\u0493": "f",
    "\u0452": "h", "\u0453": "r", "\u04bb": "h", "\u0451": "e",
    # judge6a: small caps / IPA / Cyrillic-ext / Greek / Armenian
    # lookalikes the first table missed ("o\u0299" was not "ob",
    # a dissent respelled with them dropped out of the vote).
    "\u0299": "b", "\u026a": "i", "\u0274": "n", "\ua731": "s",
    "\ua730": "f", "\u0259": "e", "\u0254": "o", "\u028a": "u",
    "\u0252": "a", "\u028c": "v", "\u0263": "y", "\u0266": "h",
    "\u0271": "m", "\u0272": "n", "\u014b": "n", "\u027e": "r",
    "\u0282": "s", "\u0290": "z", "\u0288": "t", "\u0256": "d",
    "\u025f": "j", "\u043f": "n", "\u044d": "e", "\u048f": "r",
    "\u0501": "d", "\u051d": "w", "\u051b": "q", "\u0525": "p",
    "\u03b2": "b", "\u03b3": "y", "\u03b4": "d", "\u03b6": "z",
    "\u03b7": "n", "\u03bb": "l", "\u03c0": "n", "\u03c3": "o",
    "\u03c2": "c", "\u03c6": "o", "\u03f2": "c", "\u03f3": "j",
    "\u03f5": "e", "\u03f9": "c", "\u03fa": "m", "\u03fd": "c",
    "\u0561": "a", "\u0565": "e", "\u056b": "i", "\u056f": "k",
    "\u0570": "h", "\u0574": "m", "\u0575": "y", "\u0576": "n",
    "\u057a": "p", "\u057c": "r", "\u057f": "t", "\u0580": "r",
    "\u0581": "c", "\u0582": "u", "\u0583": "p", "\u0586": "f",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a", "\u13b3": "w",
    "\u13bb": "h", "\u13cd": "s", "\u13d2": "r",
    "\u0142": "l", "\u0111": "d", "\u0167": "t", "\u00f8": "o",
    "\u00e6": "ae", "\u0153": "oe", "\u00f0": "d", "\u00fe": "p",
    "\u00df": "s", "\u0127": "h", "\u0131": "i", "\u0192": "f",
    "\u0196": "i", "\u019a": "l", "\u01ad": "t", "\u01b0": "u",
    "\u01b1": "u", "\u01b2": "v", "\u01b3": "y", "\u01b4": "y",
    "\u01b5": "z", "\u01b6": "z", "\u01bd": "t", "\u01be": "t",
    "\u01bf": "w", "\u026b": "l", "\u026c": "l", "\u026d": "l",
    "\u026e": "l", "\u026f": "w", "\u0270": "w", "\u0273": "n",
    "\u0275": "o", "\u0276": "oe", "\u0277": "w", "\u0278": "f",
    "\u0279": "r", "\u027a": "r", "\u027b": "r", "\u027c": "r",
    "\u027d": "r", "\u027f": "r", "\u0283": "s", "\u0284": "j",
    "\u0285": "s", "\u0286": "s", "\u0287": "t", "\u0289": "u",
    "\u028b": "v", "\u028d": "w", "\u028e": "y", "\u0291": "z",
    "\u0292": "z", "\u0293": "z", "\u0295": "r", "\u0296": "c",
    "\u0297": "c", "\u0298": "o", "\u029a": "e", "\u029d": "j",
    "\u029e": "k", "\u02a0": "q", "\u02a1": "g", "\u02a2": "g",
    "\u0141": "L", "\u0110": "D", "\u0166": "T", "\u00d8": "O",
    "\u00c6": "AE", "\u0152": "OE", "\u00d0": "D", "\u00de": "P",
    "\u0126": "H", "\u0191": "F", "\u0197": "I", "\u0198": "K",
    "\u019c": "M", "\u019d": "N", "\u019f": "O", "\u01a0": "O",
    "\u01a2": "OI", "\u01a4": "P", "\u01a6": "R", "\u01a9": "S",
    "\u01ac": "T", "\u01ae": "T", "\u01af": "U", "\u01b7": "Z",
    "\u01bc": "T",
    # judge7a: Latin/IPA lookalikes still missing ("fo\u0142low"
    # dissent dropped, "đown" bypassed thesis invalidation).
})

#: Leet digit spellings of letters, for WORD identities only
#: (confluence pieces): "0b" is "ob".  Never applied where
#: digits are significant (TF names, counts).
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b", "2": "z"})


def _exact_str(value):
    """Underlying text of a str, or None: subclass overrides
    of strip/eq/__str__ never forge an identity."""
    return str.__str__(value) if isinstance(value, str) else None


#: Secret-shaped text never journals (judge9a): a read note /
#: session / journaled block carrying "api_key=..." rode the
# ------------------------------------------------- encoded identities
#: Percent / HTML-entity / unicode-escape spellings are the
#: word a reader decodes (judge10a): "%64own" bypassed thesis
#: invalidation, "tf%5fagreement" dissent dropped out of the
#: vote, "%6fb" counted as a second confluence piece, and an
#: encoded secret key journaled verbatim.  Decode (bounded,
#: repeated for double encoding) before identity/redaction.
_PERCENT_RE = re.compile(r"%([0-9a-fA-F]{2})")
_HTML_NUM_RE = re.compile(r"&#(x[0-9a-fA-F]+|\d+);")
_HTML_NAMED_RE = re.compile(
    r"&(lowbar|equals|colon|sol|hyphen|period|commat|num|"
    r"percnt|amp|quot|apos|lpar|rpar);")
_HTML_NAMED = {"lowbar": "_", "equals": "=", "colon": ":",
               "sol": "/", "hyphen": "-", "period": ".",
               "commat": "@", "num": "#", "percnt": "%",
               "amp": "&", "quot": '"', "apos": "'",
               "lpar": "(", "rpar": ")"}
_ESCAPE_RE = re.compile(
    r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")


def _decoded_char(code: int, raw: str) -> str:
    if 32 <= code < 127:
        ch = chr(code)
        if ch.isalnum() or ch in " _-=:./%#@":
            return ch
    return raw


def _decode_encoded(text: str) -> str:
    for _ in range(3):
        prev = text
        text = _PERCENT_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1), 16), m.group(0)), text)
        text = _HTML_NUM_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1)[1:], 16)
                if m.group(1).startswith("x")
                else int(m.group(1)), m.group(0)), text)
        text = _HTML_NAMED_RE.sub(
            lambda m: _HTML_NAMED[m.group(1)], text)
        text = _ESCAPE_RE.sub(
            lambda m: _decoded_char(
                int(m.group(1) or m.group(2), 16),
                m.group(0)), text)
        if text == prev:
            break
    return text


#: Secret-shaped text never journals (judge9a/10a): compound,
#: camel, leet, homoglyph and encoded keys, quoted / "is"
#: values, bearer/basic, known token formats, and base64/hex
#: blobs decoding to a secret all rode the record verbatim.
_SECRET_KEY = (
    r"(?:[a4]p[i1][_\-\s.+]*k[e3]y"
    r"|[a4]cc[e3][s5][s5][_\-\s.+]*t[o0]k[e3]n"
    r"|r[e3]fr[e3][s5]h[_\-\s.+]*t[o0]k[e3]n"
    r"|[a4]uth(?:[_\-\s.+]*t[o0]k[e3]n)?"
    r"|p[a4][s5][s5](?:w[o0]rd|wd|phr[a4][s5][e3])?"
    r"|[s5][e3]cr[e3]t(?:[_\-\s.+]*k[e3]y)?"
    r"|pr[i1]v[a4]t[e3][_\-\s.+]*k[e3]y"
    r"|cl[i1][e3]nt[_\-\s.+]*[s5][e3]cr[e3]t"
    r"|t[o0]k[e3]n"
    r"|[a4]uth[o0]r[i1]z[a4]t[i1][o0]n"
    r"|cr[e3]d[e3]nt[i1][a4]l[s5]?)")
_SECRET_VALUE = r"""(?:"[^"]*"|'[^']*'|[^\s"',;]+)"""
_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])(" + _SECRET_KEY + r")(?![A-Za-z0-9])"
    r"(?:\s*[\"']?\s*(?:[:=]|\bis\b)\s*"
    r"(?:(?:bearer|basic)\s+)?|\s+)"
    + _SECRET_VALUE
    + r"|(?<![A-Za-z0-9])(bearer|basic)"
    r"(?:\s*[:=]\s*|\s+)" + _SECRET_VALUE
    + r"|\b(?:sk|ghp|gho|ghu|ghs|ghr|github_pat|xox[baprs])"
    r"[-_][A-Za-z0-9_-]{8,}"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"
    r"|\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"\.[A-Za-z0-9_-]{4,}")
_PEM_RE = re.compile(
    r"-----BEGIN[^-]*PRIVATE KEY-----.*", re.DOTALL)
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{16,}")


def _blob_is_secret(token: str) -> bool:
    import base64 as _b64
    raws = []
    if len(token) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in token):
        try:
            raws.append(bytes.fromhex(token))
        except ValueError:
            pass
    padded = token + "=" * (-len(token) % 4)
    try:
        raws.append(_b64.b64decode(
            padded, altchars=b"-_", validate=False))
    except Exception:  # noqa: BLE001 - not a blob
        raws.append(b"")
    for raw in raws:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text and all(32 <= ord(c) < 127 for c in text) \
                and _SECRET_RE.search(
                    _decode_encoded(text)):
            return True
    return False


def _redact_secrets(text: str) -> str:
    text = _decode_encoded(text).translate(_CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = _PEM_RE.sub("[redacted]", text)
    text = _SECRET_RE.sub(
        lambda m: f"{m.group(1) or m.group(2)}=[redacted]"
        if m.group(1) or m.group(2) else "[redacted]", text)
    return _BLOB_RE.sub(
        lambda m: "[redacted]" if _blob_is_secret(m.group(0))
        else m.group(0), text)


def _seq_items(value, cap):
    """Underlying items of a list/tuple, or None: a lying
    list subclass __iter__/__len__ never forges evidence."""
    if isinstance(value, list):
        n = list.__len__(value)
        if n > cap:
            return None
        return [list.__getitem__(value, i) for i in range(n)]
    if isinstance(value, tuple):
        n = tuple.__len__(value)
        if n > cap:
            return None
        return [tuple.__getitem__(value, i) for i in range(n)]
    return None


def _canon_label(value) -> str:
    """One identity for a label's spellings: NFKC (fullwidth
    ＯＢ = ob), zero-width/format and combining marks
    stripped (ob\\u200b, o\\u0301b, ob\\ufe0f = ob), casefolded,
    punctuation/spacing dropped.  A variant spelling is the
    same piece/TF/read — never a second vote (intel5c)."""
    value = _exact_str(value)
    if value is None:
        return ""
    if len(value) <= 16384:
        value = _decode_encoded(value)
    if len(value) > 4096:
        # Padding is not identity: a dissent name padded
        # past the cap dropped out of the vote while the
        # short support reads took (judge7a).  Compact to
        # the alphanumeric core; a core still oversized is
        # no identity at all.
        value = "".join(ch for ch in value if ch.isalnum())
        if len(value) > 4096:
            return ""
    text = unicodedata.normalize("NFKD", value).translate(
        _CONFUSABLES)
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    text = unicodedata.normalize("NFKC", text).casefold()
    # Underscore is a separator spelling, not identity:
    # "follow-through" / "follow through" / "followthrough"
    # are the follow_through read, and "o_b" is the "ob"
    # piece (judge6a: respelled dissent dropped, one piece
    # counted twice).
    return "".join(ch for ch in text if ch.isalnum())


#: The only read names the measurement can produce (census
#: families join via CENSUS_READ_NAMES when one re-earns a
#: read).  An unknown/forged name is no evidence; label
#: variants (" displacement", "Displacement") canonicalise
#: to the one read, never a second vote (intel4c).
_KNOWN_READ_NAMES = frozenset((
    "displacement", "acceptance", "follow_through",
    "htf_bias", "tf_agreement", "confluence",
    *CENSUS_READ_NAMES))
#: canonical spelling -> the read's one true name.
_KNOWN_READ_BY_CANON = {_canon_label(n): n
                        for n in _KNOWN_READ_NAMES}


def _bounded_f(value, lo: float, hi: float):
    """Exact finite number inside [lo, hi], else absent: a
    recorded field outside its measurement's own range
    (1e308 room_r / adr_pct / asymmetry) is corrupt, and
    journaling it poisons every mean it touches."""
    out = _exact_f(value)
    return out if out is not None and lo <= out <= hi else None


def _note_text(value, default: str) -> str:
    """A read's note is plain text or the default: str() of a
    forged note object crashed the measurement (judge5a)."""
    value = _exact_str(value)
    if value is not None and value.strip():
        return _redact_secrets(value)[:512]
    return default


def _clean_reads(reads) -> list:
    """Well-formed (name, ±1, note) reads only, one per
    canonical known name: malformed/unknown/duplicate-variant
    reads are no evidence, never a crash, never a 2nd vote.
    A name stated in BOTH directions contradicts itself and
    votes neither way — first-voice-wins dropped the dissent
    duplicate and a tie took (judge8a).  Leet spellings are
    the read a reader sees ("fo11ow_through" dissent dropped
    out of the vote).  An oversized aggregate is forged
    outright (the known names bound a real read list to a
    dozen) — no evidence, never a scan that misses a late
    dissent."""
    rows = _seq_items(reads, 256)
    if rows is None:
        return []
    out = {}
    contradicted = set()
    for r in rows:
        parts = _seq_items(r, 3)
        if parts is None or len(parts) != 3:
            continue
        name, d, note = parts
        if not isinstance(name, str):
            continue
        name = _KNOWN_READ_BY_CANON.get(
            _canon_label(name).translate(_LEET))
        if name is None or name in contradicted:
            continue
        d = _direction(d)
        if not d:
            continue
        if name in out:
            if out[name][1] != d:
                del out[name]
                contradicted.add(name)
            continue
        note = _exact_str(note)
        out[name] = (name, d, _redact_secrets(note)[:512]
                     if note is not None else "")
    return list(out.values())


def _islice_items(value):
    # Bounded scan without materialising a huge container
    # first (list(value.items())[:1000] copied it whole).
    if not isinstance(value, dict):
        return []
    return list(_islice(dict.items(value), 1000))


def _deep(value, _depth=0, _seen=None):
    """Sanitised deep copy for journaled blocks (aliasing:
    mutating the caller's dict must not rewrite a verdict
    already made; a cyclic / object-bearing / NaN-bearing
    block must not poison the journal record -- judge4a).
    Plain JSON scalars, str keys, bounded depth/size only."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        value = int.__int__(value)
        return value if abs(value) <= 10 ** 18 else None
    if isinstance(value, float):
        value = float.__float__(value)
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _redact_secrets(
            str.__str__(value).replace("\x00", ""))[:4096]
    if _depth > 12:
        return {} if isinstance(value, dict) else []
    _seen = set() if _seen is None else _seen
    if isinstance(value, dict):
        if id(value) in _seen:
            return {}
        _seen = _seen | {id(value)}
        out = {}
        for k, v in _islice_items(value):
            if not isinstance(k, str):
                continue
            # Sanitised-key collision ("a\\x00b" vs "ab", or a
            # 256-char truncation twin): first voice wins,
            # never a silent overwrite (intel5c).
            key = _redact_secrets(
                str.__str__(k).replace("\x00", ""))[:256]
            if key not in out:
                out[key] = _deep(v, _depth + 1, _seen)
        return out
    if isinstance(value, (list, tuple)):
        if id(value) in _seen:
            return []
        _seen = _seen | {id(value)}
        if isinstance(value, list):
            rows = [list.__getitem__(value, i) for i in
                    range(min(list.__len__(value), 1000))]
        else:
            rows = [tuple.__getitem__(value, i) for i in
                    range(min(tuple.__len__(value), 1000))]
        return [_deep(v, _depth + 1, _seen) for v in rows]
    return None


def _clean_chart_reads(chart_reads) -> dict:
    """Per-TF chart reads as plain data: a forged read object
    whose to_dict raises / returns junk is absent evidence,
    never a crash and never an unjournalable record."""
    if isinstance(chart_reads, dict) \
            and dict.__len__(chart_reads) > 64:
        # Oversized container is absent evidence, never a
        # truncated scan that drops a late dissenting TF
        # (judge9a container truncation).
        return {}
    out = {}
    # Snapshot the entries before any to_dict callback:
    # a forged read mutating the container mid-scan must
    # not rewrite which reads journal (judge7a).
    entries = list(_islice(_dict(chart_reads).items(), 64))
    for tf, read in entries:
        tf = _exact_str(tf)
        if tf is None or not tf.strip():
            continue
        try:
            plain = read.to_dict() \
                if hasattr(read, "to_dict") else read
        except (Exception, SystemExit):  # noqa: BLE001, S112
            # A forged callback raising SystemExit is absent
            # evidence, not a process exit (judge9a);
            # KeyboardInterrupt still propagates.
            continue
        if isinstance(plain, dict):
            # One identity per clock: " d1 " / "D1" / a
            # truncation twin are the same TF — first voice
            # wins, never a silent overwrite (judge5a).
            canon = _canon_label(tf).upper()
            key = canon if canon in _ALL_TFS \
                else _redact_secrets(tf.strip())[:16]
            if key not in out:
                out[key] = _deep(plain)
            elif canon in _ALL_TFS:
                # A duplicate TF contradicting itself is
                # dissent, not first-voice-wins (judge10a:
                # D1 bias +1 beside encoded D1 bias -1 took
                # on the aggregate the dissent denied).
                _old = out[key] if isinstance(
                    out[key], dict) else {}
                _new = _deep(plain)
                _old_bias = _old.get("bias")
                _new_bias = _new.get("bias") \
                    if isinstance(_new, dict) else None
                if _old_bias is None and _new_bias is not None:
                    out[key] = _new
                elif _new_bias is not None \
                        and _new_bias != _old_bias:
                    out[key] = {"bias": None}
    return out


_PHASES = ("trend", "range", "compression", "choppy",
           "reversal", "unknown")
_DISP = ("absent", "none", "weak", "strong")
_ACC = ("absent", "forming", "rejected", "accepted")
_FT = ("absent", "held", "failed", "returned")


def _enum(value, allowed, default):
    # Encoded/respelled enum is the state a reader sees
    # (judge10a): "%73trong" displacement read as absent
    # while its read voted.
    canon = _canon_label(value)
    for state in allowed:
        if _canon_label(state) == canon:
            return state
    return default


def _word_or_none(value):
    value = _exact_str(value)
    if value is not None and value.strip():
        return _redact_secrets(value.strip())[:128]
    return None


def _chart_biases(cleaned: dict) -> dict:
    """TF -> stated bias from cleaned chart reads.  A bias
    field that is not exactly -1/0/+1 is a contradictory
    stated field, recorded as None so it cannot agree."""
    out = {}
    for tf, read in _dict(cleaned).items():
        if tf not in _ALL_TFS or not isinstance(read, dict):
            continue
        read = _dict(read)
        if "bias" not in read:
            continue
        bias = _exact_f(read.get("bias"))
        out[tf] = int(bias) if bias in (-1.0, 0.0, 1.0) else None
    return out


def _tf_chart_consistent(agg, direction, cleaned,
                         oversized=False) -> bool:
    """The TF aggregate against the per-TF chart reads it
    summarises (judge9a): agree/conflict are relative to the
    candidate direction, so every stated chart bias must sit
    on its own side of the aggregate — a dissenting chart
    read omitted from, or flipped inside, the aggregate is
    dissent dropped.  No stated biases (snapshot aggregate,
    hand-built reads) keeps the aggregate-only contract."""
    if oversized:
        return False
    if not direction:
        return True
    biases = _chart_biases(cleaned)
    if not biases:
        return True
    agg = _dict(agg)
    sides = {}
    for key in ("agree", "conflict"):
        vals = agg.get(key)
        if isinstance(vals, (set, frozenset)):
            vals = list(vals) if len(vals) <= 64 else None
        else:
            vals = _seq_items(vals, 64)
        if vals is None:
            return False
        sides[key] = {_canon_label(v).upper()
                      for v in vals if isinstance(v, str)}
    for tf, bias in biases.items():
        if bias is None:
            return False
        if bias == direction and tf not in sides["agree"]:
            return False
        if bias == -direction and tf not in sides["conflict"]:
            return False
        if bias == 0 and (tf in sides["agree"]
                          or tf in sides["conflict"]):
            return False
    return True


def _parse_regime_label(label) -> dict:
    """The bedrock label is ``direction/structure/volatility/
    phase/session`` (live/regime.py ``label()``).  Parse what is
    there; absent parts stay None — never guessed."""
    out = {"direction": None, "structure": None,
           "volatility": None, "phase": None, "session": None}
    label = _exact_str(label)
    if not label:
        # str() of a forged label object crashed the
        # measurement; a non-string label is absent.
        return out
    # Separator respellings are the same label a reader
    # sees ("down.trend..." bypassed the direction read,
    # judge8a); underscores stay (clean_trend is one word).
    parts = [p for p in re.split(
        r"[/|.\s]+",
        _decode_encoded(label[:256]).strip()) if p]
    for key, part in zip(out, parts):
        out[key] = part[:64] or None
    return out


def _structure_class(regime: dict, inferred: dict) -> str:
    structure = _dict(regime).get("structure") \
        or _dict(inferred).get("regime") or ""
    structure = _canon_label(structure)
    if structure in ("cleantrend", "breakout", "trend"):
        return "trend"
    if structure in ("range", "compression", "choppy",
                     "reversal"):
        return structure
    return "unknown"


def _bias_alignment(observed: dict, direction: int) -> tuple[int, bool]:
    """(alignment in [-2, +2], d1_opposed) from the recorded HTF
    biases.  Absent bias = no vote, never an assumed one."""
    align = 0
    d1_opposed = False
    for key, is_d1 in (("bias_d1", True), ("bias_h4", False)):
        bias = _bias(_dict(observed).get(key))
        if bias is not None:
            if bias == direction:
                align += 1
            else:
                align -= 1
                if is_d1:
                    d1_opposed = True
    return align, d1_opposed


#: The timeframes that define structure for a TF-agreement read.
#: A majority computed without any of these is a lower-TF
#: majority, not a structure read.
_STRUCTURE_TFS = ("D1", "H4", "H1")

#: Reads that are CONTEXT, not the trade's own evidence: the
#: cross-timeframe agreement and the D1+H4 bias.  For a reversal
#: candidate they are evidence, never votes against — the
#: reversal's premise IS disagreement with recent structure.
_CONTEXT_READ_NAMES = ("tf_agreement", "htf_bias",
                       *CENSUS_READ_NAMES)


_ALL_TFS = ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
            "M3", "M1")


def _tf_agreement_votes(tf_agreement, majority: int,
                        direction: int) -> bool:
    """Whether the TF agreement votes its majority: at least
    one structure timeframe (D1/H4/H1) on the MAJORITY side,
    AND the stated majority agrees with the agree/conflict
    counts (agree = with candidate, conflict = against):
    a forged majority contradicting its own lists (1 agree
    vs 5 conflict claiming majority-with) is no vote.  Only
    known TF names count, duplicates once, a TF on both
    sides is no measurement at all."""
    if not isinstance(tf_agreement, dict) \
            or not majority or not direction:
        return False
    tf_agreement = _dict(tf_agreement)

    def _side(key):
        vals = tf_agreement.get(key)
        if isinstance(vals, (set, frozenset)):
            if len(vals) > 64:
                return None
            vals = list(vals)
        else:
            vals = _seq_items(vals, 64)
            if vals is None:
                return None
        out = set()
        for v in vals:
            tf = _canon_label(v).upper() \
                if isinstance(v, str) else ""
            if tf not in _ALL_TFS:
                return None
            out.add(tf)
        return out

    agree, conflict = _side("agree"), _side("conflict")
    if agree is None or conflict is None or agree & conflict:
        return False
    if majority == direction:
        if len(agree) <= len(conflict):
            return False
        majority_side = agree
    else:
        if len(conflict) <= len(agree):
            return False
        majority_side = conflict
    return any(tf in majority_side for tf in _STRUCTURE_TFS)


def _confluence_votes(confluence, direction: int) -> int:
    """The confluence direction that may vote, or 0.  Score
    is a piece COUNT (reader/snapshot both write
    len(pieces)): integral, 2..100, and equal to the unique
    pieces when pieces are stated — 1e308 is forged, not
    confluence.  An against vote needs >=2 UNIQUE against
    pieces and, when a score is stated, more against than
    for (the snapshot's symmetric rule)."""
    conf = _dict(confluence)
    conf_dir = _direction(conf.get("direction"))
    if not conf_dir:
        return 0
    score = _exact_f(conf.get("score"))
    if score is not None and (score != int(score)
                              or not 0 <= score <= 100):
        score = None
        if conf.get("score") is not None:
            return 0
    def _pieces_of(key):
        """Normalised unique piece names, or None when the
        stated aggregate is junk: a bare string / dict / junk
        entries are stated evidence in an unreadable shape --
        ignoring them voted through stated opposition, and
        one piece spelled "a"/" A " counted twice (judge4a)."""
        raw = conf.get(key)
        if raw is None:
            return set()
        rows = _seq_items(raw, 256)
        if rows is None:
            return None
        out = set()
        for a in rows:
            piece = _canon_label(a).translate(_LEET)
            # A piece identity that still carries non-ASCII
            # letters is an unreadable spelling, not a second
            # piece: stated evidence in a shape we cannot
            # canonicalise never votes (intel6c).
            if not piece or not piece.isascii():
                return None
            out.add(piece)
        return out

    pieces = _pieces_of("pieces")
    against_set = _pieces_of("against")
    if pieces is None or against_set is None:
        return 0
    if pieces & against_set:
        # A piece stated on BOTH sides is a contradictory
        # aggregate (the producers emit disjoint sets by
        # construction): double-counted, it voted through
        # its own opposition (judge5a).
        return 0
    if pieces:
        if score is not None and int(score) != len(pieces):
            return 0
        if score is None:
            score = float(len(pieces))
    against_n = len(against_set)
    if direction and conf_dir == -direction:
        if against_n < 2:
            return 0
        if score is not None and against_n <= score:
            return 0
        return conf_dir
    if score is None or score < 2:
        return 0
    if against_n and score <= against_n:
        return 0
    return conf_dir


# ------------------------------------------------------------ the measurement
#: How many recent entry-clock candles ride the chart read.
#: A presentation window, not a decision input — the verdict
#: never counts these bars; they are the record's evidence
#: of the chart at decision time.
CHART_BARS = 12


def _clean_bars(bars) -> list[dict]:
    """Chart bars as journalable evidence only: envelope
    prices forming a possible candle (low <= open/close
    <= high), one stamp type, stamps strictly increasing,
    at most the presentation window.  A hand-built
    structure journaled 1e308/-5/NaN bars and an impossible
    high<low candle rode the measured chart (judge7a)."""
    rows = _seq_items(bars, 1000) if isinstance(
        bars, (list, tuple)) else None
    if rows is None:
        return []
    out = []
    stamp_type = None
    last_stamp = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        row = _dict(row)
        stamp = row.get("t")
        if isinstance(stamp, bool) or not isinstance(
                stamp, (str, int)):
            continue
        if isinstance(stamp, str):
            stamp = str.__str__(stamp)[:64]
            if not stamp:
                continue
        else:
            stamp = int.__int__(stamp)
            if not 0 <= stamp <= 253402300799:
                # A 10**30 stamp is no bar time a chart
                # printed (judge8a unbounded stamp).
                continue
        prices = [_price_f(row.get(k)) for k in "ohlc"]
        if any(v is None for v in prices):
            continue
        open_, high, low, close = prices
        # Rounding to cents in _chart_bars can push open/
        # close a cent outside the rounded range.
        if not (low - 0.011 <= open_ <= high + 0.011
                and low - 0.011 <= close <= high + 0.011
                and low <= high + 0.011):
            continue
        if stamp_type is None:
            stamp_type = type(stamp)
        elif type(stamp) is not stamp_type \
                or stamp <= last_stamp:
            continue
        last_stamp = stamp
        out.append({"t": stamp, "o": open_, "h": high,
                    "l": low, "c": close})
    return out[-CHART_BARS:]


def _chart_bars(frame) -> list[dict]:
    """The entry-clock frame's recent candles as plain data
    (most recent last): time, open, high, low, close.  The
    chart the record carries — the bars themselves, not just
    the computed numbers.  [] when there is no frame."""
    if frame is None:
        return []
    try:
        tail = frame.tail(CHART_BARS)
        out = []
        for pos, (idx, row) in enumerate(tail.iterrows()):
            # A timestamp index reads as ISO; anything else
            # (a RangeIndex, a plain int) reads as its position.
            stamp = (idx.isoformat() if hasattr(idx, "isoformat")
                     else pos)
            if not isinstance(stamp, (str, int)) \
                    or isinstance(stamp, bool):
                stamp = pos
            # A poison candle (inf / 1e308 / NaN / negative)
            # is no chart evidence: dropped, never journaled
            # (judge6a).  A dict row reads its storage, and
            # an impossible candle (high < low, close
            # outside the range) is dropped too (judge7a).
            if isinstance(row, dict):
                row = _dict(row)
            prices = [_price_f(row[k]) for k in
                      ("open", "high", "low", "close")]
            if any(v is None for v in prices):
                continue
            if not (prices[2] <= prices[0] <= prices[1]
                    and prices[2] <= prices[3] <= prices[1]):
                continue
            out.append({
                "t": stamp[:64] if isinstance(stamp, str)
                else stamp,
                "o": round(prices[0], 2),
                "h": round(prices[1], 2),
                "l": round(prices[2], 2),
                "c": round(prices[3], 2),
            })
        return _clean_bars(out)
    except (Exception, SystemExit):  # noqa: BLE001
        # read as candles is no chart, never a crash: the
        # reaction reads are absent with it, and the chart
        # is absent with them.
        return []


def _stored_fields(structure) -> dict:
    """The structure's STORED fields, bypassing subclass
    property overrides: a lying/flipping property claimed
    reads the verdict took on while the journal recorded
    the dissent (judge6a TOCTOU)."""
    try:
        fields = vars(structure)
    except TypeError:
        return {}
    return dict(fields) if isinstance(fields, dict) else {}


def _snapshot_structure(structure) -> DecisionStructure:
    """A plain DecisionStructure carrying only stored field
    values (defaults for anything never stored)."""
    stored = _stored_fields(structure)
    plain = DecisionStructure()
    for name in plain.__dataclass_fields__:
        if name in stored:
            object.__setattr__(plain, name, stored[name])
    return plain


@dataclass
class DecisionStructure:
    """The market's own measured evidence at decision time —
    the one object the verdict reads.  Every field is a
    measurement (from the bars, the zones, the Asymmetry
    score, the HTF biases) or None (absent, never invented).

    ``reads`` is the verdict's raw material: one entry per
    measured read — (name, direction, note) — where direction
    is +1 (favours LONG), -1 (favours SHORT) or 0 (no read).
    The verdict is the scenarios competing on them: the
    scenario with more reads behind it is the one the
    evidence supports.  It never re-weighs them.  A take
    needs at least 2 measured reads (a count floor on the
    reads, not a threshold on any one read).  The Asymmetry
    score and floor are recorded as evidence only, never a
    vote; a leg retraced exactly to the entry level is a
    pullback TO the level ("returned"), not a failure."""
    # Reaction reads from the entry-clock bars (when frames given).
    displacement: str = "absent"  # absent | none | weak | strong
    displacement_direction: int = 0
    displacement_atr: float | None = None
    acceptance: str = "absent"  # absent | forming | rejected | accepted
    acceptance_direction: int = 0
    acceptance_closes: int = 0
    follow_through: str = "absent"  # absent | held | failed | returned
    follow_through_direction: int = 0
    retracement_frac: float | None = None
    # Structure reads (from the funnel's measured evidence).
    phase: str = "unknown"  # trend | range | compression | choppy | reversal | unknown
    bias_d1: int | None = None
    bias_h4: int | None = None
    asymmetry_total: float | None = None
    asymmetry_floor: float | None = None
    asymmetry_flipped: bool = False
    room_r: float | None = None
    session: str | None = None
    adr_pct: float | None = None
    # The current MarketSituation contribution, when one was
    # read into the evidence: recorded in the market-state
    # picture, never a vote on the verdict.
    situation: dict | None = None
    # The D1+H4 anchor (gs-core v0.3 port — relations.rs): the one
    # cross-timeframe rule the data supports, as a NAMED reading on
    # the record — side / strength / the biases it read / the action
    # relative to the candidate / the reason in words.  NEVER a
    # vote: the htf_bias read already votes the D1+H4 agreement
    # once (see measure_decision_structure).  Always a dict once
    # measured (None only on a hand-built structure — see
    # verdict_from_structure, which derives it then).
    anchor: dict | None = None
    # The audit-P1 market-context snapshot (execution/
    # market_context.py), when the runner built one for this
    # judgment: the versioned snapshot digest + the usage record
    # (which relationships were used / ignored / irrelevant, with
    # the reason) + which source fed the verdict's aggregates and
    # biases.  The snapshot's aggregates join ``reads`` like the
    # reader's do (see measure_decision_structure); the usage
    # record is the evidence of what the context did.
    market_context: dict | None = None
    entry_level: float | None = None
    stop_level: float | None = None
    target_level: float | None = None
    # The Paul reader's per-TF chart reads (TF -> ChartRead
    # dict), TF agreement and confluence read, when the reader
    # was run for this candidate.  Recorded as evidence on the
    # structure; the two aggregate reads (tf_agreement,
    # confluence) join ``reads`` as measured reads when they
    # vote (see measure_decision_structure) — the per-TF reads
    # themselves ride here for the journal, not as votes.
    chart_reads: dict = field(default_factory=dict)
    tf_agreement: dict = field(default_factory=dict)
    confluence: dict = field(default_factory=dict)
    # The recent entry-clock candles (the chart the record
    # carries) and the clock they belong to.  [] / None when
    # there was no frame — the reaction reads are absent
    # then, and the chart is absent with them, never invented.
    bars: list = field(default_factory=list)
    chart_tf: str | None = None
    # The census contribution (execution/census_reads.py): which
    # census families voted as reads and which stayed recorded-only
    # and why.  None when the evidence carried no census at all.
    census: dict | None = None
    reads: list = field(default_factory=list)

    def reads_for(self, direction: int) -> list:
        return [r for r in _clean_reads(
            _stored_fields(self).get("reads"))
            if r[1] == direction]

    def reads_against(self, direction: int) -> list:
        return [r for r in _clean_reads(
            _stored_fields(self).get("reads"))
            if r[1] == -direction]

    def to_dict(self) -> dict:
        """The chart read, plain data — the record's
        evidence, verbatim (the same evidence the verdict
        reads)."""
        if type(self) is not DecisionStructure:
            # Stored fields only, read once: a flipping
            # property crashed / rewrote the record.
            return DecisionStructure.to_dict(
                _snapshot_structure(self))
        # Scalar fields snapshot before chart callbacks:
        # a to_dict mutating bias/displacement/session on
        # the original journaled the mutation beside reads
        # materialised before it (judge10a TOCTOU).
        self = _snapshot_structure(self)  # noqa: PLW0642
        _closes = _exact_f(self.acceptance_closes)
        # Every plain field is materialised BEFORE the
        # chart-read to_dict callbacks run: a forged chart
        # read mutated tf_agreement mid-journal and the
        # record contradicted the verdict's evidence
        # (judge7a callback TOCTOU).
        _bars = _clean_bars(self.bars)
        _reads = [{"name": r[0], "direction": r[1],
                   "note": r[2]}
                  for r in _clean_reads(self.reads)]
        _tf_agreement = _deep(_dict(self.tf_agreement))
        _confluence = _deep(_dict(self.confluence))
        _anchor = _deep(self.anchor) \
            if isinstance(self.anchor, dict) else None
        _situation = _deep(self.situation) \
            if isinstance(self.situation, dict) \
            and self.situation else None
        _market_context = _deep(self.market_context) \
            if isinstance(self.market_context, dict) \
            and self.market_context else None
        _census = _deep(self.census) \
            if isinstance(self.census, dict) \
            and self.census else None
        _chart_reads = _clean_chart_reads(self.chart_reads)
        out = {
            "displacement": _enum(self.displacement, _DISP,
                                  "absent"),
            # Absent reaction, absent fields (judge9a): a
            # stated direction/closes/retracement behind an
            # "absent" reaction journaled a measurement the
            # record denies making.
            "displacement_direction": (
                _direction(self.displacement_direction)
                if _enum(self.displacement, _DISP, "absent")
                != "absent" else 0),
            "displacement_atr": (
                _bounded_f(self.displacement_atr, 0.0, 1e4)
                if _enum(self.displacement, _DISP, "absent")
                != "absent" else None),
            "acceptance": _enum(self.acceptance, _ACC, "absent"),
            "acceptance_direction": (
                _direction(self.acceptance_direction)
                if _enum(self.acceptance, _ACC, "absent")
                != "absent" else 0),
            "acceptance_closes": (
                int(_closes)
                if _enum(self.acceptance, _ACC, "absent")
                != "absent"
                and _closes is not None
                and _closes == int(_closes)
                and 0 <= _closes <= 1000
                else 0),
            "follow_through": _enum(self.follow_through, _FT,
                                    "absent"),
            "follow_through_direction": (
                _direction(self.follow_through_direction)
                if _enum(self.follow_through, _FT, "absent")
                != "absent" else 0),
            "retracement_frac": (
                _bounded_f(self.retracement_frac, 0.0, 100.0)
                if _enum(self.follow_through, _FT, "absent")
                != "absent" else None),
            "phase": _enum(self.phase, _PHASES, "unknown"),
            "bias_d1": _bias(self.bias_d1),
            "bias_h4": _bias(self.bias_h4),
            "asymmetry_total": _bounded_f(self.asymmetry_total, -1e6, 1e6),
            "asymmetry_floor": _bounded_f(self.asymmetry_floor, -1e6, 1e6),
            "asymmetry_flipped": self.asymmetry_flipped is True,
            "room_r": _bounded_f(self.room_r, -1000.0, 1000.0),
            "session": _word_or_none(self.session),
            "adr_pct": _bounded_f(self.adr_pct, 0.0, 10000.0),
            "entry_level": _price_f(self.entry_level),
            "stop_level": _price_f(self.stop_level),
            "target_level": _price_f(self.target_level),
            "chart": {"tf": _word_or_none(self.chart_tf),
                      "bars": _bars},
            "reads": _reads,
            "chart_reads": _chart_reads,
            "tf_agreement": _tf_agreement,
            "confluence": _confluence,
            "anchor": _anchor,
        }
        if _situation is not None:
            out["situation"] = _situation
        if _market_context is not None:
            out["market_context"] = _market_context
        if _census is not None:
            out["census"] = _census
        return out


# The reaction measure lives in live/displacement.py (the one
# definition in the repo) — the verdict and the per-TF chart
# read both call it, so a level is answered the same way on
# every clock.  Moved verbatim (Paul reader, slice 2).
from ..live.displacement import measure_reaction as _measure_reaction


def measure_decision_structure(*, candidate: dict,
                               evidence: dict | None,
                               context: dict | None,
                               frames: dict | None = None,
                               entry_tf: str | None = None,
                               decision: dict | None = None,
                               reader: dict | None = None
                               ) -> DecisionStructure:
    """Measure the market's own evidence at decision time.
    ``frames`` (TF -> bar frame) is the live path's bars;
    without them the reaction reads are absent and the
    verdict reads the funnel's measured structure only —
    never invented.  ``entry_tf`` is the playbook's own
    entry clock; the reaction is read on that frame.
    ``decision`` is the gate stack's floor result — its
    Asymmetry floor/total ride the measurement as evidence
    (the floor the funnel itself set), never as a verdict
    input.  ``reader`` is the Paul reader's measurement for
    this candidate — {"chart_reads": {TF: ChartRead},
    "tf_agreement": {...}, "confluence": {...}} — when the
    reader ran.  Its two aggregate reads join ``reads`` as
    measured reads when they vote (a strict TF majority, a
    confluence score >= 2): the take rule stays "at least 2
    measured reads + the reaction answering" — the reader's
    aggregates are measured reads like displacement or
    acceptance, not a redefinition of the rule and not a
    veto.  The per-TF reads ride the structure for the
    journal; the verdict's reaction stays the entry-TF one.
    """
    # Plain snapshots before any foreign callback (frame,
    # chart-read to_dict) can mutate the caller's records
    # mid-measurement (judge7a).  Chart-read objects ride
    # through by reference — they are journal evidence,
    # captured in a normalised container first.
    _chart_reads_raw = _dict(_dict(reader).get("chart_reads"))
    candidate = _snapshot_plain(candidate)
    candidate = candidate if isinstance(candidate, dict) else {}
    evidence = _snapshot_plain(evidence)
    evidence = evidence if isinstance(evidence, dict) else {}
    context = _snapshot_plain(context)
    context = context if isinstance(context, dict) else {}
    decision = _snapshot_plain(decision)
    reader = _snapshot_plain(reader)
    reader = reader if isinstance(reader, dict) else {}
    reader["chart_reads"] = _chart_reads_raw
    observed = _dict(evidence.get("observed"))
    inferred = _dict(evidence.get("inferred"))
    direction = _direction(candidate.get("direction"))
    # Geometry is exact-typed: "3900" is not a price the desk
    # measured (intel4c string-geometry take).
    entry = _exact_f(candidate.get("entry"))
    stop = _exact_f(candidate.get("stop"))

    regime = _parse_regime_label(context.get("regime"))
    phase = _structure_class(regime, inferred)
    situation = _dict(evidence.get("situation"))
    sit_phase = _dict(situation.get("intended")).get(
        "structure_phase")
    if phase == "unknown" and isinstance(sit_phase, str) \
            and sit_phase:
        phase = _structure_class({"structure": sit_phase}, {})

    # The candidate's own geometry is primary — including a
    # zero distance, which IS the invalid-geometry fact.
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = _f(observed.get("stop_dist"))
    targets = _seq_items(candidate.get("targets"), 64) or []
    target_level = None
    for raw in targets:
        t = _price_f(raw)
        # First target AHEAD of entry: a behind-entry level is
        # not the payoff, and must not mask a real target.
        if t is not None and stop_dist and entry \
                and direction \
                and (t - entry) * direction > entry * 1e-9 \
                and abs(t - entry) <= entry:
            target_level = t
            break
    # No target ahead: target_level stays absent.  room_r is
    # an R multiple, never a price level — reading it as one
    # journaled |2.0 - 3900| / stop as a short's expected_r.

    score_total = _f(inferred.get("score_total"))
    if score_total is None:
        score_total = _f(candidate.get("asymmetry_score"))
    floor = _f(inferred.get("floor"))
    if floor is None:
        # The funnel's floor lives on the gate stack's floor
        # result — the floor the funnel itself set.
        floor_result = _dict(_dict(decision).get("floor_result"))
        floor = _f(floor_result.get("floor"))
        if score_total is None:
            score_total = _f(floor_result.get("total"))
    # The market-context snapshot (audit P1): the versioned,
    # timestamp-aligned context the runner built from the
    # situation keeper, riding evidence["market_context"].  None
    # when the runner built none — the judgment then reads
    # exactly as before.
    # Stored storage only: a lying dict's get() claimed
    # biases/aggregates its storage contradicted (judge6a).
    market_context = _dict(evidence.get("market_context")) \
        if isinstance(evidence.get("market_context"), dict) \
        else None
    # HTF bias: the snapshot's D1/H4 states first when measured
    # (the audit's repair — the funnel's observed biases are
    # absent for the native routes, so they read null even when
    # the situation knows the bias); observed when the snapshot
    # has none; absent when neither has one.  Absent stays
    # absent, never an assumed bias.
    bias_d1 = _bias(observed.get("bias_d1"))
    bias_h4 = _bias(observed.get("bias_h4"))
    bias_d1_source = "observed" if bias_d1 is not None else "absent"
    bias_h4_source = "observed" if bias_h4 is not None else "absent"
    if market_context is not None:
        mc_d1 = _bias(market_context.get("bias_d1"))
        if mc_d1 is not None:
            bias_d1 = mc_d1
            bias_d1_source = "snapshot"
        mc_h4 = _bias(market_context.get("bias_h4"))
        if mc_h4 is not None:
            bias_h4 = mc_h4
            bias_h4_source = "snapshot"

    # The D1+H4 anchor (gs-core v0.3 port): the one cross-timeframe
    # rule the data supports, computed from the RESOLVED biases
    # (snapshot first, observed when the snapshot has none) and the
    # snapshot's per-TF regime confidences.  A NAMED reading on the
    # record, never a vote — the htf_bias read below already votes
    # the D1+H4 agreement once (correlated evidence counts once).
    from .market_context import compute_anchor

    def _regime_conf(tf: str):
        per_tf = _dict(_dict(market_context).get("per_tf"))
        digest = _dict(per_tf.get(tf))
        return _f(digest.get("regime_confidence"))

    anchor = compute_anchor(
        bias_d1=bias_d1, bias_h4=bias_h4,
        regime_conf_d1=_regime_conf("D1"),
        regime_conf_h4=_regime_conf("H4"),
        direction=direction,
        anchor_independent=(
            _dict(market_context).get("anchor_independent")
            is True))

    structure = DecisionStructure(
        phase=phase, bias_d1=bias_d1, bias_h4=bias_h4,
        anchor=anchor,
        asymmetry_total=score_total, asymmetry_floor=floor,
        asymmetry_flipped=inferred.get("score_flipped") is True,
        room_r=_exact_f(inferred.get("room_r")),
        session=_word_or_none(observed.get("session_bucket"))
        or _word_or_none(context.get("session")),
        adr_pct=_f(context.get("adr_pct")),
        situation=(_deep(situation) if situation else None),
        entry_level=entry, stop_level=stop,
        target_level=target_level)

    # Reaction reads from the entry-clock bars (live path).
    # The entry clock is the playbook's own clock (entry_tf,
    # else the candidate's intended_tf).  When that frame is
    # not in hand there is NO measurement: the reaction reads
    # stay absent and the chart stays empty.  The clock is
    # never substituted with H1 (survey finding 2.1) — a
    # missing frame is a missing measurement, not a
    # measurement on another clock — and a candidate with no
    # timeframe at all has no entry clock to measure on, so
    # the old `or "H1"` default is gone with the fallback.
    entry_frame = None
    chart_tf = None
    if isinstance(frames, dict):
        tf = _exact_str(entry_tf) \
            or _exact_str(candidate.get("intended_tf"))
        if tf:
            entry_frame = _dict(frames).get(tf)
            if entry_frame is not None:
                chart_tf = tf
    # The chart the record carries: the recent entry-clock
    # candles around the level, most recent last — the bars
    # themselves, not just the computed numbers.  No frame =
    # no chart, never invented.
    structure.chart_tf = chart_tf
    structure.bars = _chart_bars(entry_frame)
    if _geometry_ok(_price_f(entry), _price_f(stop), direction):
        # Corrupt geometry (negative/huge prices, stop on the
        # profit side, no direction) is no trade to judge —
        # the reaction organ never measures it (judge5a).
        try:
            reaction = _measure_reaction(
                entry_frame, entry=entry, stop=stop,
                direction=direction)
        except (Exception, SystemExit):  # noqa: BLE001
            # A forged frame callback is absent reaction
            # evidence, never a process exit (judge9a).
            reaction = {
                "displacement": "absent",
                "displacement_direction": 0,
                "displacement_atr": None,
                "acceptance": "absent",
                "acceptance_direction": 0,
                "acceptance_closes": 0,
                "follow_through": "absent",
                "follow_through_direction": 0,
                "retracement_frac": None}
        structure.displacement = reaction["displacement"]
        structure.displacement_direction = reaction[
            "displacement_direction"]
        structure.displacement_atr = reaction["displacement_atr"]
        structure.acceptance = reaction["acceptance"]
        structure.acceptance_direction = reaction[
            "acceptance_direction"]
        structure.acceptance_closes = reaction[
            "acceptance_closes"]
        structure.follow_through = reaction["follow_through"]
        structure.follow_through_direction = reaction[
            "follow_through_direction"]
        structure.retracement_frac = reaction["retracement_frac"]
    else:
        structure.displacement = "absent"
        structure.acceptance = "absent"
        structure.follow_through = "absent"

    # The reads: one entry per measured read.  A read votes
    # only when it was measured; absent reads cast nothing.
    reads = []
    if structure.displacement in ("weak", "strong"):
        reads.append(("displacement",
                      structure.displacement_direction,
                      f"{structure.displacement} "
                      f"{structure.displacement_atr} ATR"))
    if structure.acceptance == "accepted":
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      f"{structure.acceptance_closes}/2 closes "
                      "beyond the level"))
    elif structure.acceptance == "forming":
        # One close beyond: acceptance forming — a
        # confirming read for the displacement's
        # direction, never a vote against it.
        reads.append(("acceptance",
                      structure.acceptance_direction,
                      (f"{structure.acceptance_closes}/2 closes "
                       "beyond the level (acceptance forming)")))
    elif structure.acceptance == "rejected":
        # A rejection votes against the displacement's
        # direction: the level held, the move failed.
        if structure.displacement_direction:
            reads.append(("acceptance",
                          -structure.displacement_direction,
                          "closes rejected back inside the level"))
    if structure.follow_through == "held":
        reads.append(("follow_through",
                      structure.follow_through_direction,
                      "leg held (retraced "
                      f"{structure.retracement_frac})"))
    elif structure.follow_through == "failed":
        if structure.follow_through_direction:
            reads.append(("follow_through",
                          -structure.follow_through_direction,
                          "leg retraced "
                          f"{structure.retracement_frac}"))
    # "returned" casts no vote (see _measure_reaction): the
    # leg retraced exactly to the entry level, so there is no
    # follow-through read either way.
    # HTF bias: one read for the pair (D1 + H4 together —
    # correlated evidence counts once).
    if bias_d1 is not None or bias_h4 is not None:
        votes = [b for b in (bias_d1, bias_h4)
                 if b is not None]
        if votes and all(v == 1 for v in votes):
            reads.append(("htf_bias", 1, "D1+H4 with"))
        elif votes and all(v == -1 for v in votes):
            reads.append(("htf_bias", -1, "D1+H4 against"))
        # Split bias = no read (the timeframes disagree).
    # Asymmetry: the score and its floor stay on the record
    # as evidence (asymmetry_total / asymmetry_floor, and the
    # floor_result riding the verdict) — they are NEVER a
    # vote.  No score threshold is invented here: any
    # threshold picked would be an uncalibrated gate in
    # disguise, and the score-over-floor read is dropped.
    # The Paul reader's aggregates, when the reader ran for
    # this candidate: two measured reads, joining the count
    # floor exactly like displacement or acceptance.  A strict
    # TF majority votes its direction; a confluence score >= 2
    # votes its direction.  No majority / no confluence vote
    # is absent, never a vote against.  The per-TF chart reads
    # ride the structure for the journal (chart_reads /
    # tf_agreement / confluence) — they are not separate
    # votes, and the verdict's reaction stays the entry-TF
    # one measured above.
    # The TF agreement / confluence aggregates: the reader's when
    # the reader ran for this candidate (its chart-based
    # measurement at the level), else the snapshot's when a
    # snapshot exists (the audit's repair — the native routes
    # never get a reader, so their agreement/confluence were
    # always empty), else absent.  Exactly ONE source feeds the
    # verdict per aggregate — the snapshot never double-counts
    # the reader's measurement, and the reader never masks the
    # snapshot's.  The source is recorded on the market-context
    # block, so the record says which one the verdict read.
    reader = _dict(reader)
    reader_tf = _dict(reader.get("tf_agreement"))
    reader_cf = _dict(reader.get("confluence"))
    # A junk reader aggregate ({"note": "junk"} — no majority
    # / no direction) is not a measurement and must not mask
    # the snapshot's aggregate (intel5c): only an aggregate
    # carrying its core field counts as the reader's voice.
    # A usable-but-non-voting aggregate (score 1, split TFs)
    # still masks — exactly one source, as designed.
    if not _direction(reader_tf.get("majority")):
        reader_tf = {}
    if not _direction(reader_cf.get("direction")):
        reader_cf = {}
    if reader_tf:
        tf_agreement = reader_tf
        tf_agreement_source = "reader"
    elif market_context is not None:
        tf_agreement = _dict(market_context.get("tf_agreement"))
        tf_agreement_source = "snapshot"
    else:
        tf_agreement = {}
        tf_agreement_source = "absent"
    if reader_cf:
        confluence = reader_cf
        confluence_source = "reader"
    elif market_context is not None:
        confluence = _dict(market_context.get("confluence"))
        confluence_source = "snapshot"
    else:
        confluence = {}
        confluence_source = "absent"
    chart_reads = _dict(reader.get("chart_reads"))
    _chart_oversized = isinstance(
        _dict(reader).get("chart_reads"), dict) and \
        dict.__len__(_dict(reader).get("chart_reads")) > 64
    structure.chart_reads = _clean_chart_reads(chart_reads)
    structure.tf_agreement = _deep(tf_agreement)
    structure.confluence = _deep(confluence)
    majority = _direction(tf_agreement.get("majority"))
    if majority and _tf_agreement_votes(
            tf_agreement, majority, direction) and (
            tf_agreement_source != "reader"
            or _tf_chart_consistent(
                tf_agreement, direction,
                structure.chart_reads, _chart_oversized)):
        reads.append(("tf_agreement", majority,
                      _note_text(tf_agreement.get("note"),
                                 "TF majority agrees")))
    # A majority with the HTFs all absent does not vote (see
    # _tf_agreement_votes): the agreement still rides the
    # structure for the journal, but no read joins `reads` —
    # the verdict cannot claim a structure direction from
    # lower TFs alone.
    conf_dir = _confluence_votes(confluence, direction)
    if conf_dir:
        reads.append(("confluence", conf_dir,
                      _note_text(confluence.get("note"),
                                 "confluence votes")))
    # Census evidence: the wired census snapshot netted by
    # measurement (execution/census_reads.py).  No family
    # currently earns a read (premium/discount + named-candle
    # taxonomy demoted 2026-12-12 — failed confirmation on the
    # full inversion population), so the contribution block
    # rides the structure as recorded-only with the measured
    # reasons and `reads` is unchanged.  If a family re-earns
    # a read on fresh data, its reads join `reads` here like
    # the reader's aggregates do — evidence, never a veto.
    census_reads, census_block = _census_reads(
        evidence.get("census"), direction)
    reads.extend(census_reads)
    structure.census = census_block
    structure.reads = reads
    # The market-context record (audit P1): the snapshot digest
    # + which relationships were used / ignored / irrelevant for
    # THIS judgment, with the reason, + which source fed each
    # aggregate and bias.  Computed here — the measurement
    # decides the aggregate source, so it classifies what fed
    # the verdict.  A relationship is "used" only when the
    # snapshot fed at least one aggregate (the reader-fed case
    # records them all ignored, with the reason); the record
    # never claims a relationship fed a verdict it did not.
    if market_context is not None:
        from .market_context import classify_context_use
        aggregates_source = ("snapshot"
                             if tf_agreement_source == "snapshot"
                             or confluence_source == "snapshot"
                             else "reader")
        structure.market_context = {
            **_deep(market_context),
            "use": classify_context_use(
                _deep(market_context),
                role_map=_deep(market_context.get("role_map")),
                direction=direction,
                aggregates_source=aggregates_source),
            "tf_agreement_source": tf_agreement_source,
            "confluence_source": confluence_source,
            "bias_d1_source": bias_d1_source,
            "bias_h4_source": bias_h4_source,
        }
    return structure


def _anchor_ok(anchor, direction) -> bool:
    """A stated anchor is believed only in compute_anchor's
    exact shape, consistent with the candidate direction:
    forged side/action crashed the abstain reason (intel4c)."""
    if not isinstance(anchor, dict):
        return False
    anchor = _dict(anchor)
    side = _exact_f(anchor.get("side"))
    if side not in (1.0, -1.0, 0.0):
        return False
    side = int(side)
    action = _exact_str(anchor.get("action"))
    if action not in ("with", "against", "no_anchor",
                      "independent", "no_direction"):
        return False
    for key in ("d1_bias", "h4_bias"):
        v = anchor.get(key)
        if v is not None and _exact_f(v) not in (1.0, -1.0):
            return False
    strength = anchor.get("strength")
    if strength is not None:
        sf = _exact_f(strength)
        if sf is None or not 0.0 <= sf <= 1.0 or side == 0:
            return False
    if side != 0 and not (_exact_f(anchor.get("d1_bias")) == side
                          and _exact_f(anchor.get("h4_bias")) == side):
        return False
    if action == "against":
        return side != 0 and direction in (1, -1) \
            and side == -direction
    if action == "with":
        return side != 0 and side == direction
    if action == "no_anchor":
        return side == 0
    return True


# ------------------------------------------------------------ the verdict
def verdict_from_structure(structure: DecisionStructure,
                           candidate: dict) -> dict:
    """The verdict, from his definition (owner, 2026-10-23):
    market-state estimation → competing scenarios → evidence
    evaluation → decision/abstention.  No AI judges a trade;
    the code is the judgment, always.

    1. Market-state estimation is already done — the
       structure's reads are the evidence.
    2. Competing scenarios: LONG and SHORT.  The evidence
       supports the scenario with more reads behind it.  A
       tie is a conflict; no reads is no evidence.  The
       support comparison IS the competition — not a ratio
       bar.  A take needs at least 2 measured reads (a count
       floor, not a threshold on any one read).  The 26
       Nov case is the proof it must be support, not
       unanimity: the evidence supported LONG 3-to-2 and the
       verdict followed LONG.  Two guards on the comparison:
       a TF-agreement majority with the HTFs (D1/H4/H1) all
       absent does not vote at all (it is not a structure
       read); and for a reversal candidate (``reversal`` on
       the candidate) context reads against it (tf_agreement
       / htf_bias) are evidence, never votes — the reversal's
       premise IS disagreement with recent structure, so
       they cannot veto it, while reaction and confluence
       reads still count for and against.
    3. Evidence evaluation: the decision follows the
       supported scenario — but only when the candle sequence
       has answered at the level (a reaction read for the
       candidate): a level is a question, the candle sequence
       is the answer.  Confirmations are evidence, never
       vetoes.  The payoff is the structure's own geometry,
       recorded, never a verdict condition — "no target" is
       not a trade-existence fact, so it cannot abstain a
       trade.
    4. Decision/abstention: take when the supported scenario
       is the candidate's and the reaction has answered;
       abstain when the evidence supports neither, conflicts,
       fights the candidate, or the reaction has not
       answered.  Hard stops ONLY for trade-existence facts
       (no valid stop geometry here — the other hard stops
       live in the runner's safeguard stack, outside this
       module).

    ``confidence`` is the share of measured reads behind the
    supported scenario — a report for the audit's
    calibration, never a verdict input.  It decides nothing.
    """
    candidate = _snapshot_plain(candidate)
    candidate = candidate if isinstance(candidate, dict) else {}
    if not isinstance(structure, DecisionStructure):
        # A forged structure object is no measurement at all:
        # abstain on an empty structure, never crash/take.
        structure = DecisionStructure()
    else:
        # Stored fields, read once (judge6a): subclass
        # properties / to_dict overrides never claim evidence
        # the storage does not hold, and the journaled
        # structure is the evidence the verdict read.
        structure = _snapshot_structure(structure)
    direction = _direction(candidate.get("direction"))
    # Plain nested fields materialised BEFORE chart-read
    # callbacks run (judge9a): the cleaned chart reads are
    # evidence the TF aggregate is checked against, and a
    # callback mutating the caller's nested dicts mid-check
    # must not rewrite the evidence being judged.
    _chart_oversized = isinstance(
        structure.chart_reads, dict) and \
        dict.__len__(structure.chart_reads) > 64
    structure.tf_agreement = _deep(_dict(structure.tf_agreement))
    structure.confluence = _deep(_dict(structure.confluence))
    if isinstance(structure.situation, dict):
        structure.situation = _deep(structure.situation)
    if isinstance(structure.market_context, dict):
        structure.market_context = _deep(
            structure.market_context)
    if isinstance(structure.census, dict):
        structure.census = _deep(structure.census)
    if isinstance(structure.anchor, dict):
        structure.anchor = _deep(structure.anchor)
    structure.bars = _clean_bars(structure.bars)
    if isinstance(structure.reads, (list, tuple)):
        structure.reads = list(structure.reads)
    structure.chart_reads = _clean_chart_reads(
        structure.chart_reads)
    # A reversal candidate (PlaybookSpec.reversal, carried on the
    # candidate by the runner): the trade is entered BECAUSE price
    # turned at the zone/level, so disagreement with recent
    # structure is the premise, not evidence against it.
    reversal = candidate.get("reversal") is True
    entry = _exact_f(candidate.get("entry"))
    stop = _exact_f(candidate.get("stop"))
    if entry is not None and stop is not None:
        stop_dist = abs(entry - stop)
    else:
        stop_dist = None

    # A read contradicting its own aggregate/field is no
    # evidence (judge7a): an htf_bias read against both
    # stored biases, a tf_agreement/confluence read its
    # aggregate votes the other way, or a reaction read
    # the measured field denies all voted a take while the
    # journaled structure said the opposite.  Absent
    # aggregates keep the hand-built-reads contract; the
    # filtered list replaces structure.reads so the
    # journal is exactly what the verdict counted.
    def _consistent(read):
        name, d, _note = read
        # Stated measured fields must agree with the read
        # they claim to summarise (judge8a): "strong" on a
        # 0.2 ATR leg, accepted on 1/99 closes, held through
        # a 99% retracement all voted a take while the
        # journaled fields said the opposite.  Absent fields
        # (None atr/retracement, 0 closes) keep the
        # hand-built-reads contract; stated ones are proof.
        _atr = _exact_f(structure.displacement_atr)
        _closes = _exact_f(structure.acceptance_closes)
        _retr = _exact_f(structure.retracement_frac)
        _disp_state = _enum(structure.displacement, _DISP,
                            "absent")
        _disp_dir = _direction(structure.displacement_direction)
        if name == "displacement":
            state = _disp_state
            if state == "absent" and (_disp_dir
                                      or _atr is not None):
                # Absent displacement with a stated leg is
                # a contradictory read (judge9a).
                return False
            if state == "none":
                return False
            if state in ("weak", "strong") and _disp_dir != d:
                return False
            if state == "strong" and _atr is not None \
                    and _atr < DISP_MIN_ATR - 0.001:
                return False
            if state == "weak" and _atr is not None \
                    and _atr < DISP_WEAK_MIN_ATR - 0.001:
                return False
        elif name == "acceptance":
            state = _enum(structure.acceptance, _ACC, "absent")
            if state == "absent" and (
                    _direction(structure.acceptance_direction)
                    or (_closes is not None and _closes != 0)):
                return False
            if state in ("accepted", "forming") and _direction(
                    structure.acceptance_direction) != d:
                return False
            if state == "rejected" and _disp_dir != -d:
                return False
            if state in ("accepted", "forming", "rejected") \
                    and _disp_state == "none":
                # Acceptance is only measured behind a
                # displacement; none stated, no acceptance.
                return False
            if state in ("accepted", "forming") \
                    and _disp_dir == -d:
                return False
            if _closes is not None and _closes != 0:
                _want = {"accepted": 2.0, "forming": 1.0,
                         "rejected": 0.0}.get(state)
                if _want is not None and _closes != _want:
                    return False
        elif name == "follow_through":
            state = _enum(structure.follow_through, _FT,
                          "absent")
            if state == "absent" and (
                    _direction(
                        structure.follow_through_direction)
                    or _retr is not None):
                return False
            if state == "held" and _direction(
                    structure.follow_through_direction) != d:
                return False
            if state == "failed" and _direction(
                    structure.follow_through_direction) != -d:
                return False
            if state == "returned":
                return False
            if state in ("held", "failed") and _disp_dir \
                    and _disp_dir != _direction(
                        structure.follow_through_direction):
                return False
            if state == "held" and _retr is not None \
                    and _retr > 0.501:
                return False
            if state == "failed" and _retr is not None \
                    and (_retr < 0.499 or _retr == 1.0):
                # Failed retraces beyond half (past the
                # entry, >1.0, is still failed); exactly
                # 1.0 is "returned", which casts no vote.
                return False
        elif name == "htf_bias":
            biases = [b for b in (_bias(structure.bias_d1),
                                  _bias(structure.bias_h4))
                      if b is not None]
            if biases and any(b != d for b in biases):
                return False
        elif name == "tf_agreement":
            agg = _dict(structure.tf_agreement)
            if agg:
                majority = _direction(agg.get("majority"))
                if majority != d or not _tf_agreement_votes(
                        agg, majority, direction or d):
                    return False
                _mc = _dict(structure.market_context)
                if _mc.get("tf_agreement_source") \
                        != "snapshot" and not \
                        _tf_chart_consistent(
                            agg, direction,
                            structure.chart_reads,
                            _chart_oversized):
                    return False
        elif name == "confluence":
            conf = _dict(structure.confluence)
            if conf and _confluence_votes(
                    conf, direction or d) != d:
                return False
        return True

    counted_reads = [r for r in _clean_reads(structure.reads)
                     if _consistent(r)]
    structure.reads = counted_reads

    market_state = {
        "structure": _enum(structure.phase, _PHASES, "unknown"),
        "bias_d1": _bias(structure.bias_d1),
        "bias_h4": _bias(structure.bias_h4),
        "displacement": _enum(structure.displacement, _DISP,
                              "absent"),
        "displacement_direction": (
            _direction(structure.displacement_direction)
            if _enum(structure.displacement, _DISP, "absent")
            != "absent" else 0),
        "displacement_atr": (
            _bounded_f(structure.displacement_atr, 0.0, 1e4)
            if _enum(structure.displacement, _DISP, "absent")
            != "absent" else None),
        "acceptance": _enum(structure.acceptance, _ACC,
                            "absent"),
        "follow_through": _enum(structure.follow_through, _FT,
                                "absent"),
        "retracement_frac": (
            _bounded_f(structure.retracement_frac, 0.0, 100.0)
            if _enum(structure.follow_through, _FT, "absent")
            != "absent" else None),
        "session": _word_or_none(structure.session),
        "adr_pct": _bounded_f(structure.adr_pct, 0.0, 10000.0),
        "asymmetry_total": _bounded_f(structure.asymmetry_total, -1e6, 1e6),
        "asymmetry_floor": _bounded_f(structure.asymmetry_floor, -1e6, 1e6),
        "asymmetry_flipped": structure.asymmetry_flipped is True,
        "room_r": _bounded_f(structure.room_r, -1000.0, 1000.0),
    }
    if isinstance(structure.situation, dict) \
            and structure.situation:
        market_state["situation"] = _deep(structure.situation)
    if isinstance(structure.market_context, dict) \
            and structure.market_context:
        # The market-context summary (audit P1): the compact
        # top-level read of the context the judgment used — the
        # full block (per-TF states, relationships, usage
        # reasons) rides the structure.  A reader of the
        # verdict's top level sees which relationships were
        # used / ignored / irrelevant without digging.
        mc = _dict(structure.market_context)
        # Sanitised like every other journaled block: raw
        # copies aliased the caller's dict (mutation rewrote
        # a verdict already made), carried NaN/huge ints into
        # the journal, and str() of a forged htf crashed the
        # verdict (judge5a).
        def _pair(u):
            u = _dict(u)
            htf = _exact_str(u.get("htf"))
            ltf = _exact_str(u.get("ltf"))
            if htf is not None and ltf is not None:
                return f"{htf[:16]}->{ltf[:16]}"
            return None

        market_state["market_context"] = {
            "version": _deep(mc.get("version")),
            "situation_id": _deep(mc.get("situation_id")),
            "as_of": _deep(mc.get("as_of")),
            "tf_agreement_source": _word_or_none(
                mc.get("tf_agreement_source")),
            "confluence_source": _word_or_none(
                mc.get("confluence_source")),
            "bias_d1_source": _word_or_none(
                mc.get("bias_d1_source")),
            "bias_h4_source": _word_or_none(
                mc.get("bias_h4_source")),
            **{status: [p for p in (
                    _pair(u) for u in (
                        _seq_items(mc.get("use"), 256) or [])
                    if isinstance(u, dict)
                    and _exact_str(_dict(u).get("status"))
                    == status)
                if p is not None]
               for status in ("used", "ignored", "irrelevant")},
        }
    # The D1+H4 anchor (gs-core v0.3 port): always on the
    # market-state picture.  A hand-built structure (tests) carries
    # no anchor — derive it here from the structure's own biases +
    # the snapshot it carries, so the block is always present and
    # always the same reading the structure records.
    # The anchor is DERIVED from the structure's own biases
    # (judge6a): a stated anchor contradicting them (side /
    # strength / action forged) is not believed over the
    # measurement it claims to summarise.
    anchor = None
    if anchor is None:
        from .market_context import compute_anchor as _compute_anchor
        mc = _dict(structure.market_context)
        per_tf = _dict(mc.get("per_tf"))

        def _conf(tf: str):
            return _f(_dict(per_tf.get(tf)).get(
                "regime_confidence"))

        anchor = _compute_anchor(
            bias_d1=structure.bias_d1, bias_h4=structure.bias_h4,
            regime_conf_d1=_conf("D1"), regime_conf_h4=_conf("H4"),
            direction=direction,
            anchor_independent=mc.get(
                "anchor_independent") is True)
    structure.anchor = _deep(anchor)
    market_state["anchor"] = _deep(anchor)

    # 1. Trade-existence: no direction, no entry, no stop,
    # or degenerate stop geometry — there is no trade to
    # judge (geo4b envelope/epsilon/magnitude; expected_r
    # still caps for a merely wide payoff).
    entry, stop = _price_f(entry), _price_f(stop)
    if not _geometry_ok(entry, stop, direction):
        return {
            "mode": "live", "rung": "code",
            "decision": "abstain", "direction": 0,
            "expected_r": None, "confidence": 0.0,
            "confidence_basis": "invalid geometry — no trade to "
                                "judge (confidence 0.0, not a "
                                "calibrated probability)",
            "expected_r_basis": "absent — no target or room "
                                "measured; not a calibrated "
                                "expectation",
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": "invalid geometry: direction/entry/stop "
                      "missing or stop distance is zero — there "
                      "is no trade to judge",
            "reason_category": CATEGORY_INVALID_GEOMETRY,
        }

    # 2. The scenarios compete on the evidence: each
    # scenario's support is the reads favouring it.  For a
    # reversal candidate the voting reads exclude context
    # reads against the candidate (tf_agreement / htf_bias):
    # they stay on the record as evidence — the reason still
    # shows them — but they do not decide the verdict, because
    # the reversal's premise IS disagreement with recent
    # structure.  Context reads FOR the candidate still count.
    # `present` stays the count of ALL measured reads (the
    # count floor and the confidence share read the whole
    # evidence base, not just the voting reads).
    def _voting(read):
        name, d, _note = read
        return not (reversal and name in _CONTEXT_READ_NAMES
                    and d == -direction)

    # Correlated evidence counts once: a duplicated read name
    # is one vote, and a zero-direction read is no evidence —
    # neither inflates support nor the count floor.
    # (counted_reads was consistency-filtered above.)
    voting_reads = [r for r in counted_reads if _voting(r)]
    long_support = len([r for r in voting_reads if r[1] == 1])
    short_support = len([r for r in voting_reads if r[1] == -1])
    present = len(counted_reads)
    if long_support > short_support:
        supported = 1
    elif short_support > long_support:
        supported = -1
    else:
        supported = 0
    # Whether the TF agreement had a majority that did NOT
    # vote because the HTFs are all absent (see
    # _tf_agreement_votes): the verdict names the missing
    # structure read instead of claiming a direction from it.
    _tf_ag = _dict(structure.tf_agreement)
    _tf_majority = _direction(_tf_ag.get("majority"))
    _tf_no_vote_htf = (
        bool(_tf_majority)
        and not _tf_agreement_votes(
            _tf_ag, _tf_majority, direction))
    _tf_htf_note = (
        " — TF agreement did not vote: D1/H4/H1 all absent "
        "(no measured bias), so there is no structure read"
        if _tf_no_vote_htf else "")
    # Tie-break (lane 28): the reads split evenly, but the split
    # is reaction-for vs context-against — the candle sequence
    # answered for the candidate and only the HTF bias dissents.
    # A context read is evidence, never a hard block (owner
    # ruling 2026-10-23: counter-bias is penalty/evidence,
    # never a hard block), so the reaction breaks the tie and
    # the verdict follows it.  A tie between reaction reads, or
    # a tie where the reaction answers against the candidate,
    # stays a conflict — the tie rule itself is untouched.
    # Journal footprint (30d replay, governing): 38 ties are
    # exactly this shape, all (follow_through, htf_bias) 1-1.
    tie_broken_by_reaction = False
    if supported == 0 and present > 0:
        for_reads = [r for r in voting_reads
                     if r[1] == direction]
        against_reads = [r for r in voting_reads
                         if r[1] == -direction]
        reaction_for = [r for r in for_reads if r[0] in (
            "displacement", "acceptance", "follow_through")]
        if (reaction_for and against_reads and all(
                r[0] == "htf_bias" for r in against_reads)):
            supported = direction
            tie_broken_by_reaction = True
    # The report, never an input: the share of measured
    # reads behind the supported scenario — CAPPED at the
    # uncalibrated cap (audit P1: a full-agreement share is not
    # certainty).  The basis names the share, the cap, and the
    # missing calibration.  The cap cannot flip a verdict.
    agreeing = long_support if supported == 1 \
        else short_support if supported == -1 else 0
    if present:
        confidence = round(
            min(agreeing / present, CONFIDENCE_UNCALIBRATED_CAP), 4)
        confidence_basis = (
            f"read-share {agreeing}/{present}, capped at "
            f"{CONFIDENCE_UNCALIBRATED_CAP} — uncalibrated: no "
            "out-of-sample calibration of the read-share against "
            "realized outcomes exists yet")
    else:
        confidence = 0.0
        confidence_basis = "no measured reads — confidence 0.0"

    # The payoff is the structure's own geometry: first
    # target over the structural stop.  No target -> the
    # journey room; neither -> absent, never invented.
    # Recorded as evidence only — it never gates the verdict.
    # Its basis names it geometric, not a calibrated
    # expectation of realized R (audit P1).
    expected_r = None
    expected_r_basis = ("absent — no target or room measured; "
                        "not a calibrated expectation")
    _target = _price_f(structure.target_level)
    # Room feeds expected_r through the 20R cap (judgment4
    # pin); only its recorded form is bounded (judge5a).
    _room = _exact_f(structure.room_r)
    # Stated structure levels price THIS candidate or they
    # price nothing (judge8a): entry/stop levels from a
    # different candidate journaled its target/room as this
    # trade's payoff.
    _lvl_entry = _price_f(structure.entry_level)
    _lvl_stop = _price_f(structure.stop_level)
    if (_lvl_entry is not None and _lvl_entry != entry) \
            or (_lvl_stop is not None and _lvl_stop != stop):
        _target = None
        _room = None
    _raw_r = None
    if _target is not None and _target > 0 and stop_dist \
            and (_target - entry) * direction > 0:
        _raw_r = abs(_target - entry) / stop_dist
        expected_r_basis = ("geometric — first structural target "
                            "over stop; not a calibrated "
                            "expectation of realized R (no "
                            "out-of-sample realized-R calibration "
                            "exists yet)")
    elif _room is not None and _room > 0:
        _raw_r = _room
        expected_r_basis = ("geometric — journey room; not a "
                            "calibrated expectation of realized R "
                            "(no out-of-sample realized-R "
                            "calibration exists yet)")
    if _raw_r is not None:
        # Finite and capped: an overflowing or degenerate
        # geometry records the cap, named — never inf/NaN
        # into the journal's R statistics.
        if not math.isfinite(_raw_r) \
                or _raw_r > EXPECTED_R_CAP:
            expected_r = EXPECTED_R_CAP
            expected_r_basis += (
                f"; capped at {EXPECTED_R_CAP:.0f}R")
        else:
            # Truncate toward zero (judge10a): rounding
            # dressed 19.99996R as the 20R cap and
            # 1.99996R as 2R in the journal.
            expected_r = math.floor(
                _raw_r * 10000 + 1e-9) / 10000

    reaction_for = [r for r in counted_reads
                    if r[0] in ("displacement", "acceptance",
                                "follow_through")
                    and r[1] == direction]
    side = "LONG" if direction == 1 else "SHORT"
    supported_side = ("LONG" if supported == 1 else
                      "SHORT" if supported == -1 else "none")
    reads_text = "; ".join(
        f"{name} {('LONG' if d == 1 else 'SHORT' if d == -1 else '—')} "
        f"({note})" for name, d, note in counted_reads) \
        or "no reads measured"

    def _block(decision, category, reason):
        # An abstain against the anchor names it — the same
        # shape as the P1 conflict clause: the anchor is
        # evidence, and the reason says which evidence
        # the abstain stands on.
        if (decision == "abstain" and anchor
                and anchor.get("action") == "against"):
            reason += (f" — D1+H4 anchor {anchor['side']:+d} "
                       f"against the candidate")
        return {
            "mode": "live", "rung": "code",
            "decision": decision, "direction": supported,
            "expected_r": expected_r,
            "confidence": confidence,
            "confidence_basis": confidence_basis,
            "expected_r_basis": expected_r_basis,
            "market_state": market_state,
            "structure": structure.to_dict(),
            "reason": reason,
            "reason_category": category,
        }

    # The evidence supports neither side — there is no
    # scenario to follow.  When the TF agreement had a
    # majority that did not vote (HTFs all absent), the reason
    # names the missing structure read instead of claiming a
    # direction from it.
    if supported == 0 and present == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — no reads "
            f"measured; the evidence supports neither side and "
            f"there is no trade to take{_tf_htf_note}")
    # A reversal with no voting evidence: the only measured
    # reads are context disagreement, and the reaction at the
    # level has not answered.  The reversal's confirmation is
    # its rejection at the zone — without it there is nothing
    # to take on, and the context disagreement alone never
    # vetoes a reversal.
    if reversal and supported == 0 and not voting_reads:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"no voting evidence for a reversal ({reads_text}) "
            f"— the only measured reads are context "
            f"disagreement and the reaction at the level has "
            f"not answered; a reversal needs its rejection at "
            f"the zone to confirm it{_tf_htf_note}")
    # The evidence supports both sides equally — the
    # scenarios conflict, and a conflict is a wait.
    if supported == 0:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"no measured direction ({reads_text}) — the reads "
            f"split evenly; the evidence conflicts and supports "
            f"both scenarios")
    # The supported scenario is the other side — the
    # candidate fights the market.
    if supported != direction:
        return _block(
            "abstain", CATEGORY_DIRECTION,
            f"structure reads {supported_side} "
            f"({reads_text}) — the candidate is {side} "
            f"and fights the measured direction")
    # The reaction has not answered at the level — the
    # candle sequence has not shown the move.  Context
    # alone (bias, score) never takes a trade.
    if not reaction_for:
        return _block(
            "abstain", CATEGORY_QUALITY,
            f"structure reads {side} but no reaction "
            f"read confirms it ({reads_text}) — "
            f"displacement / acceptance / follow-"
            f"through have not shown the move")
    # Minimum evidence: a take needs at least 2 measured
    # reads.  A single read — however strong — is too thin
    # to take a trade on.  This sits after the
    # fights-direction and no-reaction abstains, so those
    # keep their own reasons.
    if present < 2:
        return _block(
            "abstain", CATEGORY_REGIME,
            f"too little evidence: {present} read measured "
            f"({reads_text}) — a take needs at least 2 "
            f"measured reads")
    # The supported scenario is the candidate's and the
    # reaction has answered: take.
    payoff_text = (f"payoff {expected_r}R to the first "
                   f"structural target") if expected_r is not None \
        else ("no first target measured — the trade rides "
              "its stop and the room")
    tie_note = (" — tie broken by the reaction read "
                "(HTF bias dissents as evidence, never a block)") \
        if tie_broken_by_reaction else ""
    return _block(
        "take", CATEGORY_QUALITY,
        f"structure reads {side}: {reads_text} — the "
        f"candidate agrees with the supported scenario on "
        f"{len(reaction_for)} reaction read(s); "
        f"{payoff_text}{tie_note}")


def evaluate_judgment(*, candidate: dict, decision: dict | None,
                      evidence: dict | None, context: dict | None,
                      frames: dict | None = None,
                      entry_tf: str | None = None,
                      reader: dict | None = None) -> dict:
    """One judgment for one evaluated candidate — the code
    verdict, the judgment, always.  Pure: same measured
    structure in, same verdict out.  The returned block is
    journaled on the ``judgment`` record, with the runner
    overstamping ``mode`` with the effective authority mode
    (see the module docstring).  ``decision`` (the gate
    stack's floor result) rides the record as evidence; it
    does not weigh the verdict — the verdict is the
    scenarios competing on the structure's reads.  ``frames``
    is the live path's bars; without them the reaction reads
    are absent and the verdict reads the funnel's measured
    structure only.  ``reader`` is the Paul reader's
    measurement for this candidate — it rides the
    measurement, exactly as the strict-mode reference
    builds it; dropping it would silently read the
    snapshot's aggregates instead.  None means the reader
    did not run: the measurement then reads the snapshot's
    aggregates when one exists, else absent — the designed
    degradation (native routes never get a reader; the
    reader can be off), and the verdict records which source
    fed each aggregate (``tf_agreement_source`` /
    ``confluence_source`` on the market-context block), so
    a reader-less verdict never claims a reader read it."""
    # Snapshot the decision BEFORE any foreign callback
    # (chart-read to_dict, frame iterrows) runs: a callback
    # mutating the caller's decision dict rewrote the
    # journaled floor after measurement (judge9a TOCTOU).
    decision = _snapshot_plain(decision)
    # Candidate snapshot before any foreign callback
    # (judge10a): a chart/frame callback flipping the
    # caller's candidate direction/geometry mid-measure
    # had the verdict judge a trade never presented.
    candidate = _snapshot_plain(candidate)
    structure = measure_decision_structure(
        candidate=candidate, evidence=evidence,
        context=context, frames=frames, entry_tf=entry_tf,
        decision=decision, reader=reader)
    verdict = verdict_from_structure(structure, candidate)
    # The gate stack's floor result rides the record as
    # evidence (the Asymmetry score it measured, the floor
    # it set) — never a verdict input.
    floor_result = _dict(_dict(decision).get("floor_result"))
    if floor_result:
        verdict["floor_result"] = {
            "floor": _bounded_f(floor_result.get("floor"),
                                -1e6, 1e6),
            "total": _bounded_f(floor_result.get("total"),
                                -1e6, 1e6)}
    return verdict
