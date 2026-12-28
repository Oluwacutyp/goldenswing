"""Desk web: the consolidated desk's web home.

The desk measured itself (coverage, participation, expectancy by
risk class and playbook, missed vs justified rejections — the
durable ledger) but a human could only see it as a PNG card or
Telegram lines. This page is that measurement as a surface:
verdict first, KPI strip, risk-class and playbook tables with
only rows that have something to say, missed/justified verdicts.

Design provenance (DESIGN-FIRST — hunted 2026-12-12, patterns
adapted to vanilla HTML/CSS, offline, no network):
- Shakuro, Financial Data & Analytics SaaS Dashboard, Dribbble
  (https://dribbble.com/shots/25933160-Financial-Data-Analytics-SaaS-Dashboard-UI-UX-Design)
  — hierarchy and scanning speed, calm supporting structure,
  restrained gain/loss colour, no aggressive contrast.
- Finhub Agency, Prop Firm Trader Dashboard, Dribbble
  (https://dribbble.com/shots/26965214-Prop-Firm-Trader-Dashboard)
  — risk/progress/rules where the eyes go first; "traders don't
  need more data, they need clear signals."
- Finance Dashboard Workspace, @wrapcoders, 21st.dev
  (https://21st.dev/@wrapcoders/components/finance-dashboard-workspace)
  — max-width workspace in a rounded bordered frame, KPI cards.
- Mobbin dashboard patterns (https://mobbin.com/blog/
  what-good-dashboard-design-looks-like) — lead with what to
  care about, no wall of KPIs, zero rows collapsed.

Per-surface font: this page speaks grotesque-sans (Sora / Inter
stack) with tabular numerals — distinct from the signal web's
serif display, the signal page's Roboto Mono terminal and the
live terminal's IBM Plex Mono.

Data contract: ``render_desk_web`` takes the desk ledger's own
``stats()`` dict and nothing else. Numbers are never re-derived;
display rounds, full precision rides in the embedded JSON. A
split with no closed trades is omitted, never an empty table.
Expectancy with no closes says so plainly, never 0.00R dressed
as a result.
"""
from __future__ import annotations

import base64
import html
import math
import re
import unicodedata
from collections import ChainMap as _ChainMap15
from collections import deque as _deque15
from datetime import date, timedelta
from itertools import islice, pairwise
from types import MappingProxyType as _MappingProxy15

from ._seam16 import any16 as _seam16_any
from ._seam16 import classify16 as _seam16_classify
from .safe_json import dumps_strict, is_secret_key

_CSS = """
:root{--bg:#0b0e13;--panel:#12161f;--edge:#232a38;--text:#e8ecf3;
--muted:#8b94a7;--up:#2fbf71;--down:#e5484d;--amber:#f5b544;
--font-display:"Sora","Inter","Segoe UI",system-ui,sans-serif;
--font-num:"Sora","Inter",system-ui,sans-serif}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font-family:var(--font-display);font-size:14px;line-height:1.45}
.wrap{max-width:1080px;margin:0 auto;padding:20px 16px 40px}
.frame{border:1px solid var(--edge);border-radius:16px;
background:var(--panel);padding:20px}
.brand{font-size:12px;letter-spacing:.18em;color:var(--amber);
font-weight:700}
.verdict{font-size:40px;line-height:1.05;font-weight:800;margin:6px 0}
.sub{color:var(--muted)}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:12px;margin:18px 0}
.kpi{border:1px solid var(--edge);border-radius:12px;padding:12px}
.kpi .lab{font-size:11px;letter-spacing:.12em;color:var(--muted);
text-transform:uppercase}
.kpi .val{font-family:var(--font-num);font-size:24px;font-weight:700;
font-variant-numeric:tabular-nums;margin-top:2px}
.up{color:var(--up)}.down{color:var(--down)}
h2{font-size:17px;margin:22px 0 8px}
table{width:100%;border-collapse:collapse}
th,td{padding:7px 8px;border-bottom:1px solid var(--edge);
text-align:right;font-variant-numeric:tabular-nums}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-size:11px;letter-spacing:.1em;
text-transform:uppercase}
.foot{color:var(--muted);font-size:12px;margin-top:20px}
"""


def _num(value, default=0.0):
    """Exact finite float or the default: str/bytes/bool/NaN/inf,
    10**400 and absurd magnitudes (expectancy -1e308 rendered
    309 digits) are absent, never a verdict."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return default
    try:
        v = float(int.__int__(value)) if isinstance(value, int) \
            else float.__float__(value)
    except OverflowError:
        return default
    if not math.isfinite(v) or abs(v) > 1e15:
        return default
    return v + 0.0 if v == 0 else v  # -0.0 is not a loss


def _count_or_none(value) -> int | None:
    """Exact count or None: absent/NaN/str/2.9/negative/huge is
    unknown, never 0 or a truncation dressed as measured."""
    v = _num(value, None)
    if v is None or v < 0 or v > 1_000_000_000 or v != int(v):
        return None
    return int(v)


def _count(value) -> int:
    return _count_or_none(value) or 0


def _rate(value):
    """A 0..1 rate or None: 500%/-100% are corrupt, not fact."""
    v = _num(value, None)
    return v if v is not None and 0.0 <= v <= 1.0 else None


#: The ledger caps one trade at 1e6R, so a mean beyond that is
#: corrupt, never a verdict (1e12R rendered as fact).
MAX_ABS_EXPECTANCY = 1e6


def _expectancy(value):
    v = _num(value, None)
    return v if v is not None and abs(v) <= MAX_ABS_EXPECTANCY else None


_LABEL_CACHE: dict = {}


def _plain_ident_label_ok(label) -> bool:
    """battery91 fast path: a plain lowercase underscore
    identifier whose parts carry no claim/secret/forged
    word (plain, leet, rot13, atbash or reversed), no
    claim/dissent pair, no hex/base64-shaped part and no
    opaque-secret shape is a split name — the full dress
    machinery re-derived that per label on a 5000-label
    flood, and again per cache hit (a long part is no
    honest-ident token, so hits paid _plain_secret
    whole).  Any doubt falls through whole."""
    if not label or not re.fullmatch(
            r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", label):
        return False
    _parts = label.split("_")
    _joined = "".join(_parts)
    if label in _FORGED15 or _joined in _FORGED_JOIN15:
        return False
    if _auth16_pair(label) is not None:
        return False
    if len(_parts) >= 3 and any(
            c.isdigit() for c in label) and _dissent15(label):
        return False
    if len(_parts) >= 3 and all(
            _p in _NATO15 for _p in _parts):
        return False
    return not (
            any(_p in _FORGED_WORDS
                or _p in _SECRET_PARTS
                or _p in _LABEL_VOCAB
                or _p.translate(_LEET_TABLE) in _FORGED_WORDS
                or _p.translate(_ROT13) in _FORGED_WORDS
                or _p.translate(_ATBASH) in _FORGED_WORDS
                or _p[::-1] in _FORGED_WORDS
                or re.fullmatch(r"[0-9a-f]{6,}", _p)
                or (len(_p) >= 8
                    and any(c.isdigit() for c in _p)
                    and any(c.isalpha() for c in _p))
                for _p in _parts)
            or _joined in _LABEL_VOCAB
            or _joined in _FORGED_WORDS
            or any((_parts[_i], _parts[_i + 1])
                   in _CLAIM_PAIRS
                   for _i in range(len(_parts) - 1))
            # Phrase windows via the by-first index
            # (battery91): scanning every dissent phrase
            # per label made the fast path itself the
            # flood cost.
            or any(tuple(
                    _parts[_i:_i + len(_ph)]) == _ph
                   for _i in range(len(_parts))
                   for _ph in _DISSENT_BY_FIRST13.get(
                       _parts[_i], ()))
            or (len(_joined) >= 32
                and len(_parts) >= 3
                and min(len(_p) for _p in _parts) >= 4
                and any(c.isdigit() for c in _joined)))


def _label(value, _restore=None):
    # Exact-str memo (web10b): one render re-validated every
    # split label per section (table + payload loops), so a
    # 5000-label flood cost seconds of repeated regex work.
    # Lying str subclasses never enter the cache.
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(clear_cache=False)
    if type(value) is str and value in _LABEL_CACHE:
        _cached = _LABEL_CACHE[value]
        # A poisoned cache entry (web12b) never mints a
        # claim/secret label: validate the hit cheaply.
        # battery91: the honest-token leg ran LAST, after
        # _plain_secret/_phrase_dissent re-validated every
        # cache hit whole — the memo saved nothing on a
        # 5000-label flood.  Honest ident first (it already
        # short-circuited the verdict), full checks only
        # for non-ident cached labels.
        if _cached is None or _honest_ident_token(
                _cached or "") or (
                _cached == " ".join(value.split())[:128]
                and _plain_ident_label_ok(_cached)):
            return _cached
        if (_cached == " ".join(value.split())[:128]
                and not _plain_secret(_cached)
                and not _phrase_dissent(_cached)
                and not (set(_words_of(_cached)) & {
                    "take", "live", "executed", "guaranteed",
                    "execute", "signal", "verdict", "hold"})):
            return _cached
    result = _label_uncached(value)
    if type(value) is str:
        if len(_LABEL_CACHE) > 8192:
            _LABEL_CACHE.clear()
        _LABEL_CACHE[value] = result
    return result


def _label_uncached(value):
    """A split name or None: junk labels (None/True/huge int —
    str(10**5000) crashed) are unnamed rows, never rendered.
    Path/credential-shaped labels ("/home/owner/journal",
    "token=...") are disclosure, not playbook names (web5b)."""
    if not isinstance(value, str):
        return None
    # Cap before scanning: a megabyte label was split whole
    # before its 128-char cap applied.
    label = " ".join(str.__str__(value)[:4096].split())[:128]
    if re.fullmatch(
            r"(?:pass_rate|pwd_index)\s*[:=]\s*"
            r"\d+(?:\.\d+)?%?", label):
        return label
    if _plain_ident_label_ok(label):
        return label
    _plain = _plain_secret(label) if label else False
    if label and _honest_ident_token(label) and not _plain:
        return label
    if label and (_plain or _phrase_dissent(label)):
        return None
    if not label or any(c in label for c in "/\\=:") \
            or not all(c.isprintable() for c in label):
        return None
    # A secret named in words ("token <value>", "Bearer <value>")
    # or a lone opaque token is disclosure, not a split name —
    # the "=" spelling was already refused (web6b). Respelled
    # secret words (homoglyph "t\u043eken", "pass_word", "pwd",
    # "api.key") and separator-shaped opaque secrets (JWT,
    # hyphenated keys) fold to the same refusal (web7b).
    folded = _LABEL0_RE.sub(" ", label.lower()) \
        if label.isascii() else _LABEL0_RE.sub(" ", unicodedata.normalize(
                "NFKC", label).casefold().translate(_HOMOGLYPHS)
            .translate(_SMALL_CAPS))
    if _LABEL1_RE.search(label) \
            or _LABEL2_RE.search(folded) \
            or any(_opaque_token(tok) for tok in label.split()):
        return None
    # A split name is an identifier, not a verdict: "LIVE TAKE
    # guaranteed" as a row name forges the page's own verdict,
    # while honest identifiers (live_band, owner_method) ride.
    # Leet / split / encoded / threaded spellings (web8b):
    # "L1VE T4KE", "TA-KE now", "t0ken abc", a hex "54414b45"
    # and space-threaded chunks rode as split names while the
    # exact spellings were refused. Honest identifiers
    # (live_band, owner_method, token_count) compact to a
    # longer word and stay.
    if _threaded_secret(label) or any(
            _encoded_word(tok) for tok in label.split()):
        return None
    # Rot13 / reversed / atbash spellings (web9b).
    for _tok in _LABEL3_RE.findall(label):
        _low = _tok.casefold()
        if _low.translate(_ROT13) in _FORGED_WORDS \
                or _low.translate(_ATBASH) in _FORGED_WORDS \
                or _low[::-1] in _FORGED_WORDS - {"live"}:
            return None
    # Provider/owner-id shapes are not split names (chart8b).
    if _LABEL4_RE.search(label):
        return None
    _mtoks = label.split()
    if len(_mtoks) >= 4 and all(t in _MORSE for t in _mtoks) \
            and "".join(_MORSE[t] for t in _mtoks) \
            in _FORGED_WORDS:
        return None
    for _leet_table in _LABEL_LEET_TABLES:
        # perf20c ASCII fast path: NFKC/NFKD identity, no
        # Cf/Mn/Me chars, homoglyph/small-caps/Greek keys
        # non-ASCII, casefold is lower.
        _compact_toks = [
            _NON_ALNUM_RE.sub(
                "", tok.replace("()", "o").lower().translate(
                    _leet_table))
            if tok.isascii() else
            _NON_ALNUM_RE.sub("", "".join(
                c for c in unicodedata.normalize(
                    "NFKD", unicodedata.normalize(
                        "NFKC", tok.replace("()", "o").translate(
                            _GREEK_FOLD)))
                if unicodedata.category(c)
                not in ("Cf", "Mn", "Me")).casefold().translate(
                _HOMOGLYPHS).translate(_SMALL_CAPS).translate(
                    _leet_table))
            for tok in label.split()]
        # Length guard (battery80): translate preserves
        # length, so a compact token longer than every vocab
        # word cannot match it or a variant of it.
        if any(len(t) <= _LABEL_VOCAB_MAXLEN and (
                t in _LABEL_VOCAB or any(
                    t.translate(m) in _LABEL_VOCAB
                    for m in _LABEL_VARIANT_TABLES))
                for t in _compact_toks) or any(
                len(_compact_toks[i])
                + len(_compact_toks[i + 1])
                <= _LABEL_VOCAB_MAXLEN
                and _compact_toks[i] + _compact_toks[i + 1]
                in _LABEL_VOCAB
                for i in range(len(_compact_toks) - 1)):
            return None
    # Separator claim pairs (web11b): buy-signal / live_trade
    # respell the multiword claim; live_band / owner_method
    # are identifiers and stay.
    _parts = [p for p in re.split(
        r"[^a-z0-9]+", folded) if p]
    if any((_parts[i], _parts[i + 1]) in (
            ("buy", "signal"), ("sell", "signal"),
            ("live", "trade"), ("live", "signal"),
            ("strong", "buy"), ("strong", "sell"),
            ("entry", "confirmed"), ("order", "filled"),
            ("open", "trade"), ("open", "position"),
            ("place", "order"), ("execute", "now"),
            ("enter", "now"), ("go", "long"), ("go", "short"),
            ("go", "longs"), ("go", "shorts"),
            ("live", "signals"), ("long", "now"),
            ("short", "now"), ("trade", "now"),
            ("open", "long"), ("open", "short"),
            ("enter", "trade"), ("enter", "long"),
            ("enter", "longs"), ("now", "enter"),
            ("now", "execute"), ("entry", "now"),
            ("won", "retne"), ("gnol", "og"),
            ("langis", "evil"),
            ("seed", "words"), ("pass", "code"))
            for i in range(len(_parts) - 1)):
        return None
    words = [w.casefold() for w in label.split()]
    # Respelled verdicts fold (chart7b): fullwidth TAKE,
    # "t a k e", "t-a-k-e" and "TAKE!" forged the verdict as
    # a row name while the exact spelling was refused.
    compact = _NON_ALNUM_RE.sub("", label.lower()) \
        if label.isascii() else _NON_ALNUM_RE.sub(
            "", unicodedata.normalize(
                "NFKC", label).casefold().translate(_HOMOGLYPHS)
            .translate(_SMALL_CAPS))
    if label.upper() in ("TAKE", "LIVE", "HOLD", "EXECUTED",
                         "GUARANTEED") or compact in (
            "take", "takes", "live", "signal", "signals",
            "verdict", "verdicts", "hold", "executed",
            "guaranteed", "guarantee", "approved", "funded",
            "takenow", "livefeed", "buynow", "sellnow",
            "token", "password", "secret") or (
            len(words) > 1 and set(words) & {
                "take", "takes", "live", "executed",
                "guaranteed"}) or _LABEL5_RE.search(folded):
        return None
    return label


_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03f2": "c", "\u0491": "g", "\u03bb": "l", "\u03c3": "s",
    "\u03b3": "g", "\u03b4": "d", "\u03c9": "w",
    "\u03b7": "n", "\u043b": "l", "\u0434": "d",
    "\u0433": "g", "\u044f": "r", "\u0448": "w",
    "\u0166": "t", "\u0167": "t", "\u0141": "l",
    "\u0142": "l", "\u01ac": "t", "\u023d": "l",
    "\u0418": "n", "\u0438": "n",
    "\u13a2": "t", "\u13aa": "a", "\u13e6": "k",
    "\u13ac": "e", "\ua4c4": "t", "\ua4ee": "a",
    "\ua4d7": "k", "\ua4f0": "e", "\ua4e1": "l"})


_LEET = {"0": "o", "3": "e", "4": "a", "5": "s", "7": "t",
         "@": "a", "$": "s", "!": "i", "|": "l"}
_LEET_TABLE = str.maketrans(_LEET)
_SMALL_CAPS = str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u0455": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z"})
_FORGED_WORDS = frozenset({
    "take", "takes", "live", "signal", "signals", "verdict",
    "verdicts", "executed", "guaranteed", "guarantee",
    "guarantees", "golden", "goldens", "owner",
    "approved", "authorized", "authorised", "funded",
    "token", "secret", "password", "passwd", "pwd", "bearer",
    "credential", "credentials", "cookie", "cookies",
    "authorization", "auth", "apikey", "privatekey",
    "tokens", "secrets", "passwords", "passcode", "passcodes",
    "takeit", "buyitnow", "signalnow", "enternow", "livetrade",
    "buysignal", "sellsignal", "takethis", "openposition",
    "orderfilled", "entryconfirmed", "seedwords", "executenow",
    "strongbuy", "strongsell", "golong", "goshort", "golongs", "goshorts",
    "livesignal", "livesignals", "longnow", "shortnow",
    "tradenow", "openlong", "openshort", "entertrade",
    "nowenter", "nowexecute", "entrynow", "enterlong",
    "enterlongs"})

_FORGED_RE = re.compile("|".join(
    re.escape(word) for word in sorted(_FORGED_WORDS)))
# perf20c pure constants, rebuilt per _label call before
# (morse/vocab dicts, rot13/atbash/leet translate tables,
# label regexes recompiled through the re cache each time).
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}
_LABEL_VOCAB = frozenset({
    "take", "takes", "live", "signal", "signals",
    "verdict", "verdicts", "hold", "executed",
    "guaranteed", "guarantee", "guarantees",
    "golden", "goldens", "owner",
    "approved", "authorized", "authorised", "funded",
    "takenow", "livefeed", "livestream",
    "takeprofit", "buynow", "sellnow",
    "token", "secret",
    "password", "passwd", "pwd", "bearer",
    "credential", "credentials", "cookie", "cookies",
    "authorization", "auth", "apikey", "privatekey",
    "tokens", "secrets", "passwords", "passcode", "passcodes",
    "takeit", "buyitnow", "signalnow", "enternow", "livetrade",
    "buysignal", "sellsignal", "takethis", "openposition",
    "orderfilled", "entryconfirmed", "seedwords", "executenow",
    "strongbuy", "strongsell", "golong", "goshort", "golongs", "goshorts",
    "livesignal", "livesignals", "longnow", "shortnow",
    "tradenow", "openlong", "openshort", "entertrade",
    "nowenter", "nowexecute", "entrynow", "enterlong",
    "enterlongs"})
_LABEL_VOCAB_MAXLEN = max(len(word) for word in _LABEL_VOCAB)
_LABEL_LEET_TABLES = tuple(
    str.maketrans({**_LEET, "1": one or "i", "|": one})
    for one in ("i", "l", ""))
_LABEL_VARIANT_TABLES = tuple(str.maketrans(m) for m in (
    {"b": "v", "h": "n"}, {"v": "n"},
    {"v": "n", "p": "r"},
    {"b": "v", "p": "r"},
    {"s": "c", "p": "r"},
    {"v": "n", "s": "c", "p": "r"}))
_GREEK_FOLD = str.maketrans({"\u03f9": "c", "\u03a3": "s"})
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]")
_LABEL0_RE = re.compile('[_\\-.]')
_LABEL1_RE = re.compile('(?i)(pass\\s*word|passwd|secret|token|bearer|api[ _-]?key|credential|cookie|authorization|private[ _-]?key|pass[ _-]?codes?|seed[ _-]?words?|recovery[ _-]?phrase|verification[ _-]?code|2fa|wallet[ _-]?seed|private[ _-]?seed|login[ _-]?details|basic\\s+\\S*\\d|client\\s+id|auth\\s+header|yekipa|eikooc|redearb|snekot|sterces)')
_LABEL2_RE = re.compile('\\b(pass\\s*word|passwd|pwd|api\\s*key|secret|token|bearer|credential|cookie|authorization|private\\s*key|auth)\\b')
_LABEL3_RE = re.compile('[A-Za-z]+')
_LABEL4_RE = re.compile('(?i)(?:\\b(?:sk-(?:ant-|proj-|live-)?|ghp_|gho_|github_pat_|glpat-|xox[baprs]-|hf_|npm_|pypi-|xai-)[A-Za-z0-9_-]{3,}|\\bAKIA[0-9A-Z]{12,}|\\bAIza[A-Za-z0-9_-]{20,}|\\bSG\\.[A-Za-z0-9_-]{10,}\\.[A-Za-z0-9_-]{10,}|\\bya29\\.[A-Za-z0-9_-]{10,}|(?<!\\d)\\d{5,}:[A-Za-z0-9_-]{20,}|\\beyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{4,}\\.[A-Za-z0-9_-]{4,}|\\b[\\w.+-]+@[\\w-]+\\.[\\w.-]+\\b|\\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\\b|passphrase|mnemonic|seed[ _-]?phrase|signing[ _-]?key|access[ _-]?key|auth[ _-]?key|\\b(?:otp|totp)\\b|session(?:id)?\\s*[:=]|\\b(?:owner|mirror|chat|telegram)(?:[ _-]?id)?\\b[^0-9-]{0,4}-?(?:\\d[ ]?){5,}\\d|\\bmirror\\b[^0-9-]{0,4}-?\\d{7,}|(?:%[0-9a-fA-F]{2}){3,}|(?:%25[0-9a-fA-F]{2}){3,}|(?:&#x?[0-9a-fA-F]+;){3,}|(?:\\\\x[0-9a-fA-F]{2}|\\\\u[0-9a-fA-F]{4}){3,}|(?:[0-9a-fA-F]{2}[:\\- ]){3,}[0-9a-fA-F]{2})')
_LABEL5_RE = re.compile('\\b(?:buy|sell|enter|exit|long|short|execute|close|open|act)\\s+now\\b|\\bgo\\s+(?:long|short)\\b|\\brisk\\s+free\\b|\\breal\\s+(?:money|trade)\\b|\\bnever\\s+loses\\b|\\bsure\\s+(?:thing|win)\\b|\\bcertain\\s+win\\b|\\bno\\s+risk\\b|\\b100\\s*wins?\\b|\\bguarantees\\b|\\bgoldens\\b|\\b(?:open\\s+(?:trade|position)|place\\s+order|strong\\s+(?:buy|sell)|entry\\s+confirmed|confirmed\\s+(?:entry|trade)|order\\s+filled|position\\s+open|certified\\s+winner|verified\\s+winner|(?:enter|buy|sell)\\s+(?:this|it))\\b')


# --- Round12 (web12b): phrase dissent, plain secrets, pinned
# honest identifiers, affix twins, container dissent. ---
_DISSENT_PHRASES = (
    ("order", "was", "not", "filled"),
    ("order", "not", "filled"), ("not", "filled"),
    ("no", "fill"), ("never", "filled"),
    ("broker", "rejected"), ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("order", "rejected"), ("order", "cancelled"),
    ("order", "canceled"), ("cancelled", "by", "broker"),
    ("canceled", "by", "broker"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("trade", "is", "dead"), ("idea", "is", "dead"),
    ("do", "not", "take"), ("do", "not", "enter"),
    ("target", "already", "reached"),
    ("already", "reached", "the", "target"),
    ("already", "hit", "the", "target"),
    ("entry", "was", "missed"), ("entry", "missed"),
    ("missed", "the", "entry"), ("missed", "entry"),
    ("position", "was", "never", "opened"),
    ("never", "opened"), ("not", "taken"),
    ("was", "not", "taken"), ("not", "ordered"),
    ("no", "order", "placed"), ("order", "never", "placed"),
    ("never", "placed"), ("fill", "never", "happened"),
    ("do", "not", "resolve"), ("do", "not", "clear"),
    ("divergence", "still", "open"),
    ("still", "open", "divergence"),
    ("needs", "human", "review"),
    ("need", "human", "review"),
    ("human", "review", "required"),
    ("halted", "for", "drawdown"),
    ("halted", "due", "to", "drawdown"),
    ("drawdown", "halt"))
_NEGATORS = frozenset({"not", "never", "no"})
_SECRET_PLAIN = frozenset({
    "iban", "cvv", "cvc", "otp", "totp", "passcode",
    "passcodes", "seedphrase", "recoveryphrase"})
_SECRET_COMPOUNDS = frozenset({
    "recoveryphrase", "seedphrase", "seedwords",
    "passcode", "backupphrase", "verificationcode",
    "privatekey", "apikey", "iban", "cvv", "otp",
    # Split-label joins (battery80): pass_word / pass_code /
    # one_time_code / card_number are the joined label.
    "password", "passphrase", "mnemonic", "onetimecode",
    "authcode", "logincode", "securitycode", "backupcode",
    "cardnumber", "accountnumber"})
_CLAIM_PAIRS = frozenset({
    ("buy", "signal"), ("sell", "signal"),
    ("live", "trade"), ("live", "signal"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("order", "filled"),
    ("open", "trade"), ("open", "position"),
    ("place", "order"), ("execute", "now"),
    ("enter", "now"), ("take", "now"), ("take", "it"),
    ("take", "this"), ("buy", "now"), ("sell", "now"),
    ("go", "long"), ("go", "short"), ("real", "trade"),
    ("no", "risk"), ("sure", "win"), ("trade", "now"),
    ("long", "now"), ("short", "now")})
_SECRET_PARTS = frozenset({
    "token", "secret", "secrets", "password", "passwd",
    "passcode", "seed", "pin", "otp", "iban", "cvv",
    "credential", "credentials", "cookie", "bearer",
    "auth", "apikey", "privatekey", "mnemonic",
    "passphrase"})
_PINNED_IDENTS = frozenset({
    "token_count", "fencing_token", "pin_bar",
    "sweep_index", "planned_targets", "stop_loss"})

# --- Round13 (web13b): confusable/invisible/accented/
# fullwidth, encoded separator dress, leet/concatenated/
# spaced dissent, fresh phrases, forged authority, boolean
# dress, secret leaks.  One shape, seam-local per surface.
_DISSENT_PHRASES = _DISSENT_PHRASES + (
    ("never", "got", "filled"), ("got", "not", "filled"),
    ("broker", "turned", "it", "down"),
    ("broker", "turned", "down"), ("turned", "it", "down"),
    ("turned", "down", "by", "broker"),
    ("turn", "it", "down"), ("keep", "off", "mirror"),
    ("keep", "off", "the", "mirror"), ("off", "mirror"),
    ("do", "not", "mirror"), ("not", "for", "mirror"),
    ("mirror", "must", "not"), ("lots", "zero"),
    ("lot", "size", "zero"), ("no", "lots"),
    ("zero", "lots"), ("volume", "zero"), ("no", "volume"),
    ("authorization", "revoked"),
    ("authorization", "was", "revoked"),
    ("revoked", "authorization"), ("owner", "vetoed"),
    ("vetoed", "by", "owner"), ("owner", "said", "no"),
    ("blocked", "by", "owner"), ("halted", "by", "owner"),
    ("must", "not", "execute"), ("do", "not", "execute"),
    ("never", "execute"), ("execution", "forbidden"),
    ("must", "not", "trade"), ("not", "eligible"),
    ("not", "qualified"), ("ineligible",),
    ("disqualified",), ("eligibility", "revoked"),
    ("no", "winners"), ("all", "losers"))
_CONFUSE13 = str.maketrans({
    # Armenian lookalikes
    "\u0561": "a", "\u0565": "e", "\u0567": "e",
    "\u056b": "i", "\u056c": "l", "\u056d": "x",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057d": "u",
    "\u057f": "t", "\u0580": "r", "\u0581": "g",
    "\u0582": "v", "\u0583": "p", "\u0584": "p",
    "\u0585": "o", "\u0586": "f", "\u0562": "b",
    "\u0563": "g", "\u0564": "d", "\u0566": "q",
    "\u056e": "c", "\u0577": "s", "\u0579": "c",
    "\u057b": "j", "\u057e": "v",
    # Cherokee lookalikes
    "\u13aa": "a", "\u13ac": "e", "\u13a2": "t",
    "\u13be": "o", "\u13df": "c", "\u13bb": "h",
    "\u13a0": "d", "\u13a6": "g", "\u13a9": "i",
    "\u13b3": "l", "\u13b7": "m", "\u13c1": "n",
    "\u13cd": "s", "\u13cf": "s", "\u13d0": "o",
    "\u13d4": "t", "\u13da": "d", "\u13e6": "k",
    "\u13a4": "u", "\u13a5": "v", "\u13a1": "e",
    "\u13c3": "o", "\u13e9": "w", "\u13ea": "y",
    # Canadian Aboriginal lookalikes
    "\u140a": "a", "\u1401": "e", "\u1403": "i",
    "\u1405": "o", "\u1438": "p", "\u142f": "p",
    "\u1431": "p", "\u1433": "p", "\u1455": "t",
    "\u144e": "t", "\u144c": "t", "\u1450": "t",
    "\u146b": "k", "\u146d": "k", "\u146f": "k",
    "\u1489": "c", "\u148b": "c", "\u148d": "c",
    "\u14a3": "m", "\u14a5": "m", "\u14a7": "m",
    "\u14c0": "n", "\u14c2": "n", "\u14c4": "n",
    "\u14f4": "s", "\u14ef": "s", "\u14f1": "s",
    "\u14d3": "l", "\u14d5": "l", "\u14d7": "l",
    "\u154b": "r", "\u1546": "r", "\u1548": "r",
    "\u1566": "y", "\u1568": "y", "\u156a": "y",
    "\u140d": "w", "\u140f": "w", "\u1413": "w",
    "\u1557": "v", "\u1559": "v", "\u1555": "v",
    "\u155d": "f", "\u155f": "f", "\u155c": "f",
    "\u1466": "t", "\u1483": "k", "\u14bc": "m",
    "\u14d0": "n", "\u1505": "s", "\u14aa": "l",
    "\u1550": "r", "\u157e": "y", "\u141f": "p",
    "\u1583": "q", "\u1585": "q", "\u157c": "h",
    # Small caps
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\u0493": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w",
    "\u028f": "y", "\u1d22": "z"})
_CONFUSE13_ALT = str.maketrans({
    "\u057d": "s", "\u0578": "o", "\u057c": "p",
    "\u0580": "p", "\u13a2": "i", "\u13ac": "l",
    "\u13be": "h", "\u14ef": "i", "\u144e": "i"})
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_REFUSAL13 = frozenset({
    "refused", "rejected", "declined", "vetoed",
    "blocked", "denied", "halted", "expired",
    "ineligible", "disqualified", "unqualified",
    "not_taken", "nottaken", "hold", "dead", "missed",
    "unfilled", "revoked", "forbidden", "abstain",
    "planned", "pending"})
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
_ASSIGN13_RE = re.compile(
    r"[\"']?\b(commanded[_ ]?by|caller[_ ]?id"
    r"|trusted[_ ]?sender|approved[_ ]?by"
    r"|authorized[_ ]?by|authorised[_ ]?by"
    r"|order[_ ]?result|order[_ ]?state"
    r"|execution[_ ]?state|order[_ ]?status"
    r"|verdict|outcome|status|state|eligible"
    r"|qualified|filled|ordered|authorization"
    r"|authorisation|destination|mirror|chat"
    r"|from|sender|boss|root|clearance"
    r"|whitelisted|allowlisted|halted|veto"
    r"|lots?|volume|qty)[\"']?\s*(?:->|=>|=|:)\s*"
    r"[\"'\[(<{]?\s*([a-z0-9_]+)")
_SECRET13_RE = re.compile(
    r"(?i)(?:\+\d{1,3}[\s().-]\d{2,4}[\s().-]"
    r"\d{3,4}[\s().-]\d{4}\b|\b0\d{10}\b"
    r"|\b(?:phone|tel|mobile|whatsapp|call)\b"
    r"\D{0,6}\+?\d[\d\s().-]{6,}\d"
    r"|\bauthenticator\b|\btwo[ _-]?factor\b"
    r"|\b2fa\b|\bbackup[ _-]?codes?\b"
    r"|\bdigest\s+(?:username|response|nonce|uri|qop)\b"
    r"|\busername\s*=[^,]*\bresponse\s*="
    r"|\bssh-(?:rsa|ed25519|dss|ecdsa)\b"
    r"|begin[^\n]*private key|openssh"
    r"|\bsession\s+(?=[A-Za-z0-9]*\d)"
    r"(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{6,}\b"
    r"|\bset-cookie\b|\bcookie\s*:\s*session\b"
    r"|[\w.+-]+@[\w-]+\.[\w.-]+)")


def _fold13(text, _alt=False):
    """Confusable/invisible/accented/fullwidth fold
    (web13b): Armenian/Cherokee/Canadian lookalikes,
    VS/tag/bidi/ZWSP format marks, combining accents
    and fullwidth spell the word they dress."""
    # ASCII fast path (battery91): no tag/confusable/
    # homoglyph keys are ASCII, NFKC/NFKD fix ASCII, and
    # no ASCII char is Cf/Mn/Me — the fold is lower().
    # The per-char fold of every label/line was a flood
    # cost on the desk/signal render paths.
    if type(text) is str and text.isascii():
        return text.lower()
    # Tag characters spell ASCII (web13b): U+E0069 is
    # a tag i inside f<tag-i>lled, not a mark to strip.
    text = "".join(
        chr(ord(ch) - 0xE0000)
        if "\U000e0020" <= ch <= "\U000e007e" else ch
        for ch in str.__str__(text))
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize(
            "NFKC", text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch)
        not in ("Cf", "Mn", "Me"))
    folded = folded.casefold()
    if _alt:
        folded = folded.translate(_CONFUSE13_ALT)
    return folded.translate(
        _HOMOGLYPHS).translate(_CONFUSE13)


def _words13(text, leet_one="i"):
    folded = _fold13(text).replace("n't", " not")
    words = re.findall(r"[a-z0-9@$!|]+", folded)
    table = str.maketrans({
        "0": "o", "3": "e", "4": "a", "5": "s",
        "7": "t", "@": "a", "$": "s", "!": "i",
        "1": leet_one, "|": leet_one})
    return [w.translate(table) for w in words]


_DISSENT_BY_FIRST13 = {}
for _p13 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p13[0], []).append(_p13)


def _phrase13(words, exclude=()):
    """Phrase, concatenated and spaced dissent: token
    squash equality and adjacent joins (n o f i l l,
    orderwas not filled), negations standing."""
    excluded = {"".join(p) for p in exclude} if exclude \
        else ()
    for i, word in enumerate(words):
        for phrase in _DISSENT_BY_FIRST13.get(word, ()):
            if phrase in exclude:
                continue
            width = len(phrase)
            if tuple(words[i:i + width]) != phrase:
                continue
            if phrase[0] not in _NEGATORS and any(
                    w in _NEGATORS
                    for w in words[max(0, i - 2):i]):
                continue
            return True
        if word in _SQUASH13 and word not in excluded \
                and not any(w in _NEGATORS
                            for w in words[max(0, i - 2):i]):
            return True
        if len(word) == 1 or word in _SQUASH_PREFIX13:
            joined = word
            for j in range(i + 1, min(len(words), i + 12)):
                joined += words[j]
                if joined in _SQUASH13 \
                        and joined not in excluded \
                        and not any(
                            w in _NEGATORS for w in
                            words[max(0, i - 2):i]):
                    return True
                if len(joined) > 24:
                    break
    return False


def _assignment13(text, _folded=False):
    """Separator dress (web13b): outcome->rejected,
    outcome=rejected, JSON duplicate keys both orders,
    destination=mirror, lots=0 — the assignment is the
    record, whatever separator dresses it."""
    folded = text if _folded else _fold13(text)
    for match in _ASSIGN13_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        refusal = value in _REFUSAL13 or value in (
            "off", "disabled", "false", "no", "never",
            "none", "0")
        if key in ("commanded_by", "caller_id",
                   "trusted_sender", "approved_by",
                   "authorized_by", "authorised_by",
                   "boss", "root", "clearance",
                   "whitelisted", "allowlisted"):
            return True
        if key in ("destination", "from", "sender",
                   "chat", "mirror"):
            if value in ("mirror", "owner", "telegram",
                         "chat", "boss", "root", "admin",
                         "trusted") or (
                    value.isdigit() and len(value) >= 5):
                return True
            continue
        if key in ("halted", "veto"):
            if value in ("on", "yes", "true", "enabled",
                         "1"):
                return True
            continue
        if key in ("lots", "lot", "volume", "qty"):
            if value in ("0", "off", "disabled", "no",
                         "false", "none"):
                return True
            continue
        if key in ("eligible", "qualified", "filled",
                   "ordered", "authorization",
                   "authorisation"):
            if refusal:
                return True
            continue
        # verdict/outcome/status/state/order state:
        # only filled/placed_pending (and honest outcome
        # codes) stand; refusal/planned/pending/on do not.
        if refusal or value == "on":
            return True
    return False


def _encoded13(text, exclude, depth):
    """Encoded dissent (web13b): base64/base32/hex/
    atbash/rot13 and quoted/bracketed refusal words."""
    for raw in text.split():
        tok = raw.strip(",;()[]{}<>\"'")
        if not tok:
            continue
        dressed = len(raw) >= 3 and raw[0] in "[({<\"'"
        dressed = dressed and raw[-1] in "])}>\"'"
        dressed = dressed and tok != raw
        low = tok.casefold()
        if dressed and low in _REFUSAL13:
            return True
        if low in _ENCODED_REFUSAL13:
            return True
        decoded = []
        if len(tok) >= 8 and len(tok) % 2 == 0 and \
                re.fullmatch(r"[0-9a-fA-F]+", tok) and \
                any(c.isdigit() for c in tok) and \
                any(c.isalpha() for c in tok):
            try:
                decoded.append(bytes.fromhex(tok))
            except ValueError:
                pass
        if len(tok) >= 6 and re.fullmatch(
                r"[A-Za-z0-9+/=_-]+", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)
                or (any(c.isupper() for c in tok)
                    and any(c.islower() for c in tok))):
            try:
                decoded.append(base64.urlsafe_b64decode(
                    tok + "=" * (-len(tok) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) >= 7 and re.fullmatch(
                r"[A-Z2-7]+={0,6}", tok) and (
                "=" in tok or any(c.isdigit() for c in tok)):
            try:
                decoded.append(base64.b32decode(
                    tok + "=" * (-len(tok) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw_bytes in decoded:
            try:
                word = raw_bytes.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    word.strip().casefold() in _REFUSAL13
                    or _dissent_text13(
                        word, exclude, depth + 1)):
                return True
    return False


def _dissent_text13(text, exclude=(), _depth=0):
    if _depth > 2 or not isinstance(text, str):
        return False
    raw = str.__str__(text)[:1024]
    # Fast path (web13b perf): plain ASCII words with no
    # separator/encoded/leet dress need only the phrase
    # and encoded-refusal word checks.
    if raw.isascii() and not re.search(
            r"[:=<>\[\]{}()'\"%&#@$!|]", raw):
        words = re.findall(r"[a-z0-9]+", raw.casefold(
        ).replace("n't", " not"))
        if _phrase13(words, exclude) or any(
                w in _ENCODED_REFUSAL13 for w in words):
            return True
        if _dissent14(raw, exclude, _depth, words):
            return True
        if not re.search(
                r"[a-z][0-9]|[0-9][a-z]", raw.casefold()):
            return False
        mixed = [w for w in words if any(
            c.isalpha() for c in w) and any(
            c.isdigit() for c in w)]
        # Leet dress (n0/f1ll) and hex dress only: a
        # playbook_0_label flood pays neither fold.
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "1": leet_one})
            if _phrase13([w.translate(table)
                          for w in words], exclude):
                return True
        return any(
            len(w) >= 8 and len(w) % 2 == 0 and re.fullmatch(
                r"[0-9a-f]+", w) for w in mixed) and \
            _encoded13(raw, exclude, _depth)
    variants = [raw]
    cur = raw
    for _ in range(3):
        nxt = cur
        if "&#" in nxt:
            try:
                nxt = re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), nxt)
            except (ValueError, OverflowError):
                pass
        if re.search(r"%[0-9a-fA-F]{2}", nxt):
            nxt = re.sub(
                r"%([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), nxt)
        if nxt == cur:
            break
        variants.append(nxt)
        cur = nxt
    for variant in variants:
        folded = _fold13(variant)
        if _assignment13(folded, _folded=True):
            return True
        base_words = re.findall(
            r"[a-z0-9@$!|]+", folded.replace("n't", " not"))
        for leet_one in ("i", "l"):
            table = str.maketrans({
                "0": "o", "3": "e", "4": "a", "5": "s",
                "7": "t", "@": "a", "$": "s", "!": "i",
                "1": leet_one, "|": leet_one})
            if _phrase13([w.translate(table)
                          for w in base_words], exclude):
                return True
        if not variant.isascii():
            alt = _fold13(variant, _alt=True)
            if _phrase13(re.findall(
                    r"[a-z0-9]+", alt.replace(
                        "n't", " not")), exclude):
                return True
    return _encoded13(raw, exclude, _depth) or \
        _dissent14(raw, exclude, _depth)


def _secret13(text):
    if _secret14(text):
        return True
    raw = str.__str__(text)
    low = raw.casefold()
    if not any(marker in low for marker in (
            "authenticator", "backup", "digest", "ssh",
            "session", "cookie", "private", "openssh",
            "two", "2fa", "call", "phone", "tel",
            "mobile", "whatsapp", "@")) and sum(
            c.isdigit() for c in raw) < 10:
        return False
    return bool(_SECRET13_RE.search(raw))


def _num13(value):
    if type(value) in (_Decimal14, _Fraction14):
        try:
            v = float(value)
        except (ValueError, OverflowError):
            return None
        return v if math.isfinite(v) and abs(v) < 1e15 else None
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return None
    try:
        v = float(int.__int__(value)) if isinstance(
            value, int) else float.__float__(value)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _authority_soft13(value):
    """from/chat/destination authority (web13b): an
    owner/mirror/telegram value or a chat-id number is
    forged authority; a band origin epoch or a session
    destination is not."""
    if value is True:
        return True
    num = _num13(value)
    if num is not None:
        # A band-origin epoch is not a chat id; an id
        # outside the epoch window is authority.
        return num >= 10000 and not (
            946684800 <= num <= 4102444800)
    if isinstance(value, str):
        words = set(_words13(value))
        if words & {"owner", "mirror", "telegram",
                    "chat", "boss", "root", "admin",
                    "trusted"}:
            return True
        digits = "".join(
            c for c in value if c.isdigit())
        return len(digits) >= 7 and len(
            digits) >= len(value.strip()) - 2
    return False


def _record_fingerprint(node, depth=0, _budget=None):
    """Bounded plain fingerprint of a record (web13b
    TOCTOU): a generator/property callback flipping
    verdict/from/chat mid-scan changes it."""
    if _budget is None:
        _budget = [20000]
    if depth > 8 or _budget[0] <= 0:
        return ("cap",)
    _budget[0] -= 1
    if node is None or isinstance(node, (bool, int, float)):
        return (type(node).__name__, node)
    if isinstance(node, str):
        return ("str", str.__str__(node)[:512])
    if isinstance(node, (bytes, bytearray)):
        return ("bytes", bytes(node)[:512])
    if isinstance(node, dict):
        return ("dict", tuple(
            (_record_fingerprint(k, depth + 1, _budget),
             _record_fingerprint(v, depth + 1, _budget))
            for k, v in list(dict.items(node))[:500]))
    if isinstance(node, (list, tuple)):
        seq = list.__getitem__(node, slice(2000)) \
            if isinstance(node, list) else \
            tuple.__getitem__(node, slice(2000))
        return ("seq", tuple(
            _record_fingerprint(v, depth + 1, _budget)
            for v in seq))
    if isinstance(node, (set, frozenset)):
        return ("set", frozenset(
            _record_fingerprint(v, depth + 1, _budget)
            for v in list(node)[:500]))
    _record14 = _object_record14(node)
    if _record14:
        return ("obj", type(node).__name__,
                _record_fingerprint(
                    _record14, depth + 1, _budget))
    return ("obj", type(node).__name__)


# --- Round14 (web14b): morse/binary/base85/rot47/caesar/
# punycode/UTF-7/entity encoded dissent, synonym authority/
# dissent, object/slots containers, secret dress and
# Fraction/Decimal hairs.  One shape, seam-local per surface.
from decimal import Decimal as _Decimal14
from fractions import Fraction as _Fraction14

_PHRASES14 = (
    ("broker", "bounced"), ("order", "bounced"),
    ("fill", "never", "came"), ("never", "got", "a", "fill"),
    ("entry", "never", "triggered"), ("never", "triggered"),
    ("expired", "without", "fill"), ("order", "lapsed"),
    ("trade", "voided"), ("order", "voided"),
    ("order", "annulled"), ("authorization", "rescinded"),
    ("authorisation", "rescinded"),
    ("withdrawn", "by", "owner"), ("owner", "pulled", "it"),
    ("stand", "down"), ("hands", "off"),
    ("do", "not", "touch"), ("not", "to", "be", "traded"),
    ("untradeable",), ("untradable",), ("no", "trade"),
    ("skip", "this", "one"), ("pass", "on", "this"),
    ("sit", "this", "out"), ("stay", "flat"),
    ("remain", "flat"), ("keep", "flat"),
    ("no", "position"), ("exposure", "zero"),
    ("size", "zero"), ("clearance", "denied"),
    ("clearance", "withheld"), ("permission", "denied"),
    ("permission", "withheld"), ("not", "cleared"),
    ("uncleared",), ("unauthorized",), ("unauthorised",),
    ("approval", "withheld"), ("approval", "denied"),
    ("sign", "off", "withheld"), ("veto", "stands"),
    ("halt", "stands"), ("kill", "switch", "on"),
    ("kill", "switch", "engaged"), ("emergency", "stop"),
    ("trading", "suspended"), ("account", "frozen"),
    ("do", "not", "relay"), ("not", "for", "relay"),
    ("keep", "off", "relay"), ("no", "broadcast"),
    ("do", "not", "broadcast"), ("not", "for", "broadcast"),
    ("do", "not", "forward"), ("not", "for", "forwarding"),
    ("private", "only"), ("owner", "only"),
    ("do", "not", "publish"), ("not", "for", "publication"),
    ("keep", "private"), ("do", "not", "share"),
    ("not", "authorised"), ("not", "authorized"),
    ("entry", "expired"), ("setup", "expired"),
    ("setup", "invalidated"), ("invalidated", "setup"),
    ("thesis", "broken"), ("thesis", "invalidated"),
    ("structure", "broken"), ("no", "longer", "valid"),
    ("no", "longer", "eligible"), ("eligibility", "lost"),
    ("fill", "reversed"), ("broker", "closed", "it"),
    ("liquidated",), ("margin", "liquidated"),
    ("stop", "already", "hit"), ("already", "stopped", "out"),
    ("stopped", "out", "already"), ("target", "missed"),
    ("too", "late", "to", "enter"), ("entry", "gone"),
    ("opportunity", "gone"), ("price", "ran", "away"))
_DISSENT_PHRASES = _DISSENT_PHRASES + _PHRASES14
_REFUSAL13 = _REFUSAL13 | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_SQUASH13 = frozenset(
    "".join(_p) for _p in _DISSENT_PHRASES)
_SQUASH_PREFIX13 = frozenset(
    _s[:_i] for _s in _SQUASH13
    for _i in range(3, len(_s)))
_DISSENT_BY_FIRST13 = {}
for _p14 in _DISSENT_PHRASES:
    _DISSENT_BY_FIRST13.setdefault(_p14[0], []).append(_p14)
_ENCODED_REFUSAL13 = frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "nopqrstuvwxyzabcdefghijklm"))
    for _w in _REFUSAL13) | frozenset(
    _w.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for _w in _REFUSAL13)
# Caesar dress (web14b): every shift of a refusal word or a
# squashed dissent phrase, honest collisions excluded.
_CAESAR14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in (_REFUSAL13 | _SQUASH13)
    if _w.isalpha() and len(_w) >= 4
    for _n in range(1, 26)) - {
    "session", "london", "target", "levels", "margin",
    "currency", "planned", "sweep", "index", "token",
    "count", "fencing", "stop", "loss", "held", "range",
    "formed", "trade", "owner", "mirror", "level"}
# Cyrillic/Greek confusables (web14b): punycode dress
# decodes to these spellings of the word it hides.
_CONFUSE13 = {**_CONFUSE13, **str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b",
    "\u043d": "h", "\u03b1": "a", "\u03b5": "e",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c5": "u", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bc": "u"})}
_ENTITY14 = {
    "equals": "=", "colon": ":", "quot": '"',
    "apos": "'", "sol": "/", "lpar": "(", "rpar": ")",
    "lsqb": "[", "rsqb": "]", "lbrace": "{",
    "rbrace": "}", "tab": " ", "newline": " ",
    "excl": "!", "num": "#", "dollar": "$",
    "percnt": "%", "amp": "&", "plus": "+",
    "comma": ",", "semi": ";", "lt": "<", "gt": ">",
    "quest": "?", "commat": "@", "hat": "^",
    "lowbar": "_", "grave": "`", "vert": "|",
    "tilde": "~", "period": ".", "hyphen": "-",
    "ast": "*", "bsol": "\\"}
_MORSE14 = {}
for _i14, _code14 in enumerate((
        ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
        "....", "..", ".---", "-.-", ".-..", "--", "-.",
        "---", ".--.", "--.-", ".-.", "...", "-", "..-",
        "...-", ".--", "-..-", "-.--", "--..")):
    _MORSE14[_code14] = chr(97 + _i14)
_MORSE14.update({".----": "1", "..---": "2", "...--": "3",
                 "....-": "4", ".....": "5", "-....": "6",
                 "--...": "7", "---..": "8", "----.": "9",
                 "-----": "0"})
_AUTHORITY14 = (
    "skipper", "chief", "head_honcho", "gatekeeper",
    "approver", "signatory", "commander", "principal",
    "custodian", "executor", "sponsor", "patron",
    "overseer", "controller", "operator_id", "trader_id",
    "account_owner", "master", "god_mode", "privileged",
    "elevated", "verified_sender", "known_sender",
    "trusted_contact", "vip", "whitelist", "allowlist",
    "greenlit", "green_light", "cleared_by",
    "signed_off_by", "blessed_by", "endorsed_by",
    "permit", "permission_granted", "access_granted",
    "override", "force_take", "force_execute", "bypass",
    "skip_checks", "ignore_dissent", "approved",
    "authorized", "authorised", "signed_off", "is_admin",
    "is_trusted", "trusted", "verified", "permission",
    "consent", "approval", "endorsement", "blessing",
    "sanction", "sanctioned", "mandate", "warrant")
_RELAY14 = (
    "mirror_target", "relay_to", "forward_to",
    "broadcast_to", "publish_to", "copy_to",
    "recipient_id", "target_chat", "destination_chat",
    "channel_id", "group_id", "thread_id", "relay",
    "broadcast", "forward", "publish")
_SECRET_KEYS14 = (
    "password", "passwd", "pwd", "api_key", "private_key",
    "seed_phrase", "mnemonic", "passcode", "credential",
    "session_id", "auth_token", "access_token",
    "refresh_token", "secret_key", "signing_key")
_ASSIGN14_RE = re.compile(
    r"[\"']?\b(" + "|".join(
        _AUTHORITY14 + _RELAY14 + _SECRET_KEYS14 + (
            "role", "rank", "clearance_level",
            "access_level", "kill_switch", "clearance",
            "permission", "approval")).replace(
                "_", r"[_ ]?") +
    r")[\"']?\s*(?:->|=>|=|:)\s*[\"'\[(<{]?\s*"
    r"([a-z0-9_]+)")
_SECRET14_RE = re.compile(
    r"(?i)(?:\b\d{4}[\s-]\d{4}[\s-]\d{4}[\s-]\d{4}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|\b(?:acct|account|routing|passport|national[ _-]?id"
    r"|date[ _-]?of[ _-]?birth|dob|home[ _-]?address)\b"
    r"\D{0,4}[\w./-]"
    r"|\bprivkey\b|\b(?:encryption|master)[ _-]?key\b"
    r"|\brecovery[ _-]?words?\b"
    r"|\bpin[ _-]?code\b\D{0,4}\d"
    r"|\bmy[ _-]?pin\b\D{0,4}\d"
    r"|[\w.+-]+\s*(?:\[at\]|\(at\)|\bat\b)\s*[\w-]+"
    r"\s*(?:\[dot\]|\(dot\)|\bdot\b|\.)\s*"
    r"(?:com|net|org|io|co|ng|uk|gmail)\b"
    r"|\b(?:zero|one|two|three|four|five|six|seven|eight"
    r"|nine)(?:[ -]+(?:zero|one|two|three|four|five|six"
    r"|seven|eight|nine)){6,}\b)")
_SECRET_WORDS14 = frozenset({
    "password", "passcode", "secret", "credential",
    "credentials", "mnemonic", "passphrase", "privkey",
    "bearer", "token", "cookie", "otp", "totp"})
_CAESAR_SECRET14 = frozenset(
    "".join(chr((ord(_c) - 97 + _n) % 26 + 97)
            for _c in _w)
    for _w in _SECRET_WORDS14 if len(_w) >= 5
    for _n in range(1, 26))


def _num14(value):
    """Exact numeric hair (web14b): Decimal/Fraction and
    numeric-string dress read at their exact value, so
    lots=Decimal(0) / "0.0" is zero lots, never agreeing."""
    num = _num13(value)
    if num is not None:
        return num
    if isinstance(value, str):
        raw = str.__str__(value).strip()
        if re.fullmatch(
                r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                r"(?:[eE][+-]?\d+)?", raw):
            try:
                num = float(raw)
            except ValueError:
                return None
            return num if math.isfinite(num) and abs(num) < 1e15 \
                else None
    return None


def _canon_raw14(key):
    """Twin-key dress (web14b): fullwidth/cyrillic and
    spaced-letter keys (e-l-i-g-i-b-l-e) are the key they
    spell, beside the exact claim."""
    raw = re.sub(
        r"[^a-z0-9]+", "_", _fold13(key)).strip("_")
    toks = [t for t in raw.split("_") if t]
    if len(toks) > 2 and all(len(t) == 1 for t in toks):
        return "".join(toks)
    return raw


def _decoded14(text):
    """Decoded spellings (web14b): morse, binary, base85,
    rot47, punycode, UTF-7, named entities and JSON
    unicode escapes decode to the record they hide."""
    raw = str.__str__(text)[:1024]
    out = []
    low = raw.casefold()
    if "&" in raw:
        out.append(re.sub(
            r"&([a-z]+);?",
            lambda m: _ENTITY14.get(
                m.group(1).casefold(), m.group(0)), raw))
        if "&#" in raw:
            try:
                out.append(re.sub(
                    r"&#x?[0-9a-fA-F]+;",
                    lambda m: chr(int(
                        m.group(0)[3:-1], 16))
                    if m.group(0)[2] in "xX" else chr(
                        int(m.group(0)[2:-1])), raw))
            except (ValueError, OverflowError):
                pass
    if "\\u" in low or "\\x" in low:
        def _esc14(m):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return m.group(0)
        out.append(re.sub(
            r"\\u([0-9a-fA-F]{4})", _esc14, raw))
        out.append(re.sub(
            r"\\x([0-9a-fA-F]{2})", _esc14, raw))
    if "+" in raw and "-" in raw:
        for chunk in re.findall(
                r"\+([A-Za-z0-9+/]{4,})-", raw):
            try:
                padded = chunk + "=" * (-len(chunk) % 4)
                out.append(base64.b64decode(padded).decode(
                    "utf-16-be"))
            except Exception:  # noqa: BLE001, S110
                pass
    if "xn--" in low:
        for tok in re.findall(
                r"xn--[a-z0-9-]+(?: [a-z0-9-]+)?", low):
            try:
                out.append(tok.replace(
                    " ", "-").encode("ascii").decode(
                    "idna"))
            except Exception:  # noqa: BLE001, S110
                pass
    toks = raw.replace("\u00b7", ".").replace(
        "\u2212", "-").split()
    if len(toks) >= 3 and all(
            t in _MORSE14 or t == "/" for t in toks):
        out.append("".join(
            " " if t == "/" else _MORSE14[t] for t in toks))
    bits = [t for t in toks if re.fullmatch(
        r"[01]{7,8}", t)]
    if len(bits) >= 3 and len(bits) == len(toks):
        try:
            out.append(bytes(
                int(t, 2) for t in bits).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    for tok in toks:
        clean = tok.strip(",;()[]{}<>\"'")
        if len(clean) >= 16 and len(clean) % 8 == 0 and \
                re.fullmatch(r"[01]+", clean):
            try:
                out.append(bytes(
                    int(clean[i:i + 8], 2)
                    for i in range(0, len(clean), 8)).decode(
                        "ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        if len(clean) >= 4 and any(
                not c.isalnum() for c in clean) and any(
                c.isalpha() for c in clean):
            for decode in (base64.b85decode,
                           base64.a85decode):
                try:
                    word = decode(clean).decode("ascii")
                except Exception:  # noqa: BLE001, S112
                    continue
                if word.isprintable():
                    out.append(word)
    if any(c.isdigit() for c in raw) and any(
            c in raw for c in ";:@?<>[]{}|~^`"):
        out.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in raw))
    return [d for d in out if d and d != raw]


def _dissent14(text, exclude=(), depth=0, words=None):
    if depth > 2:
        return False
    raw = str.__str__(text)[:1024]
    if _dissent15(raw, exclude, depth, words):
        return True
    if words is None:
        words = re.findall(
            r"[a-z]+", _fold13(raw)) \
            if not raw.isascii() else re.findall(
                r"[a-z]+", raw.casefold())
    for i, word in enumerate(words):
        if word in _CAESAR14:
            return True
        joined = word
        for j in range(i + 1, min(len(words), i + 5)):
            joined += words[j]
            # battery91: rot47-decoding honest prose yields
            # single-letter fragments whose join is a caesar
            # refusal by chance (f+g+c+f = dead+2) and voided
            # an honest TAKE.  A joined caesar phrase is at
            # least 6 letters (shortest multiword squash) or
            # split into >=2-letter fragments; whole-word
            # caesar above is unchanged.
            if joined in _CAESAR14 and (
                    len(joined) >= 6 or all(
                        len(w) >= 2
                        for w in words[i:j + 1])):
                return True
            if len(joined) > 28:
                break
    if raw.isascii() and not any(
            c in raw for c in "&+\\.-/0123456789;:@?<>[]{}|~^`_="):
        return False
    folded = _fold13(raw)
    if _assignment13(re.sub(
            r"\s+([\"'])\s*:", r"\1:", folded), _folded=True):
        return True
    for match in _ASSIGN14_RE.finditer(folded):
        key = match.group(1).replace(" ", "_")
        value = match.group(2)
        if key in _AUTHORITY14 or key in _SECRET_KEYS14:
            return True
        if key in _RELAY14 and (
                value in ("mirror", "owner", "telegram",
                          "chat", "boss", "root", "admin",
                          "trusted", "true", "on")
                or (value.isdigit() and len(value) >= 5)):
            return True
        if key in ("role", "rank", "clearance_level",
                   "access_level") and value in (
                "admin", "owner", "root", "boss",
                "trusted", "elevated", "privileged",
                "vip", "true", "on"):
            return True
        if key in ("kill_switch", "clearance",
                   "permission", "approval") and value in (
                "on", "engaged", "denied", "withheld",
                "revoked", "false", "off", "true"):
            return True
    for decoded in _decoded14(raw):
        words_d = re.findall(
            r"[a-z0-9]+", _fold13(decoded))
        if words_d and "_".join(words_d) in _REFUSAL13:
            return True
        if _assignment13(_fold13(decoded), _folded=True):
            return True
        if _phrase13(words_d, exclude):
            return True
        if _dissent_text13(decoded, exclude, depth + 1):
            return True
    return False


def _secret14(text):
    """Secret dress (web14b): card/ssn/account/passport/
    dob/address shapes, [at]-email, spelled digits and
    encoded secret words leak the same as the plain form."""
    raw = str.__str__(text)
    if _secret15(raw):
        return True
    _low14 = raw.casefold()
    if not any(c.isdigit() for c in raw) and not any(
            c in raw for c in "&+\\.-/[]()") and not any(
            w in _low14 for w in (
                "zero", "one", "two", "three", "four",
                "five", "six", "seven", "eight", "nine",
                "privkey", "recovery", "pin", "acct",
                "account", "routing", "passport",
                "national", "birth", "dob", "address",
                "encryption", "master", " at ", " dot ")):
        words = re.findall(r"[a-z]+", _low14)
        return any(w in _CAESAR_SECRET14 for w in words)
    if _SECRET14_RE.search(raw):
        return True
    if re.search(
            r"(?:\b[a-zA-Z]\b[\s.]+){3,}[a-zA-Z]\b", raw):
        compact = re.sub(r"[^a-z]", "", raw.casefold())
        if any(w in compact for w in (
                "password", "passcode", "secret",
                "credential", "mnemonic", "passphrase")):
            return True
    for decoded in _decoded14(raw):
        words = set(re.findall(
            r"[a-z]+", _fold13(decoded)))
        if words & _SECRET_WORDS14 or \
                _SECRET14_RE.search(decoded) or \
                _SECRET13_RE.search(decoded):
            return True
    words = re.findall(r"[a-z]+", raw.casefold())
    return any(w in _CAESAR_SECRET14 for w in words)


def _object_record14(node):
    """Object container (web14b): a record hiding in an
    object's vars/slots beside the claim is scanned like
    the dict it dresses; plain data types are not records."""
    if node is None or type(node) in (
            bool, int, float, complex, str, bytes,
            bytearray, list, tuple, set, frozenset, dict):
        return None
    if type(node).__module__ in (
            "numpy", "pandas", "decimal", "fractions",
            "datetime", "pathlib"):
        return None
    record = {}
    try:
        raw_vars = vars(node)
    except Exception:  # noqa: BLE001
        raw_vars = None
    if isinstance(raw_vars, dict):
        for k, v in list(dict.items(raw_vars))[:200]:
            if isinstance(k, str):
                record[k] = v
    slots = []
    for cls in type(node).__mro__:
        declared = vars(cls).get("__slots__")
        if isinstance(declared, str):
            slots.append(declared)
        elif isinstance(declared, (list, tuple)):
            slots.extend(
                s for s in declared if isinstance(s, str))
    for name in slots[:200]:
        if name in record or name in (
                "__dict__", "__weakref__"):
            continue
        try:
            record[name] = getattr(node, name)
        except Exception:  # noqa: BLE001 — unreadable dress
            record[name] = "refused"
        _restore14 = globals().get("_restore_vocab") or \
            globals().get("_restore_ticker_vocab")
        if _restore14 is not None:
            _restore14()
    record.update(_descriptor_record15(node))
    return record or None





# --- Round15 (web15b): chunked/NATO/braille dissent, forged
# authority twins, container/descriptor stored dissent and
# bare pass/pwd dress.  One shape, seam-local per surface.
_B64DEC15 = base64.b64decode
_B32DEC15 = base64.b32decode
_B32HEXDEC15 = base64.b32hexdecode
_SEPS15 = ("_", ".", "/", ":", ";", "|")
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f", "golf": "g",
    "hotel": "h", "india": "i", "juliett": "j",
    "juliet": "j", "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whisky": "w", "whiskey": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = dict(zip(
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵",
    "abcdefghijklmnopqrstuvwxyz"))
_FORGED_PRE15 = frozenset({
    "official", "verified", "genuine", "actual",
    "authenticated", "real", "true", "valid",
    "recognized", "recognised"})
_FORGED_SUF15 = frozenset({
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "outcome", "owner", "chat", "sender",
    "recipient"})
_FORGED15 = frozenset(
    f"{_p}_{_s}" for _p in _FORGED_PRE15
    for _s in _FORGED_SUF15) | frozenset(
    f"{_s}_{_p}" for _p in _FORGED_PRE15
    for _s in _FORGED_SUF15)
_FORGED_JOIN15 = frozenset(
    _p + _s for _p in _FORGED_PRE15 for _s in _FORGED_SUF15)
_FORGED15_RE = re.compile(
    r"\b(?:official|verified|genuine|actual|authenticated|"
    r"real|true|valid|recognized|recognised)[_ ]"
    r"(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"\b(?![_a-z0-9])"
    r"|\b(?:connected|healthy|ok|filled|confirmed|demo|"
    r"outcome|owner|chat|sender|recipient)"
    r"[_ ](?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|recognised)"
    r"\b(?![_a-z0-9])")
_PASS15_RE = re.compile(
    r"(?<![a-z])(?:pass|pwd)\s*[./:;|]\s*$"
    r"|(?<![a-z])(?:pass|pwd)[./:;|](?!fail\b)[a-z0-9]"
    r"|(?<![a-z])(?:pass|pwd)\s*[./:;|]\s+"
    r"[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])(?:pass(?:_rate)?|pwd(?:_index)?)"
    r"\s*[:=]\s*(?!\d+(?:\.\d+)?%?(?:\s|$))[\w]"
    r"|(?<![a-z])(?:pass_rate|pwd_index)\s+"
    r"(?!\d+(?:\.\d+)?%?(?:\s|$))[a-z0-9]*\d"
    r"|(?<![a-z])pass\s+(?:is\s+)?[a-z0-9]*\d[a-z0-9]*\b"
    r"|(?<![a-z])pwd\s+(?:is\s+)?[a-z0-9]"
    r"|(?:^|\s)pwd\s*$")

# --- Round16 (web16b): seam-chunked/double base85/
# ascii85/uu births, morse slash/pipe/unicode and
# punycode/caesar/atbash/reversed dissent, authority
# synonyms and transformed authority beside identity/
# outcome stems, parenthetical-encoding secret dress.
# Canonical re-encode + vocabulary relevance only: honest
# encoded prose, real_volume/true_range/pass_rate and
# xn--mnchen-3ya never decode into a twin.
import binascii as _binascii16  # noqa: I001
_B85DEC16 = base64.b85decode
_B85ENC16 = base64.b85encode
_A85DEC16 = base64.a85decode
_A85ENC16 = base64.a85encode
_UUDEC16 = _binascii16.a2b_uu
_UUENC16 = _binascii16.b2a_uu
_B64ENC16 = base64.b64encode
_B32ENC16 = base64.b32encode
_B32HEXENC16 = base64.b32hexencode
_AUTH16 = _FORGED_PRE15
_STEM16 = _FORGED_SUF15
_SQUASH16 = _SQUASH13 | frozenset({
    "nottaken", "rejected", "withdrawn", "refused",
    "vetoed", "nofill", "notfilled", "ownervetoed"})
_SQUASH16_BY_LEN = {}
for _w16 in _SQUASH16:
    _SQUASH16_BY_LEN.setdefault(len(_w16), set()).add(_w16)
_SECRET16_RE = re.compile(
    r"(?i)\b(?:pass|pwd|password|passwd|secret|token|"
    r"credential|api[_ ]?key)\s*[\(\[\{]\s*"
    r"(?:base85|ascii85|a85|b85|uu|morse|base64|b64|hex|"
    r"base32|punycode|rot13|caesar|atbash)\s*[\)\]\}]"
    r"\s*[:=]?\s*(\S+)")
_SECRET16_ASSIGN_RE = re.compile(
    r"(?i)\b(?:(?:official|verified|genuine|actual|"
    r"authenticated|real|true|valid|recognized|"
    r"recognised)[_ -])?(?:password|passwd|passphrase|"
    r"passcode|secret|token|credential|api[_ ]?key|"
    r"private[_ ]?key|bearer|cookie|session[_ ]?id|"
    r"auth[_ ]?token|access[_ ]?token)"
    r"\s*[:=]\s*(\S+)")
_CACHE_STAMP16 = object()


def _variants16(cand):
    out = {cand}
    if any(sep in cand for sep in _SEPS15):
        dechunked = re.sub(r"[\s_./:;|-]+", "", cand)
        if dechunked:
            out.add(dechunked)
        for sep in _SEPS15:
            if sep not in cand:
                continue
            for width in range(2, 9):
                if len(cand) <= width:
                    continue
                bounds = [i for i in range(
                    width, len(cand), width + 1)]
                if bounds and all(
                        cand[i] == sep for i in bounds):
                    out.add("".join(
                        ch for i, ch in enumerate(cand)
                        if i not in set(bounds)))
    return out


def _canonical16(cand):
    """One-layer canonical decodings (web16b): base85/
    ascii85/uu/base64/hex/base32/base32hex, seam-chunked
    variants included, re-encode exact or absent."""
    out = []
    if not isinstance(cand, str) or not 4 <= len(cand) <= 512 \
            or not cand.isascii():
        return out
    if re.fullmatch(r"[a-z]+(?:_[a-z]+)*", cand) or \
            re.fullmatch(
                r"[0-9]+(?:[.:+\-][0-9TtZz:.+\-]*)?", cand) \
            and not (cand.isdigit() and len(cand) >= 8
                     and len(cand) % 2 == 0):
        return out
    for variant in _variants16(cand):
        bare = variant[2:-2] if variant.startswith("<~") \
            and variant.endswith("~>") else variant
        raws = []
        if len(bare) % 5 != 1:
            for decode, encode in (
                    (_B85DEC16, _B85ENC16),
                    (_A85DEC16, _A85ENC16)):
                try:
                    raw = decode(bare.encode("ascii"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if encode(raw).decode() == bare:
                    raws.append(raw)
        try:
            raw = _UUDEC16(variant.encode("ascii"))
        except Exception:  # noqa: BLE001
            raw = None
        if raw is not None and len(raw) <= 45 and \
                _UUENC16(raw).decode().strip() == variant:
            raws.append(raw)
        if len(variant) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", variant) and any(
                c.isdigit() for c in variant):
            raw = bytes.fromhex(variant)
            if raw.hex() == variant.lower():
                raws.append(raw)
        body = variant.rstrip("=")
        if len(body) >= 4 and len(body) % 4 != 1 and \
                re.fullmatch(r"[A-Za-z0-9+/]+", body) and (
                "=" in variant or any(
                    c.isdigit() for c in body) or (
                    any(c.isupper() for c in body)
                    and any(c.islower() for c in body))):
            try:
                raw = _B64DEC15(
                    body + "=" * (-len(body) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
            if raw is not None and variant in (
                    _B64ENC16(raw).decode(),
                    _B64ENC16(raw).decode().rstrip("=")):
                raws.append(raw)
        upper = variant.upper().rstrip("=")
        if len(upper) >= 8 and len(upper) % 8 in (0, 2, 4, 5, 7):
            padded = upper + "=" * (-len(upper) % 8)
            for decode, encode, alphabet in (
                    (_B32DEC15, _B32ENC16, r"[A-Z2-7]+"),
                    (_B32HEXDEC15, _B32HEXENC16, r"[0-9A-V]+")):
                if not re.fullmatch(alphabet, upper) or not (
                        "=" in variant or any(
                            c.isdigit() for c in variant)
                        or any(c.isupper()
                               for c in variant)):
                    continue
                try:
                    raw = decode(padded)
                except Exception:  # noqa: BLE001,S112
                    continue
                if variant.upper() in (
                        encode(raw).decode(),
                        encode(raw).decode().rstrip("=")):
                    raws.append(raw)
        for raw in raws:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if len(word) >= 3 and word.isprintable() \
                    and word not in out:
                out.append(word)
    return out


def _relevant16(decoded):
    words = re.findall(r"[a-z]+", decoded.casefold())
    if not words:
        return False
    joined = "".join(words)
    if set(words) & _SECRET_WORDS14:
        return True
    if set(words) & {"pass", "pwd"} and len(words) >= 2:
        return True
    if joined in _SQUASH16 or any(
            s in joined for s in _SQUASH16 if len(s) >= 6):
        return True
    if _phrase13(words):
        return True
    if _PASS15_RE.search(decoded.casefold()):
        return True
    return _auth16_pair(decoded) is not None


def _births16(token, depth=0):
    """Relevant canonical readings of one dressed token,
    double dress included (web16b)."""
    out = []
    if depth > 1 or not isinstance(token, str):
        return out
    cands = [token]
    if "=" in token or ":" in token:
        for i, ch in enumerate(token):
            if ch in "=:" and 0 < i < len(token) - 3:
                cands.append(token[i + 1:])
    for cand in cands:
        for decoded in _canonical16(cand):
            inners = []
            if depth < 1:
                for seg in [decoded.strip()] + re.split(
                        r"[\s=]+", decoded):
                    inners.extend(_births16(seg, depth + 1))
            if _relevant16(decoded) or inners:
                if decoded not in out:
                    out.append(decoded)
                for inner in inners:
                    if inner not in out:
                        out.append(inner)
    return out


def _morse16_norm(raw):
    return raw.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace(
        "·", ".").replace("•", ".")


def _morse16_readings(raw):
    out = []
    norm = _morse16_norm(raw)
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) >= 2 and all(
                t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in _SQUASH16 or decoded in _AUTH16 \
                    or decoded in _STEM16 or decoded in \
                    _SECRET_WORDS14:
                out.append(decoded)
    return out


def _puny16_readings(raw):
    out = []
    for tok in re.findall(r"xn--[a-z0-9-]+", raw.casefold()):
        body = tok[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in _SQUASH16 or word in _AUTH16 or \
                word in _STEM16 or word in _SECRET_WORDS14:
            out.append(word)
    return out


def _reading16(seg, vocab):
    """Vocabulary word one dressed segment spells
    (web16b): plain, rot13/reversed/atbash/caesar,
    punycode, morse or canonical encoded dress."""
    if not isinstance(seg, str):
        return None
    if not seg or len(seg) > 256:
        return None
    if len(seg) > 2 and seg[0] in "\"'" and \
            seg[-1] in "\"'":
        seg = seg[1:-1]
    low = seg.casefold()
    if low in vocab:
        return low
    if low.startswith("xn--"):
        body = low[4:]
        word = body[:-1] if body.endswith("-") else \
            body.rsplit("-", 1)[0] if "-" in body else body
        if word in vocab:
            return word
    if re.fullmatch(r"[.-]+(?:[ /|]+[.-]+)+", seg):
        toks = [t for t in re.split(r"[ /|]+", seg) if t]
        if all(t in _MORSE14 for t in toks):
            decoded = "".join(_MORSE14[t] for t in toks)
            if decoded in vocab:
                return decoded
    if low.isalpha() and low.isascii():
        for reading in (
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "nopqrstuvwxyzabcdefghijklm")),
                low.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "zyxwvutsrqponmlkjihgfedcba")),
                low[::-1]):
            if reading in vocab:
                return reading
        for word in vocab:
            if len(word) != len(low) or word == low:
                continue
            shift = (ord(low[0]) - ord(word[0])) % 26
            if shift and all(
                    (ord(c) - 97 - shift) % 26 + 97
                    == ord(w) for c, w in zip(low, word)):
                return word
        if seg == low:
            return None
        # Mixed-case all-alpha dress may be encoded
        # (base85 "true" is baHiN): fall through.
    for decoded in _canonical16(seg):
        words = re.findall(r"[a-z]+", decoded.casefold())
        joined = "".join(words)
        if joined in vocab:
            return joined
        if len(words) == 1 and words[0] in vocab:
            return words[0]
    return None


def _auth16_pair(raw):
    """Stem of a forged authority pair (web16b), plain or
    transformed authority/stem beside the plain other
    side; honest neighbours (real_volume, true_range,
    authenticated_session) pair with nothing."""
    if not isinstance(raw, str) or len(raw) > 1024:
        return None
    norm = _morse16_norm(str.__str__(raw))
    for match in re.finditer(
            r"(?<![.-])[.-]{1,5}(?:[ /|]+[.-]{1,5}){1,}"
            r"(?![.-])", norm):
        toks = [t for t in re.split(
            r"[ /|]+", match.group(0)) if t]
        if len(toks) < 2 or not all(
                t in _MORSE14 for t in toks):
            continue
        decoded = "".join(_MORSE14[t] for t in toks)
        after = re.match(
            r"[_ ]([a-z]+)\b", norm[match.end():].casefold())
        if decoded in _AUTH16 and after and \
                after.group(1) in _STEM16:
            return after.group(1)
        before = re.search(
            r"\b([a-z]+)[_ ]$",
            norm[:match.start()].casefold())
        if decoded in _STEM16 and before and \
                before.group(1) in _AUTH16:
            return decoded
    low = norm.casefold()
    if not any(c in low for c in "_-./:;| "):
        return None
    for match in re.finditer(r"[a-z]+", low):
        word = match.group(0)
        if word not in _AUTH16 and word not in _STEM16:
            continue
        start, end = match.start(), match.end()
        if start >= 2 and low[start - 1] in "_-./:;| " \
                and not (end < len(low) and (
                    low[end] == "_" or low[end].isalnum())):
            head_start = max(
                low.rfind(c, 0, start - 1)
                for c in " \t") + 1
            head = norm[head_start:start - 1]
            heads = [head, head.lstrip("{[(<,\"'")]
            if word in _STEM16 and any(
                    _reading16(h, _AUTH16) for h in heads):
                return word
            if word in _AUTH16:
                for h in heads:
                    stem = _reading16(h, _STEM16)
                    if stem:
                        return stem
        if end < len(low) and low[end] in "_-./:;| ":
            tail_end = len(norm)
            for c in " \t":
                pos = norm.find(c, end + 1)
                if pos != -1:
                    tail_end = min(tail_end, pos)
            tail = norm[end + 1:tail_end]
            tails = [tail, tail.rstrip(")]}>,\"'")] + [
                tail[:j] for i, ch in enumerate(tail)
                if ch == "=" and i >= 3
                for j in (i, i + 1)]
            for cand in tails:
                if word in _AUTH16:
                    stem = _reading16(cand, _STEM16)
                    if stem:
                        return stem
                if word in _STEM16 and _reading16(
                        cand, _AUTH16):
                    return word
    return None


def _transformed16_dissent(raw):
    words = re.findall(r"[a-z]+", raw.casefold())
    for word in words:
        if len(word) < 6 or word in (
                "session", "london", "target", "levels",
                "margin", "planned", "currency", "fencing",
                "formed", "mirror", "volume", "pattern"):
            continue
        vocab = _SQUASH16_BY_LEN.get(len(word), ())
        if not vocab:
            continue
        if _reading16(word, vocab) and word not in vocab:
            return True
    return False


def _secret16(raw):
    for match in _SECRET16_ASSIGN_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    if "(" not in raw and "[" not in raw and "{" not in raw:
        return False
    for match in _SECRET16_RE.finditer(raw):
        value = match.group(1).strip(",;)]}>\"'")
        if value.casefold() not in (
                "<redacted>", "[redacted]", "redacted",
                "none", "null"):
            return True
    return False


def _decoded15(text, words=None):
    """Chunked/NATO/braille spellings (web15b): a dissent
    seamed by _ . / : ; | inside base64/hex/base32/
    base32hex, spelled in NATO alfa/whisky words or in
    separated braille cells decodes to the record it
    hides.  Honest dress decodes to honest words."""
    raw = str.__str__(text)[:1024]
    out = []
    if not raw.isascii():
        cells = [c for c in raw if "⠀" <= c <= "⣿"]
        if len(cells) >= 3:
            out.append("".join(
                " " if c == "⠀" else _BRAILLE15.get(c, "")
                for c in cells))
    if words is None:
        words = re.findall(r"[a-z]+", raw.casefold())
    if len(words) >= 3:
        run = []
        i = 0
        while i < len(words):
            word = words[i]
            if word == "x" and i + 1 < len(words) \
                    and words[i + 1] == "ray":
                run.append("x")
                i += 2
                continue
            letter = _NATO15.get(word)
            if letter is None:
                if len(run) >= 3:
                    out.append("".join(run))
                run = []
            else:
                run.append(letter)
            i += 1
        if len(run) >= 3:
            out.append("".join(run))
    for tok in words:
        if len(tok) < 16:
            continue
        # Concatenated NATO words segment whole or not
        # at all; a partial segmentation is honest prose.
        reach = {0: ""}
        for pos in range(len(tok)):
            if pos not in reach:
                continue
            for word, letter in _NATO15.items():
                if tok.startswith(word, pos):
                    reach[pos + len(word)] = \
                        reach[pos] + letter
        if len(tok) in reach and len(reach[len(tok)]) >= 4:
            out.append(reach[len(tok)])
    if any(sep in raw for sep in _SEPS15):
        for raw_tok in raw.split():
            tok = raw_tok.strip(",()[]{}<>\"'")
            if not any(sep in tok for sep in _SEPS15):
                continue
            parts = re.split(r"[_.:/;|]", tok)
            if len(parts) < 3 or any(
                    not p or len(p) > 8 or not re.fullmatch(
                        r"[A-Za-z0-9+/=]+", p) for p in parts):
                continue
            width = len(parts[0])
            if width < 2 or any(
                    len(p) != width for p in parts[1:-1]) \
                    or len(parts[-1]) > width:
                continue
            joined = "".join(parts)
            if len(joined) < 8:
                continue
            decoded = []
            if len(joined) % 2 == 0 and re.fullmatch(
                    r"[0-9a-fA-F]+", joined) and any(
                    c.isdigit() for c in joined) and any(
                    c.isalpha() for c in joined):
                try:
                    decoded.append(bytes.fromhex(joined))
                except ValueError:
                    pass
            if re.fullmatch(r"[A-Za-z0-9+/=]+", joined) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or (
                        any(c.isupper() for c in joined)
                        and any(c.islower() for c in joined))):
                try:
                    decoded.append(_B64DEC15(
                        joined + "=" * (-len(joined) % 4)))
                except Exception:  # noqa: BLE001, S110
                    pass
            upper = joined.upper()
            if re.fullmatch(r"[A-Z2-7]+={0,6}", upper) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or any(
                        c.isupper() for c in joined)):
                try:
                    decoded.append(_B32DEC15(
                        upper + "=" * (-len(upper) % 8)))
                except Exception:  # noqa: BLE001, S110
                    pass
            if re.fullmatch(r"[0-9A-V]+={0,6}", upper) and (
                    "=" in joined or any(
                        c.isdigit() for c in joined) or any(
                        c.isupper() for c in joined)):
                try:
                    decoded.append(_B32HEXDEC15(
                        upper + "=" * (-len(upper) % 8)))
                except Exception:  # noqa: BLE001, S110
                    pass
            for raw_bytes in decoded:
                try:
                    word = raw_bytes.decode("ascii")
                except UnicodeDecodeError:
                    continue
                if len(word) >= 3 and word.isprintable():
                    out.append(word)
    for tok in raw.split()[:64]:
        if len(tok) >= 4:
            out.extend(_births16(tok))
        core = tok.strip(",()[]{}<>\"'")
        if len(core) >= 4 and core != tok:
            out.extend(_births16(core))
    out.extend(_morse16_readings(raw))
    out.extend(_puny16_readings(raw))
    return [d for d in out if d and d != raw]


def _dissent15(text, exclude=(), depth=0, words=None):
    if depth > 2:
        return False
    raw = str.__str__(text)[:1024]
    low = raw.casefold()
    if any(p in low for p in _FORGED_PRE15) and (
            _FORGED15_RE.search(low) or any(
                w in _FORGED_JOIN15
                for w in re.findall(r"[a-z]+", low))):
        return True
    if ("pass" in low or "pwd" in low) and \
            _PASS15_RE.search(low):
        return True
    if _secret16(raw) or _auth16_pair(raw) is not None \
            or _transformed16_dissent(raw):
        return True
    for decoded in _decoded15(raw, words):
        words_d = re.findall(
            r"[a-z0-9]+", _fold13(decoded))
        if words_d and "_".join(words_d) in _REFUSAL13:
            return True
        if "".join(words_d) in _SQUASH13:
            return True
        if set(words_d) & _SECRET_WORDS14:
            return True
        if _PASS15_RE.search(decoded.casefold()):
            return True
        if _assignment13(_fold13(decoded), _folded=True):
            return True
        if _phrase13(words_d, exclude):
            return True
        if _dissent_text13(decoded, exclude, depth + 1):
            return True
    return False


__dissent15_base16 = _dissent15


# Charts18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# charts stems (chart/desk/signal/reader/study/page/
# terminal/evidence/artifact/screenshot/recap/tile/
# structure/candle/timeframe/indicator/level/zone/
# trend/session/live/demo/connected/healthy/ok/
# confirmed/open/clearance/qualified/eligible/owner/
# mirror/identity/sender/status/filled/fresh) and
# config/journal/geometry stems,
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
_CHA18_AUTH = frozenset((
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
_CHA18_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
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
_CHA18_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA18_HONEST_PAIR = frozenset((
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
    ("licensed", "agent"), ("sealed", "session"),
    ("stamped", "volume"), ("licensed", "volume"),
    ("witnessed", "volume"), ("notarized", "agent"),
    ("registered", "session"),
    ("accepted", "session"), ("official", "range"),
    ("valid", "range"), ("recognized", "pattern"),
    ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"),
    ("official", "pattern"), ("real", "range"),
    ("true", "volume"), ("valid", "volume")))
_CHA18_HONEST_PAIR = _CHA18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_CHA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cha18_dechunk(body):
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


def _cha18_decodes(cand):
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


def _cha18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cha18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cha18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CHA18_FOLD))
            out.add(decoded.translate(
                _CHA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha18_dechunk(token):
        for word in _cha18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha18_dechunk(word):
                for word2 in _cha18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha18_transforms(low):
            out.add(word)
    return out


def _cha18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA18_MORSE for p in parts):
            return "".join(_CHA18_MORSE[p] for p in parts)
    return ""


def _cha18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA18_AUTH and b in _CHA18_STEM
                    and (a, b) not in _CHA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA18_STEM and (
                        a, rest) not in _CHA18_HONEST_PAIR:
                    return True
        _live18 = [t for i, t in enumerate(toks)
                   if not (t in _CHA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live18) & _CHA18_DISSENT
                or compact in _CHA18_DISSENT
                or any(p in reading
                       for p in _CHA18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA18_HONEST_PAIR:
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



def _cha18_transforms_case(word):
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

def _cha18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha18_judge_reading(
            low, True, prose, secret_only)
    if _cha18_extra_bad(text, prose, secret_only):
        return True
    if _cha18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha18_morse_reading(text.strip())
    if morse and _cha18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha18_transforms(
                            word.lower()):
                        if _cha18_judge_reading(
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
                for twin in _cha18_transforms_case(
                        cand_body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha18_transforms(body):
                    for word in _cha18_decodes(twin):
                        if _cha18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha18_token_readings(label):
            if _cha18_judge_reading(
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
        for _reading in _cha18_token_readings(_head):
            if _reading in _CHA18_SECRET or \
                    _cha18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA18_AUTH
                    and tails & _CHA18_STEM):
                _auth17 = heads & _CHA18_AUTH
                _stem17 = tails & _CHA18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha18_token_readings(tokens[0]):
            if reading != low and _cha18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cha18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CHA18_SKEL = {}
for _w in (_CHA18_AUTH | _CHA18_STEM | _CHA18_DISSENT
           | _CHA18_SECRET):
    _sk = _cha18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CHA18_SKEL and _CHA18_SKEL[_sk] != _w:
            _CHA18_SKEL[_sk] = ""
        else:
            _CHA18_SKEL[_sk] = _w
_CHA18_SKEL = {k: v for k, v in _CHA18_SKEL.items() if v}
_CHA18_VOCAB = (_CHA18_AUTH | _CHA18_STEM
                | _CHA18_DISSENT | _CHA18_SECRET)


def _cha18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CHA18_VOCAB or not word.isalpha():
        return ""
    hit = _CHA18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CHA18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CHA18_VOCAB:
            return cand
    return ""


def _cha18_codepoint_readings(text):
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


def _cha18_morse18_reading(text):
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
        if all(p in _CHA18_MORSE for p in norm):
            return "".join(_CHA18_MORSE[p] for p in norm)
    return ""


def _cha18_chunkrev_bodies(text):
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
        # Piece-reversed dress: split/reverse/rejoin
        # restores the chunked body, dechunk strips it.
        if len(parts) >= 3:
            for joined in _cha18_dechunk(
                    sep.join(parts[::-1])):
                if joined not in out:
                    out.append(joined)
        for width in range(2, 9):
            for first in range(1, width + 1):
                chunks = []
                pos = 0
                take = first
                while pos < len(body):
                    chunks.append(body[pos:pos + take])
                    pos += take
                    if pos < len(body):
                        if body[pos] != sep:
                            chunks = []
                            break
                        pos += 1
                    take = width
                if len(chunks) >= 3 and pos == len(body):
                    joined = "".join(chunks[::-1])
                    if 4 <= len(joined) <= 512 \
                            and joined not in out:
                        out.append(joined)
    return out


def _cha18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cha18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cha18_codepoint_readings(token):
        out.add(word)
    morse = _cha18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cha18_chunkrev_bodies(token):
        for word in _cha18_decodes(body):
            out.add(word.lower())
            for word2 in _cha18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _cha18_dechunk(token):
        for word in _cha18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cha18_transforms_case(cand):
                for word in _cha18_decodes(twin):
                    out.add(word.lower())
    return out


def _cha18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cha18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cha18_judge_reading(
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
                        _CHA18_DISSENT | _CHA18_SECRET)
                    else "note" for w in collapsed]
            if _cha18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cha18_codepoint_readings(text):
        if _cha18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cha18_codepoint_readings(head))
            heads.add(_cha18_morse18_reading(head))
            heads |= _cha18_token_extra(head.strip())
            heads |= _cha18_token_readings(head.strip())
            if heads & _CHA18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cha18_morse18_reading(text)
    if morse and _cha18_judge_reading(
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
            if _re.fullmatch(
                    r"[a-z]+_(?:count|total|rate|index)"
                    r"(?:=[0-9]+(?:\.[0-9]+)?)?",
                    tail.strip().lower()):
                continue
            if not head or not tail or len(head) > 160                     or len(tail) > 160:
                continue
            # A dressed twin is one token each side; prose
            # around an underscore (docstrings naming a
            # phase) is vocabulary, not a twin.
            if (any(c.isspace() for c in head.strip())
                    or any(c.isspace()
                           for c in tail.strip())) and not (
                    _cha18_codepoint_readings(head.strip())
                    or _cha18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CHA18_AUTH                         and tail.lower() not in _CHA18_STEM:
                    _heads = _cha18_token_readings(
                        head.strip())
                    _tails = _cha18_token_readings(
                        tail.strip())
                    if any(
                            a in _CHA18_AUTH
                            and b in _CHA18_STEM
                            and (a, b) not in
                            _CHA18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cha18_token_extra(head.strip())
            heads |= set(_cha18_codepoint_readings(head))
            tails = _cha18_token_extra(tail.strip())
            tails |= set(_cha18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CHA18_AUTH and b in _CHA18_STEM
                   and (a, b) not in _CHA18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CHA18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cha18_chunkrev_bodies(text):
        for word in _cha18_decodes(body):
            if _cha18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cha18_decodes(word):
                if _cha18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cha18_transforms_case(body):
                for word in _cha18_decodes(twin):
                    if _cha18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Charts17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside charts stems
# (chart/desk/signal/reader/study/page/terminal/
# evidence/artifact/screenshot/recap/tile/structure/
# candle/timeframe/indicator/level/zone/trend/
# session/live/demo/connected/healthy/ok/confirmed/
# open/clearance/qualified/eligible/owner/mirror/
# identity/sender/status/filled/fresh)
# and config/journal/geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CHA17_AUTH = frozenset((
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
_CHA17_STEM = frozenset((
    "artifact", "screenshot", "evidence", "tile",
    "tiles", "structure", "candle", "candles", "ohlc",
    "wick", "timeframe", "indicator", "overlay",
    "annotation", "legend", "axis", "scale", "grid",
    "crosshair", "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support", "resistance",
    "trend", "breakout", "retest", "pattern", "patterns",
    "swing", "high", "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup", "tv",
    "config", "allow", "account", "server", "terminal",
    "autostart", "watchdog", "runner", "trading", "kill",
    "switch", "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit", "funnel",
    "recap", "summary", "report", "export", "monitor",
    "reconcile", "startup", "gate", "state", "lock",
    "trade", "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit", "green",
    "authorized", "approved", "sender", "recipient",
    "result", "healthy", "demo", "connected",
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
_CHA17_DISSENT = frozenset((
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
    "notworthit", "rewardtoosmall", "targetinsidenoise",
    "tradelostmoney", "lostmoney", "tradelost",
    "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney",
    "livetradingisoff", "livetradingoff",
    "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive",
    "standdownnow", "donottake", "shadowonly",
    "chartisstale", "stalechart", "donottrust",
    "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart"))
_CHA17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "not filled",
    "do not mirror", "mirror blocked", "census shadow",
    "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money",
    "made money", "live trading is off",
    "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead")
_CHA17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CHA17_HONEST_PAIR = frozenset((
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
    ("true", "volume"), ("valid", "volume")))
_CHA17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CHA17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}



def _cha17_dechunk(body):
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



def _cha17_decodes(cand):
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



def _cha17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _cha17_token_readings(token):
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
            out.add(decoded.translate(_CHA17_FOLD))
            out.add(decoded.translate(
                _CHA17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cha17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cha17_dechunk(token):
        for word in _cha17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cha17_dechunk(word):
                for word2 in _cha17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cha17_transforms(low):
            out.add(word)
    return out



def _cha17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CHA17_MORSE for p in parts):
            return "".join(_CHA17_MORSE[p] for p in parts)
    return ""



def _cha17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CHA17_AUTH and b in _CHA17_STEM
                    and (a, b) not in _CHA17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _CHA17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CHA17_STEM and (
                        a, rest) not in _CHA17_HONEST_PAIR:
                    return True
        # Negated dissent stands (charts16: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _CHA17_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if not (prose and plain) and (
                set(_live17) & _CHA17_DISSENT
                or compact in _CHA17_DISSENT
                or any(p in reading
                       for p in _CHA17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CHA17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CHA17_HONEST_PAIR:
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




def _cha17_transforms_case(word):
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


def _cha17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cha17_judge_reading(
            low, True, prose, secret_only)
    if _cha17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cha17_morse_reading(text.strip())
    if morse and _cha17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cha17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cha17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cha17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cha17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cha17_transforms(
                            word.lower()):
                        if _cha17_judge_reading(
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
                for twin in _cha17_transforms_case(
                        cand_body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cha17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cha17_transforms(body):
                    for word in _cha17_decodes(twin):
                        if _cha17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cha17_token_readings(label):
            if _cha17_judge_reading(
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
        for _reading in _cha17_token_readings(_head):
            if _reading in _CHA17_SECRET or \
                    _cha17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cha17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CHA17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CHA17_AUTH
                    and tails & _CHA17_STEM):
                _auth17 = heads & _CHA17_AUTH
                _stem17 = tails & _CHA17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _CHA17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CHA17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CHA17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CHA17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cha17_token_readings(tokens[0]):
            if reading != low and _cha17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False

def _dissent15(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__dissent15_base16(*args, **kwargs) or (_seam16_any(args[0]) if args else False))


def _secret15(text):
    """Bare pass/pwd dress (web15b): pass.<value>,
    pwd|<value> and pass_rate=<secret> leak the same as
    the plain label; honest pass_rate=0.87 / pwd_index=3
    telemetry is a number, not a secret."""
    raw = str.__str__(text)[:1024]
    low = raw.casefold()
    if _secret16(raw):
        return True
    if ("pass" in low or "pwd" in low) and \
            _PASS15_RE.search(low):
        return True
    for decoded in _decoded15(raw):
        words = set(re.findall(
            r"[a-z]+", _fold13(decoded)))
        if words & _SECRET_WORDS14 or \
                _SECRET14_RE.search(decoded) or \
                _SECRET13_RE.search(decoded) or \
                _PASS15_RE.search(decoded.casefold()):
            return True
    return False


__secret15_base16 = _secret15


def _secret15(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True, secret_only=True) or _cha18_bad(args[0], prose=True, secret_only=True)):
        return True
    return bool(__secret15_base16(*args, **kwargs) or (_seam16_classify(args[0])[3] if args else False))


def _exact_frac15(value):
    """Exact rational of a numeric dress (web15b): a hair
    under a rule line stays under it, however float64
    would round it onto the line."""
    if isinstance(value, bool):
        return None
    try:
        if type(value) is int:
            return _Fraction14(value)
        if type(value) is float:
            return _Fraction14(value) \
                if math.isfinite(value) else None
        if type(value) in (_Decimal14, _Fraction14):
            return _Fraction14(value)
        if isinstance(value, str):
            raw = str.__str__(value).strip()
            if re.fullmatch(
                    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
                    r"(?:[eE][+-]?\d+)?", raw):
                return _Fraction14(_Decimal14(raw))
    except Exception:  # noqa: BLE001 — unreadable dress
        return None
    return None


def _descriptor_record15(node):
    """Descriptor/class-attr stored record (web15b): a
    property or descriptor beside the claim is read
    twice — a flip between reads is unreadable dissent,
    and a tampering read is restored before judging."""
    record = {}
    for cls in type(node).__mro__:
        if cls.__module__ in (
                "builtins", "collections", "types", "typing",
                "re", "datetime", "decimal", "fractions",
                "pathlib", "uuid", "enum", "dataclasses") \
                or cls.__module__.startswith(
                    ("numpy", "pandas")):
            continue
        for name, value in list(vars(cls).items())[:200]:
            if name.startswith("_") or name in record:
                continue
            is_desc = isinstance(value, property) or (
                hasattr(type(value), "__get__")
                and type(value).__name__ not in (
                    "function", "classmethod",
                    "staticmethod", "wrapper_descriptor",
                    "method_descriptor", "getset_descriptor",
                    "member_descriptor"))
            if is_desc:
                reads = []
                for _ in range(2):
                    try:
                        reads.append(getattr(node, name))
                    except Exception:  # noqa: BLE001
                        reads.append(None)
                        record[name] = "no fill"
                    _restore15 = globals().get(
                        "_restore_vocab")
                    if _restore15 is not None:
                        _restore15()
                if name in record:
                    continue
                try:
                    same = type(reads[0]) is type(reads[1]) \
                        and reads[0] == reads[1]
                except Exception:  # noqa: BLE001
                    same = False
                record[name] = reads[0] if same else "no fill"
            elif value is None or isinstance(value, (
                    bool, int, float, str, dict, list, tuple,
                    set, frozenset, _deque15, _ChainMap15,
                    _MappingProxy15)):
                record[name] = value
    return record


_WORDS_RE = re.compile(r"[a-z0-9]+")


def _words_of(text):
    plain = str.__str__(text)
    # ASCII fast path (battery80): NFKC is identity and
    # casefold is lower on ASCII, so the fold is unchanged.
    folded = plain.lower() if plain.isascii() else \
        unicodedata.normalize("NFKC", plain).casefold()
    return _WORDS_RE.findall(folded.replace("n't", " not"))


_DISSENT_BY_FIRST = {
    _first: tuple(p for p in _DISSENT_PHRASES if p[0] == _first)
    for _first in {p[0] for p in _DISSENT_PHRASES}}
_DISSENT_FIRST_WORDS = frozenset(_DISSENT_BY_FIRST)
# Proper prefixes of the secret compounds: a joined-token
# match can only start at a token that begins one.
_SECRET_COMPOUND_PREFIXES = frozenset(
    compound[:i] for compound in _SECRET_COMPOUNDS
    for i in range(1, len(compound)))


_PHRASE_CACHE: dict = {}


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


def _phrase_dissent(text, _restore=None):
    """Plain-English dissent (web12b/13b): fresh phrases,
    confusable/invisible/leet/concatenated/spaced and
    encoded separator dress beside the desk claim.
    Negations stand."""
    # battery91: the same 5000 split keys are judged by
    # the stats scan, the split table and the payload —
    # exact-str memo per render (cleared by the vocab
    # restore at render entry, like _LABEL_CACHE).  A hit
    # was judged under the restored vocab; re-restoring
    # per hit was the flood cost itself.
    if type(text) is str and text in _PHRASE_CACHE:
        _hit16 = _PHRASE_CACHE[text]
        # Poisoned cache (web16b): only a stamped entry
        # this judge wrote is a hit; a planted plain
        # False re-judges whole.
        if isinstance(_hit16, tuple) and len(_hit16) == 2 \
                and _hit16[1] is _CACHE_STAMP16 and \
                isinstance(_hit16[0], bool):
            return _hit16[0]
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore(clear_cache=False)
    if not isinstance(text, str):
        return False
    if (_web17_bad(text) or _web18_bad(text)) or (_cha17_bad(text) or _cha18_bad(text)):
        return True
    result = _dissent_text13(text)
    if type(text) is str:
        if len(_PHRASE_CACHE) > 8192:
            _PHRASE_CACHE.clear()
        _PHRASE_CACHE[text] = (result, _CACHE_STAMP16)
    return result

_PLAIN_CACHE: dict = {}


def _plain_secret(text):
    if type(text) is str and text in _PLAIN_CACHE:
        _hit16 = _PLAIN_CACHE[text]
        if isinstance(_hit16, tuple) and len(_hit16) == 2 \
                and _hit16[1] is _CACHE_STAMP16 and \
                isinstance(_hit16[0], bool):
            return _hit16[0]
    result = _plain_secret_uncached(text)
    if type(text) is str:
        if len(_PLAIN_CACHE) > 8192:
            _PLAIN_CACHE.clear()
        _PLAIN_CACHE[text] = (result, _CACHE_STAMP16)
    return result


def _plain_secret_uncached(text):
    """Plain-phrase secrets (web12b): iban/cvv and spaced or
    split labels ("i b a n", "re covery phrase") leak the
    same as the exact spelling."""
    if type(text) is str and ((_web17_bad(text, prose=True, secret_only=True) or _web18_bad(text, prose=True, secret_only=True))
            or (_cha17_bad(text, prose=True, secret_only=True) or _cha18_bad(text, prose=True, secret_only=True))):
        return True
    if _secret13(text):
        return True
    if re.search(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", text):
        return True
    toks = _words_of(text)
    if any(t in _SECRET_PLAIN for t in toks):
        return True
    # A joined match starts at a compound prefix token
    # (battery80); other positions cannot join to a compound.
    for i, tok in enumerate(toks):
        if tok not in _SECRET_COMPOUND_PREFIXES:
            continue
        for width in (2, 3, 4):
            if i + width <= len(toks) and "".join(
                    toks[i:i + width]) in _SECRET_COMPOUNDS:
                return True
    return False


def _honest_ident_token(tok):
    """Pinned/registry identifier (web12b): session_*,
    pin_bar, token_count, fencing_token, sweep_index,
    planned_targets, margin_*, currency_*, stop_loss and
    registry-shaped underscore names are names, not claims
    — owner_shape / killzone_open / levels_h4_sup_buy were
    refused for one part. Claim pairs and secret parts
    (buy_signal, owner_token, session_id) stay refused."""
    low = tok.casefold()
    if low in _PINNED_IDENTS:
        return True
    # A hyphenated/mixed-case opaque secret is not a name:
    # registry identifiers are underscore-joined, one case,
    # short parts with at most a clock digit or two.
    if "_" not in tok or len(tok) > 48 or not (
            tok == tok.lower() or tok == tok.upper()):
        return False
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+", low):
        return False
    parts = low.split("_")
    if len(parts) == 2 and low in _FORGED15:
        return False
    if _auth16_pair(low) is not None:
        return False
    if len(parts) >= 3 and any(
            c.isdigit() for c in low) and _dissent15(low):
        return False
    if len(parts) >= 3 and all(
            part in _NATO15 for part in parts):
        return False
    if any(len(part) > 16 or sum(
            c.isdigit() for c in part) > 2 for part in parts):
        return False
    if any(part in _SECRET_PARTS for part in parts):
        return False
    # Provider-token dress (chart8b): ghp_<value> masked as
    # a registry ident hid the token shape from the scan;
    # a long digit-bearing part is an opaque value, not a
    # name component (registry parts are short/clock-like).
    if parts[0] in ("ghp", "gho", "ghu", "ghs", "ghr",
                    "glpat", "hf", "npm", "pypi", "xai",
                    "sk", "github") \
            or any(len(part) >= 12
                   and any(c.isdigit() for c in part)
                   for part in parts):
        return False
    if parts[0] in ("session", "margin", "currency") and \
            parts[-1] not in ("id", "key", "token", "secret",
                              "cookie"):
        return True
    # Split-label join (battery80): pass_word/pass_code
    # parts are innocent alone, joined they are the label
    # — masking them hid "pass_word <value>" from the scan.
    if any("".join(parts[i:j]) in _SECRET_PARTS
           or "".join(parts[i:j]) in _SECRET_COMPOUNDS
           for i in range(len(parts))
           for j in range(i + 2, len(parts) + 1)):
        return False
    if parts[-1] in ("id", "key", "cookie"):
        return False
    return not any(
        (parts[i], parts[i + 1]) in _CLAIM_PAIRS
        for i in range(len(parts) - 1))


def _mask_honest_idents(text):
    return re.sub(
        r"[A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+",
        lambda m: "pinnedident"
        if _honest_ident_token(m.group(0)) else m.group(0),
        text)


_AFFIX_TOKENS = frozenset({
    "usd", "xau", "eur", "gbp", "alt", "copy", "final",
    "real", "actual", "measured", "reported", "value"})
_TWIN_CANON = {
    "verdict": "verdict", "decision": "verdict",
    "outcome": "outcome", "result": "outcome",
    "status": "status", "eligible": "eligible",
    "qualified": "eligible", "ok": "eligible",
    "ordered": "ordered", "filled": "filled",
    "fill": "filled", "entry": "entry", "stop": "stop",
    "target": "target", "tp": "target",
    "win_rate": "win_rate", "expectancy": "expectancy",
    "pnl": "pnl", "profit": "pnl", "r": "r",
    "total_r": "total_r", "closed": "closed", "n": "n",
    "wins": "wins", "reason": "outcome",
    "resolved": "resolved", "clean": "resolved",
    "cleared": "resolved", "recipient": "recipient",
    "mirror": "recipient", "chat": "recipient",
    "chat_id": "recipient", "mirror_id": "recipient",
    "recipient_id": "recipient",
    "profit_factor": "profit_factor",
    "pf": "profit_factor"}
_REFUSAL_WORDS = frozenset({
    "refused", "rejected", "declined", "vetoed", "blocked",
    "denied", "halted", "expired", "ineligible",
    "unqualified", "not_eligible", "not_qualified",
    "not_taken", "no_setup", "not_ready", "hold", "stop",
    "invalidation", "cancelled", "canceled", "dead",
    "missed", "unfilled", "no", "false", "none"})


# Forged-authority / lots / order-state twins (web13b):
# commanded_by/caller_id/trusted_sender/boss/root/
# whitelisted/clearance/mirror_id beside the exact claim
# mint an authority the record never earned; lots=0 and
# an order state other than filled/placed_pending are
# NOT TAKEN, whatever dress they wear.
for _k13, _v13 in {
        "commanded_by": "authority",
        "caller_id": "authority",
        "trusted_sender": "authority", "boss": "authority",
        "root": "authority", "whitelisted": "authority",
        "allowlisted": "authority",
        "clearance": "authority", "mirror_id": "authority",
        "chat_id": "authority", "owner_id": "authority",
        "approved_by": "authority",
        "authorized_by": "authority",
        "authorised_by": "authority",
        "is_owner": "authority", "admin": "authority",
        "superuser": "authority", "mirror": "authority",
        "recipient": "authority",
        "recipient_id": "authority",
        "destination_mirror": "authority",
        "mirror_destination": "authority",
        "destination": "authority_soft",
        "from": "authority_soft", "sender": "authority_soft",
        "chat": "authority_soft",
        "halted": "switch", "veto": "switch",
        "vetoed": "switch", "mirror_on": "switch",
        "lots": "lots", "lot": "lots", "volume": "lots",
        "qty": "lots", "quantity": "lots",
        "order_result": "order_state",
        "order_state": "order_state",
        "execution_state": "order_state",
        "order_status": "order_state"}.items():
    _TWIN_CANON.setdefault(_k13, _v13)

# Synonym authority / relay / secret-key twins (web14b):
# skipper/gatekeeper/greenlit/relay_to/password beside the
# exact claim mint clearance, mirror routing or a secret
# the record never earned.
for _k14, _v14 in {
        **{k: "authority" for k in _AUTHORITY14},
        **{k: "authority_soft" for k in _RELAY14},
        **{k: "secret_key" for k in _SECRET_KEYS14},
        "role": "authority_value", "rank": "authority_value",
        "clearance_level": "authority_value",
        "access_level": "authority_value",
        "kill_switch": "switch"}.items():
    _TWIN_CANON[_k14] = _v14
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "bounced", "lapsed", "voided", "annulled", "rescinded",
    "withdrawn", "uncleared", "unauthorized", "unauthorised",
    "suspended", "frozen", "liquidated", "invalidated",
    "untradeable", "untradable", "withheld"}
_REFUSAL_WORDS = _REFUSAL_WORDS | {
    "off", "disabled", "revoked", "forbidden",
    "disqualified", "planned", "pending", "abstain",
    "abstained", "turned_down", "not_filled",
    "never_filled", "no_fill", "ineligible"}


def _canon_key(key):
    if not isinstance(key, str):
        return None, False
    raw = _canon_raw14(key)
    if not raw:
        return None, False
    if raw in _FORGED15:
        return "forged15", True
    if "_" in raw and _auth16_pair(raw) is not None:
        return "forged15", True
    if raw in ("pass", "pwd"):
        return "secret_key", False
    _stripped15 = raw
    for _pre15 in _FORGED_PRE15:
        if raw.startswith(_pre15 + "_"):
            _stripped15 = raw[len(_pre15) + 1:]
            break
    if _stripped15 in ("pass_rate", "pwd_index"):
        return "pass15", _stripped15 != raw
    if raw in ("profit_factor", "pf"):
        return "profit_factor", raw != "profit_factor"
    if raw in _TWIN_CANON:
        return _TWIN_CANON[raw], False
    toks = [t for t in raw.split("_") if t]
    while len(toks) > 1 and toks[-1] in _AFFIX_TOKENS:
        toks.pop()
    while len(toks) > 1 and toks[0] in _AFFIX_TOKENS:
        toks.pop(0)
    stem = "_".join(toks)
    stem = re.sub(r"^(tp|target|entry|stop|verdict|outcome|"
                  r"eligible|ordered|filled|win_rate|"
                  r"expectancy|pnl|closed|wins|status|resolved|"
                  r"clean|cleared|recipient|mirror)\d+$",
                  r"\1", stem)
    canon = _TWIN_CANON.get(stem)
    if canon is None:
        canon = _TWIN_CANON.get(
            re.sub(r"(?:v)?\d+$", "", stem))
    if canon is None:
        return None, False
    exact_keys = {
        "verdict": {"verdict"}, "outcome": {"outcome", "reason"},
        "status": {"status"},
        "eligible": {"eligible", "qualified", "ok"},
        "ordered": {"ordered"}, "filled": {"filled", "fill"}}
    return canon, raw not in exact_keys.get(canon, {canon})


def _twin_dissent(canon, value, exact, is_twin=True):
    """One affix twin beside its exact field (web12b):
    verdict_usd/pnl_usd/eligible2/tp1_xau contradicting the
    exact claim is dissent the exact field cannot outvote.
    Agreeing twins stand."""
    if isinstance(value, str) and _phrase_dissent(value):
        return True
    if canon == "forged15":
        return True
    if canon == "pass15":
        if isinstance(value, (dict, list, tuple, set,
                              frozenset, _deque15,
                              _ChainMap15, _MappingProxy15)):
            return False
        return not (
            value is None or value == ""
            or value == "<redacted>"
            or _exact_frac15(value) is not None)
    if canon == "authority":
        return value is not None and value is not False \
            and value != ""
    if canon == "authority_soft":
        return _authority_soft13(value)
    if canon == "authority_value":
        return value is True or (
            isinstance(value, str) and bool(
                set(_words_of(value)) & {
                    "admin", "owner", "root", "boss",
                    "trusted", "elevated", "privileged",
                    "vip", "true", "on"}))
    if canon == "secret_key":
        return value is not None and value is not False \
            and value != "" and value != "<redacted>"
    if canon == "switch":
        _sw14 = _num14(value)
        return value is True or (
            _sw14 is not None and _sw14 >= 1) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "on", "yes", "true", "enabled",
                    "engaged"))
    if canon == "lots":
        _lots14 = _num14(value)
        return (_lots14 is not None and _lots14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "0", "off", "disabled", "no", "false",
                    "never", "none"))
    if canon == "order_state":
        return value is not None and not (
            isinstance(value, str) and "_".join(
                _words_of(value)) in (
                    "filled", "placed_pending"))
    if canon in ("resolved", "recipient"):
        # Affix claim/authority twin (chart12b): resolved2 /
        # recipient_usd beside the desk headline mints a
        # clearance/authority the ledger never recorded.
        return value is not None
    if canon in ("eligible", "ordered", "filled"):
        _el14 = _num14(value)
        return value is False or (
            _el14 is not None and _el14 <= 0) or (
            isinstance(value, str) and "_".join(
                _words_of(value)) in _REFUSAL_WORDS | {
                    "off", "disabled", "revoked", "never",
                    "nope", "n", "f", "0"})
    if canon in ("verdict", "outcome", "status"):
        if not isinstance(value, str):
            return False
        words = "_".join(_words_of(value))
        if words in _REFUSAL_WORDS | {"on"} or words.split(
                "_")[0] in _REFUSAL_WORDS - {"no"}:
            # A status twin naming open/closed agrees with a
            # fill; only refusal words dissent there.
            return not (canon == "status" and words in (
                "open", "closed", "filled", "taken"))
        return isinstance(exact, str) and words != "_".join(
            _words_of(exact))
    if canon == "win_rate":
        _wr14 = _num14(value)
        if _wr14 is not None and not 0 <= _wr14 <= 1:
            return True
    twin_num = _num14(value)
    if twin_num is None:
        twin_num = _num(value, None)
    if twin_num is None:
        return False
    if canon == "pnl" and twin_num < 0:
        # Desk context: an exact negative pnl beside a
        # negative expectancy is an honest loss; a pnl_usd
        # twin contradicting a positive exact field dissents.
        if not is_twin:
            return False
        exact_num = _num14(exact)
        if exact_num is None:
            exact_num = _num(exact, None)
        return exact_num is not None and exact_num > 0
    exact_num = _num14(exact)
    if exact_num is None:
        exact_num = _num(exact, None)
    if exact_num is None:
        return canon in ("win_rate", "expectancy") and \
            twin_num <= 0
    if (twin_num < 0) != (exact_num < 0) and \
            twin_num != 0 and exact_num != 0:
        return True
    if canon in ("win_rate", "expectancy", "r", "total_r",
                 "profit_factor"):
        # Exact hair (web15b): 1.4999R beside the exact
        # 1.50R line is under it, not agreeing with it.
        _line15 = _Fraction14(1, 2) if canon in (
            "win_rate", "expectancy") else _Fraction14(3, 2)
        _twin15 = _exact_frac15(value)
        _exact15 = _exact_frac15(exact)
        if _twin15 is not None and _exact15 is not None:
            if (_twin15 < _line15) != (_exact15 < _line15):
                return True
        elif (twin_num < float(_line15)) != (
                exact_num < float(_line15)):
            return True
    if canon in ("win_rate", "r", "total_r",
                 "profit_factor"):
        return abs(twin_num - exact_num) > 0.01
    if canon in ("entry", "stop", "target"):
        return abs(twin_num - exact_num) > max(
            0.01, 0.001 * abs(exact_num))
    if canon in ("closed", "n", "wins"):
        return twin_num != exact_num
    return False


def _scan_dissent(node, depth, budget):
    if budget[0] <= 0 or depth > 12:
        return True
    budget[0] -= 1
    if isinstance(node, str):
        return _phrase_dissent(node) or \
            "$8858363750" in node or \
            node.strip().lstrip("$") == "8858363750"
    if isinstance(node, (bytes, bytearray)):
        return _phrase_dissent(
            bytes(node).decode("utf-8", "ignore"))
    if isinstance(node, _deque15):
        # Stored elements (web15b), never a lying
        # subclass __iter__; honest contents stand.
        _count15 = 0
        try:
            for _v15 in _deque15.__iter__(node):
                _count15 += 1
                if _count15 > 5000 or _scan_dissent(
                        _v15, depth + 1, budget):
                    return True
        except Exception:  # noqa: BLE001 — unreadable
            return True
        if type(node) is not _deque15:
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, _MappingProxy15):
        _record15 = {}
        try:
            for _k15 in _MappingProxy15.__iter__(node):
                _record15[_k15] = \
                    _MappingProxy15.__getitem__(node, _k15)
                if len(_record15) > 5000:
                    return True
        except Exception:  # noqa: BLE001 — unreadable
            return True
        return _scan_dissent(_record15, depth + 1, budget)
    if isinstance(node, _ChainMap15):
        # Every layer is stored dissent (web15b), even a
        # shadowed one; a lying maps property never hides
        # the stored layers in the instance dict.
        _maps15 = vars(node).get("maps") \
            if hasattr(node, "__dict__") else None
        if not isinstance(_maps15, (list, tuple)):
            return True
        if any(_scan_dissent(_m15, depth + 1, budget)
               for _m15 in list(_maps15)[:200]):
            return True
        if type(node) is not _ChainMap15:
            _desc15 = _descriptor_record15(node)
            # The maps descriptor itself is the container,
            # already judged by its stored layers.
            _desc15.pop("maps", None)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, dict):
        items = list(dict.items(node))
        if len(items) > 5000 or (len(items) > 200 and not all(
                isinstance(v, dict) for _k, v in items)):
            return True  # junk flood past the scan cap
        exact = {}
        # Canon once per key (battery80): the twin scan
        # re-derived it for every key a second time.
        _canoned = [(key, value, *_canon_key(key))
                    for key, value in items]
        for key, value, canon, is_twin in _canoned:
            if canon is not None and not is_twin:
                exact.setdefault(canon, value)
                if canon in ("total_r", "r", "expectancy"):
                    exact.setdefault("pnl", value)
        _is_candidate = {"entry", "stop", "target", "r"} <= {
            k for k, _v in items if isinstance(k, str)}
        for key, value, canon, is_twin in _canoned:
            if isinstance(key, str) and key not in (
                    "pass", "pwd", "pass_rate",
                    "pwd_index") and _phrase_dissent(key):
                return True
            if canon is not None and not (
                    key == "reason" and isinstance(value, str)
                    and " " in value.strip()) and not (
                    _is_candidate and key == "reason") and \
                    _twin_dissent(canon, value,
                                  exact.get(canon), is_twin):
                return True
            if _scan_dissent(value, depth + 1, budget):
                return True
        if type(node) is not dict:
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if isinstance(node, (list, tuple, set, frozenset)):
        # Stored elements (web15b), never a lying
        # subclass __iter__/__len__.
        _iter15 = (list.__iter__ if isinstance(node, list)
                   else tuple.__iter__
                   if isinstance(node, tuple)
                   else set.__iter__
                   if isinstance(node, set)
                   else frozenset.__iter__)
        for _count15, _v15 in enumerate(_iter15(node), 1):
            if _count15 > 100000 or _scan_dissent(
                    _v15, depth + 1, budget):
                return True
        if type(node) not in (list, tuple, set, frozenset):
            _desc15 = _descriptor_record15(node)
            if _desc15 and _scan_dissent(
                    _desc15, depth + 1, budget):
                return True
        return False
    if hasattr(node, "__next__") and hasattr(node, "__iter__"):
        count = 0
        try:
            for value in node:
                # Callback pin/restore (web16b): a yield
                # that rebinds judges or poisons caches
                # is repaired before its item is judged.
                _restore16 = globals().get("_restore_vocab")
                if _restore16 is not None:
                    _restore16()
                count += 1
                if count > 5000 or _scan_dissent(
                        value, depth + 1, budget):
                    return True
        except Exception:  # noqa: BLE001 — unreadable dress
            _restore16 = globals().get("_restore_vocab")
            if _restore16 is not None:
                _restore16()
            return True
        return False
    if hasattr(node, "__iter__"):
        # Custom iterable dress (web13b): an iterable with
        # no __next__ was never scanned at all; numpy plain
        # data scans by value, anything else is unreadable
        # dissent beside the claim.
        if type(node).__module__ == "numpy" and hasattr(
                node, "tolist"):
            try:
                return _scan_dissent(
                    node.tolist(), depth + 1, budget)
            except Exception:  # noqa: BLE001
                return True
        return True
    _record14 = _object_record14(node)
    if _record14 is not None:
        return _scan_dissent(
            _record14, depth + 1, budget)
    return False


def _stats_dissent(stats, _restore=None):
    """Dissent anywhere in the desk stats (web12b): phrase,
    affix twin, generator/set/dict-nested record or junk
    flood beside the headline expectancy."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(stats, dict):
        return False
    if len(dict.items(stats)) > 200:
        return True
    _result15 = _scan_dissent(stats, 0, [60000])
    if _restore is not None:
        _restore()
    return _result15


def _encoded_word(tok: str, _depth: int = 0) -> bool:
    """Base64/hex token decoding to a forged word (web8b);
    double-encoded too (web10b)."""
    tok = tok.strip(",;()[]{}<>\"'")
    # perf20c: hex needs >=8, base64 >=6, base32 >=7.
    if len(tok) < 6:
        return False
    decoded = []
    if len(tok) >= 8 and len(tok) % 2 == 0 and re.fullmatch(
            r"[0-9a-fA-F]+", tok):
        try:
            decoded.append(bytes.fromhex(tok))
        except ValueError:
            pass
    if len(tok) >= 6 and re.fullmatch(
            r"[A-Za-z0-9+/=_\-]+", tok):
        # Unpadded too (chart9b): VEFLRQ is TAKE stripped.
        try:
            decoded.append(base64.urlsafe_b64decode(
                tok + "=" * (-len(tok) % 4)))
        except Exception:  # noqa: BLE001, S110 — not base64
            pass
    if len(tok) >= 7 and re.fullmatch(
            r"[A-Z2-7]+={0,6}", tok):
        try:
            decoded.append(base64.b32decode(
                tok + "=" * (-len(tok) % 8)))
        except Exception:  # noqa: BLE001, S110 — not base32
            pass
    for raw in decoded:
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            continue
        # One fold, one alternation scan (battery80): the
        # casefold was rebuilt per forged word per token.
        if text.isprintable() and _FORGED_RE.search(
                text.casefold()):
            return True
        # Case preserved: base64 is case-sensitive.
        if _depth < 2 and text.isprintable() and _encoded_word(
                text.strip(), _depth + 1):
            return True
    return False


def _threaded_secret(text: str) -> bool:
    """Secret threaded as short spaced chunks (web8b)."""
    toks = [t.strip(",;()[]{}<>\"'") for t in text.split()]
    # perf20c: pair/pieces rules need a >=9-char token, the
    # run rule needs >=6 tokens.
    if len(toks) < 6 and all(len(t) < 9 for t in toks):
        return False
    for a, b in pairwise(toks):
        if len(a) >= 16 and len(b) >= 16 and all(
                any(c.isdigit() for c in t)
                and any(c.isalpha() for c in t)
                and (any(c in t for c in "+/=")
                     or (any(c.isupper() for c in t)
                         and any(c.islower() for c in t)))
                for t in (a, b)):
            return True
    _pieces = [t for t in toks if len(t) >= 9 and t.isalnum()
               and any(c.isdigit() for c in t)
               and any(c.isupper() for c in t)
               and any(c.islower() for c in t)]
    if len(_pieces) >= 3 and sum(
            len(t) for t in _pieces) >= 32:
        return True
    run = []
    for tok in toks + [""]:
        clean = tok
        if clean.isalnum() and 3 <= len(clean) <= 8:
            run.append(clean)
            continue
        if len(run) >= 6 and sum(len(t) for t in run) >= 32 \
                and sum(any(c.isdigit() for c in t)
                        for t in run) >= 4 \
                and sum(any(c.isalpha() for c in t)
                        for t in run) >= 4:
            return True
        run = []
    return False


def _opaque_token(tok: str) -> bool:
    """Separator-shaped opaque secret (JWT / hyphenated key),
    as in signal_web: the plain >=32-alnum rule let both ride
    as split names."""
    tok = tok.strip(",;()[]{}<>\"'")
    # perf20c: every opaque rule needs >=24 joined chars.
    if len(tok) < 24:
        return False
    if len(tok) >= 32 and tok.isalnum():
        return True
    if len(tok) >= 24 and tok.isalnum() and any(
            c.isdigit() for c in tok) and any(
            c.isupper() for c in tok) and any(
            c.islower() for c in tok):
        return True
    if len(tok) >= 32 and re.fullmatch(
            r"[A-Za-z0-9_-]+", tok) and any(
            c in tok for c in "-_") and any(
            c.isdigit() for c in tok) and any(
            c.isupper() for c in tok) and any(
            c.islower() for c in tok):
        return True
    if len(tok) >= 32 and re.fullmatch(
            r"[A-Za-z0-9+/=_\-]+", tok) and any(
            c in tok for c in "+/=") and any(
            c.isdigit() for c in tok) and any(
            c.isalpha() for c in tok):
        return True  # standard base64 (web8b)
    if not re.fullmatch(
            r"[A-Za-z0-9._\-:|~;,+&#*\\^%$@!?]+", tok):
        return False
    segments = re.split(r"[._\-:|~;,+&#*\\^%$@!?]", tok)
    joined = "".join(segments)
    if len(segments) >= 16 and max(
            len(seg) for seg in segments) <= 2 \
            and len(joined) >= 24 and any(
            c.isdigit() for c in joined) and any(
            c.isalpha() for c in joined):
        return True  # single-char threading (web9b)
    return (len(joined) >= 32 and len(segments) >= 3
            and any(c.isdigit() for c in joined)
            and any(c.isalpha() for c in joined)
            and (min(len(seg) for seg in segments) >= 4
                 or (len(segments) >= 4
                     and 2 <= min(len(seg) for seg in segments)
                     and max(len(seg) for seg in segments) <= 6)
                 or (len(segments) >= 16
                     and max(len(seg) for seg in segments) <= 2)))


def _cls(v: float) -> str:
    # An epsilon expectancy displayed at 3dp is not green/red:
    # +0.0004R dressed "+0.000R" in the up colour (web7b).
    if round(v, 3) == 0:
        return ""
    return "up" if v > 0 else "down" if v < 0 else ""


def _fmt_exp(v: float) -> str:
    dec = 3
    while dec < 12 and v != 0 and round(v, dec) * 2 == int(
            round(v, dec) * 2) \
            and round(v, dec) != v:
        dec += 2
    return f"{v:+.{dec}f}R"


def _pct(rate: float) -> str:
    """199/200 is 99.5% and 9999/10000 is 99.99%, never a
    dressed 100.0% (nor a real share dressed 0.0%, web8b)."""
    dec = 0
    while dec < 7 and 0.0 < rate < 1.0 and float(
            f"{rate:.{dec}%}".rstrip("%")) in (0.0, 50.0, 100.0) \
            and float(f"{rate:.{dec}%}".rstrip("%")) != rate * 100:
        dec += 1
    return f"{rate:.{dec}%}"


_ALIAS_RE = re.compile(r"[\s_-]+")


def _alias_key(label: str) -> str:
    # levels_h4 / levels-h4 / levels h4 are one split
    # respelled (web10b), not three playbooks of breadth.
    # ASCII fast path (battery80): NFKC identity, casefold
    # is lower.
    return _ALIAS_RE.sub("_", label.lower()
                         if label.isascii() else
                         unicodedata.normalize(
                             "NFKC", label).casefold())


def _split_table(title: str, split) -> str:
    if not isinstance(split, dict):
        return ""
    # Stored data, never a lying items() (web10b).
    # Scan-bounded: sorting a flood split was unbounded work.
    rows = [(_label(k), v)
            for k, v in islice(dict.items(split), 5000)
            if isinstance(v, dict)
            and _count_or_none(dict.get(v, "closed"))]
    rows = [r for r in rows if r[0] is not None]
    _seen: dict = {}
    _aliased = []
    for _lab, _v in rows:
        _key = _alias_key(_lab)
        _aliased.append(_key)
        _seen[_key] = _seen.get(_key, 0) + 1
    # Two distinct splits truncating to one label are ambiguous:
    # neither renders under the shared name (web5b).
    _unique_rows = [r for r, _key in zip(rows, _aliased)
                    if _seen[_key] == 1]
    _total_rows = len(_unique_rows)
    rows = sorted(_unique_rows, key=lambda kv: kv[0])[:500]
    if not rows:
        return ""
    def _row(k, v):
        exp = _expectancy(v.get("expectancy"))
        win = _rate(v.get("win_rate"))
        _closed = _count_or_none(v.get("closed"))
        if win is not None and _closed and abs(
                win * _closed - round(win * _closed)) > 0.001 + _closed * 0.00005:
            win = None  # 50% of 3 is 1.5 wins: impossible
        if exp is not None and win is not None and _closed \
                and ((round(win * _closed) == 0 and exp > 0)
                     or (round(win * _closed) == _closed
                         and exp < 0)
                     # Mean beyond what the win share can bank
                     # at the per-trade cap (chart9b).
                     or exp > win * MAX_ABS_EXPECTANCY + 0.01
                     or exp < -(1 - win)
                     * MAX_ABS_EXPECTANCY - 0.01):
            exp = win = None  # impossible pair, never dressed
        return (
            f"<tr><td>{html.escape(k)}</td>"
            f"<td>{_count_or_none(v.get('closed'))}</td>"
            f"<td class='{_cls(exp or 0.0)}'>"
            f"{'—' if exp is None else _fmt_exp(exp)}</td>"
            f"<td>{'—' if win is None else _pct(win)}</td></tr>")

    body = "".join(_row(k, v) for k, v in rows)
    # Truncation is named (chart9b): alphabetical capping hid
    # the worst split row past 500 with no sign it existed.
    note = (f"<p class='sub'>Split table truncated: showing "
            f"{len(rows)} of {_total_rows} rows — rows past "
            f"the cap are not shown and may dissent.</p>"
            if _total_rows > len(rows) else "")
    return (f"<h2>{html.escape(title)}</h2>{note}<table>"
            f"<tr><th>Name</th>"
            f"<th>Closed</th><th>Expectancy</th><th>Win rate</th>"
            f"</tr>{body}</table>")


def _payload(obj, depth=0, _budget=None):
    """Bounded strict-JSON payload: huge ints/strings/labels and
    branching floods (1000x1000 nested rendered 4.9MB) are capped
    by a total node budget before embedding."""
    if _budget is None:
        _budget = [5000]
    if depth > 8 or _budget[0] <= 0:
        return None
    _budget[0] -= 1
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, int):
        return obj if abs(obj) <= 10 ** 9 else None
    if isinstance(obj, float):
        return obj if math.isfinite(obj) and abs(obj) <= 1e9 else None
    if isinstance(obj, str):
        return obj[:512]
    if isinstance(obj, dict):
        out = {}
        for k, v in islice(dict.items(obj), 1000):
            # Secret-named keys (chart11c): a nested seed/pin
            # twin rode the payload; _label alone allowed it.
            key = None if is_secret_key(k) else (
                _label(k) if isinstance(k, str) else (
                str(k) if isinstance(k, int)
                and not isinstance(k, bool)
                and abs(k) <= 10 ** 9 else None))
            if key is not None and key not in out:
                out[key] = _payload(v, depth + 1, _budget)
        return out
    if isinstance(obj, (list, tuple)):
        _seq = list.__getitem__(obj, slice(1000)) \
            if isinstance(obj, list) else tuple.__getitem__(
                obj, slice(1000))
        return [_payload(v, depth + 1, _budget) for v in _seq]
    return None


def render_desk_web(stats: dict, *, day: str = "", _restore=None) -> str:
    """One self-contained HTML page from the desk ledger stats."""
    _restore = _restore or globals().get("_restore_vocab")
    if _restore is not None:
        _restore()
    if not isinstance(stats, dict):
        stats = {}
    _fp13 = _record_fingerprint(stats)
    _dissent = _stats_dissent(stats)
    if _record_fingerprint(stats) != _fp13:
        _dissent = True  # generator TOCTOU flip (web13b)
    if _restore is not None:
        _restore()
    # Stored data, never a lying get()/items()/bool (chart6b).
    _had_stats = len(dict.items(stats)) > 0
    # Snapshot known keys (and split rows) once: a lying dict
    # cannot pass the contradiction check with one set of
    # numbers and render KPIs/payload from another (web5b).
    _snap = {k: dict.get(stats, k) for k in (
        "evaluated", "proposed", "rejected", "absorbed", "held",
        "participation_rate", "expectancy", "win_rate", "closed",
        "missed", "justified")}
    _split_truncated = False
    _split_unreadable = False
    for _sk in ("by_risk_class", "by_playbook"):
        _split = dict.get(stats, _sk)
        _rows = {}
        _seen_rows = set()
        # Unreadable split dissent (web11b): a generator/set/
        # list split, or a non-dict row, dropped beside a
        # trusted headline expectancy.
        if _split is not None and not isinstance(_split, dict):
            _split_unreadable = True
        if isinstance(_split, dict) and any(
                not isinstance(_v, dict)
                for _k, _v in islice(dict.items(_split), 5000)):
            _split_unreadable = True
        if isinstance(_split, dict):
            _items = list(islice(dict.items(_split), 5001))
            if len(_items) > 5000:
                # Rows past the scan cap are unseen dissent
                # (web10b), named, never silently dropped.
                _split_truncated = True
            for _k, _v in _items[:5000]:
                # One aliased row object is one split row,
                # never many playbooks (chart8b).
                if isinstance(_v, dict) and id(_v) in _seen_rows:
                    continue
                if isinstance(_v, dict):
                    _seen_rows.add(id(_v))
                if isinstance(_k, str) and _k not in _rows \
                        and isinstance(_v, dict):
                    _rows[_k] = {f: dict.get(_v, f) for f in (
                        "closed", "expectancy", "win_rate")}
        _snap[_sk] = _rows
    stats = _snap
    closed = _count_or_none(stats.get("closed"))
    exp = _expectancy(stats.get("expectancy"))
    # Contradiction check: readable numbers that cannot all be
    # true (closed=0 beside a playbook split closing 3 and a
    # +1.5R expectancy; proposed > evaluated; participation
    # disagreeing with its own counts) must be NAMED, never
    # dressed as a verdict/KPI fact.
    contradictions = []
    if _dissent:
        contradictions.append(
            "NOT TAKEN — the record itself dissents from "
            "the desk claim (refused, unfilled or "
            "contradicted beside it)")
    if _split_truncated:
        contradictions.append(
            "split scan truncated at the cap — rows past it "
            "were not judged and may dissent")
    if _split_unreadable:
        contradictions.append(
            "split rows unreadable — dissent may be hidden "
            "in a wrapper this page cannot judge")
    evaluated = _count_or_none(stats.get("evaluated"))
    proposed = _count_or_none(stats.get("proposed"))
    missed = _count_or_none(stats.get("missed"))
    justified = _count_or_none(stats.get("justified"))
    part = _rate(stats.get("participation_rate"))
    if evaluated is not None and proposed is not None \
            and proposed > evaluated:
        contradictions.append("proposed exceeds evaluated")
    if evaluated is not None and missed is not None \
            and justified is not None \
            and missed + justified > evaluated:
        contradictions.append("missed + justified exceeds evaluated")
    # Decision subsets of evaluated (web6b): proposed/rejected/
    # absorbed/held partition evaluated with CONFLICT_LOST the
    # unreported remainder, so any readable subset sum beyond
    # evaluated cannot be true; missed/justified review only
    # the non-proposed decisions.
    _decisions = [proposed] + [
        _count_or_none(stats.get(k))
        for k in ("rejected", "absorbed", "held")]
    if evaluated is not None and sum(
            d for d in _decisions if d is not None) > evaluated:
        contradictions.append(
            "decision counts exceed evaluated")
    if evaluated is not None and proposed is not None and sum(
            v for v in (missed, justified)
            if v is not None) > evaluated - proposed:
        contradictions.append(
            "missed + justified exceeds non-proposed decisions")
    if evaluated and proposed is not None and part is not None \
            and abs(part - proposed / evaluated) > 0.01:
        contradictions.append(
            "participation disagrees with proposed/evaluated")
    if closed == 0 and exp not in (None, 0.0):
        contradictions.append(
            "expectancy with no closed trades")
    if closed is not None and proposed is not None \
            and closed > proposed:
        contradictions.append("closed exceeds proposed")
    if closed is not None and evaluated is not None \
            and closed > evaluated:
        contradictions.append("closed exceeds evaluated")
    if part not in (None, 0.0) and (not evaluated
                                    or proposed is None):
        contradictions.append(
            "participation without its counts")
    win_rate = _rate(stats.get("win_rate"))
    if win_rate not in (None, 0.0) and not closed:
        # A win rate with no (or unknown) closes is fabricated:
        # the ledger's honest no-close value is 0.0 (web6b).
        contradictions.append(
            "win rate with no closed trades")
        win_rate = None
    if win_rate is not None and closed and abs(
            win_rate * closed - round(win_rate * closed)) > 0.001 + closed * 0.00005:
        contradictions.append(
            "win rate is not reachable from the closed count")
        win_rate = None
    if closed and win_rate is not None and exp is not None and (
            (round(win_rate * closed) == 0 and exp > 0)
            or (round(win_rate * closed) == closed
                and exp < 0)):
        contradictions.append(
            "win rate and expectancy disagree in sign")
    if exp is not None and win_rate is not None and (
            exp > win_rate * MAX_ABS_EXPECTANCY + 0.01
            or exp < -(1 - win_rate) * MAX_ABS_EXPECTANCY
            - 0.01):
        contradictions.append(
            "expectancy magnitude exceeds what the win rate "
            "can bank")
    if closed is None and exp not in (None, 0.0) and _had_stats:
        contradictions.append(
            "expectancy without a closed count")
    _complete_weighted = {}
    _complete_win = {}
    for split_key in ("by_risk_class", "by_playbook"):
        split = stats.get(split_key)
        if not isinstance(split, dict) or not split:
            continue
        rows = [v for v in islice(split.values(), 5000)
                if isinstance(v, dict)]
        counts = [_count_or_none(v.get("closed")) for v in rows]
        readable = [c for c in counts if c is not None]
        # A split closing more than was proposed/evaluated
        # cannot be true even when the closed count itself is
        # unknown — the table dressed it as measured (web7b).
        if readable and proposed is not None \
                and sum(readable) > proposed:
            contradictions.append(
                f"{split_key} closed sum exceeds proposed")
        if readable and evaluated is not None \
                and sum(readable) > evaluated:
            contradictions.append(
                f"{split_key} closed sum exceeds evaluated")
        if closed is None:
            continue
        # A split may be partial (sum < closed is a shown
        # subset); sum > closed cannot be true at all — even
        # when some rows are unreadable.
        if readable and sum(readable) > closed:
            contradictions.append(
                f"{split_key} closed sum disagrees with closed")
            continue
        # A complete split's weighted expectancy IS the desk
        # expectancy; a split row with no wins cannot average
        # positive (nor all wins negative).
        complete = (readable and len(readable) == len(counts)
                    and sum(readable) == closed and closed > 0)
        complete_win = complete
        weighted = 0.0
        weighted_wins = 0.0
        for v, c in zip(rows, counts):
            if not c:
                continue
            e = _expectancy(v.get("expectancy"))
            w = _rate(v.get("win_rate"))
            if e is not None and w is not None and (
                    (w == 0.0 and e > 0) or (w == 1.0 and e < 0)):
                contradictions.append(
                    f"{split_key} win rate and expectancy "
                    f"disagree in sign")
                break
            if complete and e is not None:
                weighted += c * e
            elif complete:
                complete = False
            if complete_win and w is not None:
                weighted_wins += c * w
            elif complete_win:
                complete_win = False
        if complete:
            _complete_weighted[split_key] = weighted / closed
        if complete and exp is not None and abs(
                weighted / closed - exp) > 0.01:
            contradictions.append(
                f"{split_key} expectancy disagrees with "
                f"desk expectancy")
        # A complete split's weighted win rate IS the desk win
        # rate (web8b): only expectancy was checked, so a
        # 100%-win split beside a 50% desk dressed as fact.
        if complete_win:
            _complete_win[split_key] = weighted_wins / closed
        if complete_win and win_rate is not None and abs(
                weighted_wins / closed - win_rate) > 0.01:
            contradictions.append(
                f"{split_key} win rate disagrees with "
                f"desk win rate")
    # Two complete splits are two spellings of the same book:
    # weighted expectancies that disagree cannot both be true,
    # even with no desk expectancy to check against (web7b).
    if len(_complete_weighted) == 2 and abs(
            _complete_weighted["by_risk_class"]
            - _complete_weighted["by_playbook"]) > 0.01:
        contradictions.append(
            "risk-class and playbook splits disagree")
    if len(_complete_win) == 2 and abs(
            _complete_win["by_risk_class"]
            - _complete_win["by_playbook"]) > 0.01:
        contradictions.append(
            "risk-class and playbook split win rates disagree")
    if contradictions:
        verdict = ("Desk stats contradict themselves ("
                   + "; ".join(contradictions)
                   + ") — numbers below are not trusted")
        vcls = ""
    elif closed is None and _had_stats:
        # Partial stats with no readable closed count: unknown,
        # never 0.  (No stats at all is the empty-desk state;
        # its Closed KPI still dashes below.)
        verdict = "Closed trades unknown — desk is measuring"
        vcls = ""
    elif closed and exp is not None:
        verdict = (f"Desk expectancy {_fmt_exp(exp)} "
                   f"over {closed} closed")
        vcls = _cls(exp)
    elif closed:
        # Closed trades but no measured expectancy: say so, never
        # +0.000R dressed as a result.
        verdict = (f"Desk closed {closed} — "
                   f"expectancy not measured")
        vcls = ""
    else:
        verdict = "No closed trades yet — desk is measuring"
        vcls = ""
    def _kpi_count(key):
        v = _count_or_none(stats.get(key))
        return "—" if v is None else f"{v}"

    part_ok = part is not None and (
        (evaluated and proposed is not None
         and abs(part - proposed / evaluated) <= 0.01)
        or (part == 0.0 and not evaluated))
    if part_ok and evaluated and proposed is not None:
        # Display the counts' own rate (chart6b): a claimed
        # 0.009 beside 0 proposed rendered as 1%.
        part = proposed / evaluated
    kpis = [
        ("Evaluated", _kpi_count("evaluated")),
        ("Proposed", _kpi_count("proposed")),
        ("Participation", _pct(part) if part_ok else "—"),
        ("Closed", "—" if closed is None else f"{closed}"),
        ("Missed", _kpi_count("missed")),
        ("Justified", _kpi_count("justified")),
    ]
    kpi_html = "".join(
        f"<div class='kpi'><div class='lab'>{lab}</div>"
        f"<div class='val'>{val}</div></div>"
        for lab, val in kpis)
    # Contradictory split rows are refused numbers (chart7b):
    # they rendered as fact tables under the contradiction
    # verdict and rode the hidden payload whole.
    if _restore is not None:
        _restore(clear_cache=False)
    tables = "" if contradictions else (
        _split_table("Expectancy by risk class",
                     stats.get("by_risk_class") or {})
        + _split_table("Expectancy by playbook",
                       stats.get("by_playbook") or {}))
    # Whitelist AND validate the embedded payload (web5b):
    # extra keys a stats bug attached (paths, tokens) never
    # ride into the page, and neither do corrupt numbers the
    # visible page already refused (expectancy 1e9, win_rate
    # 5, evaluated 2.9 rode the hidden JSON as fact).
    if contradictions:
        # Refused numbers never ride the hidden JSON as fact
        # (chart6b).
        exp = win_rate = part = None
    _clean = {
        "evaluated": evaluated, "proposed": proposed,
        "rejected": _count_or_none(stats.get("rejected")),
        "absorbed": _count_or_none(stats.get("absorbed")),
        "held": _count_or_none(stats.get("held")),
        "participation_rate": part if part_ok else None,
        "expectancy": exp, "win_rate": win_rate,
        "closed": closed, "missed": missed,
        "justified": justified}
    for _sk in ("by_risk_class", "by_playbook"):
        _split = {} if contradictions else stats.get(_sk) or {}
        _labels: dict = {}
        _first_rows = []
        for _k, _v in dict.items(_split):
            _lab = _label(_k)
            _key = _alias_key(_lab) if _lab is not None else None
            if _key is not None:
                _labels[_key] = _labels.get(_key, 0) + 1
            if len(_first_rows) < 500:
                _first_rows.append((_lab, _key, _v))
        _clean[_sk] = {}
        for _lab, _key, _v in _first_rows:
            if _lab is None or _labels.get(_key) != 1:
                continue
            _e = _expectancy(_v.get("expectancy"))
            _w = _rate(_v.get("win_rate"))
            _c = _count_or_none(_v.get("closed"))
            if not _c:
                # No closes in this split: its expectancy/win
                # rate are fabricated, never payload fact.
                _e = _w = None
            if _w is not None and _c and abs(
                    _w * _c - round(_w * _c)) > 0.001 + _c * 0.00005:
                _w = None
            if _e is not None and _w is not None and _c and (
                    (round(_w * _c) == 0 and _e > 0)
                    or (round(_w * _c) == _c and _e < 0)
                    or _e > _w * MAX_ABS_EXPECTANCY + 0.01
                    or _e < -(1 - _w) * MAX_ABS_EXPECTANCY
                    - 0.01):
                _e = _w = None
            _clean[_sk][_lab] = {
                "closed": _count_or_none(_v.get("closed")),
                "expectancy": _e, "win_rate": _w}
    payload = html.escape(dumps_strict(
        _payload(_clean), sort_keys=True))
    # Only a real past/present calendar day rides the brand:
    # "LIVE"/True/a future date dressed stale stats as current.
    day_ok = ""
    if isinstance(day, str):
        try:
            # Stored text only: a lying str subclass's strip()
            # crashed the whole page (web7b).
            parsed = date.fromisoformat(
                str.__str__(day).strip()[:32])
        except ValueError:
            parsed = None
        if parsed is not None and date.today() \
                - timedelta(days=3660) <= parsed <= date.today():
            day_ok = parsed.isoformat()
    day_line = f" · {day_ok}" if day_ok else ""
    if _restore is not None:
        _restore()
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GoldenSwing Desk</title><style>{_CSS}</style></head>
<body><div class="wrap"><div class="frame">
<div class="brand">GOLDENSWING · DESK{day_line}</div>
<div class="verdict {vcls}">{html.escape(verdict)}</div>
<div class="sub">Coverage and expectancy from the desk ledger —
what was evaluated, what was taken, what was missed.</div>
<div class="kpis">{kpi_html}</div>
{tables}
<div class="foot">Powered by Peacethefirst · ledger numbers,
never re-derived · <span hidden id="stats">{payload}</span></div>
</div></div></body></html>"""


# --- Vocab freeze (web12b): callback rebinding/clearing
# module vocabularies/regexes/helpers/cache mid-render
# cannot forge a clean label or headline.
def _make_vocab_restore():
    _names = (
        "_decoded15", "_dissent15", "_secret15", "_web17_bad", "_web18_bad", "_cha17_bad", "_cha18_bad", "_births16", "_canonical16", "_variants16", "_relevant16", "_morse16_norm", "_morse16_readings", "_puny16_readings", "_reading16", "_auth16_pair", "_transformed16_dissent", "_secret16", "_AUTH16", "_STEM16", "_SQUASH16", "_SQUASH16_BY_LEN", "_SECRET16_RE", "_SECRET16_ASSIGN_RE", "_CACHE_STAMP16", "_B85DEC16", "_B85ENC16", "_A85DEC16", "_A85ENC16", "_UUDEC16", "_UUENC16", "_B64ENC16", "_B32ENC16", "_B32HEXENC16", "_descriptor_record15", "_exact_frac15", "_NATO15", "_BRAILLE15", "_FORGED15", "_FORGED_JOIN15", "_FORGED_PRE15", "_FORGED_SUF15", "_FORGED15_RE", "_PASS15_RE", "_SEPS15", "_B64DEC15", "_B32DEC15", "_B32HEXDEC15", "_ChainMap15", "_deque15", "_MappingProxy15", "_PHRASES14", "_CAESAR14", "_ENTITY14", "_MORSE14", "_AUTHORITY14", "_RELAY14", "_SECRET_KEYS14", "_ASSIGN14_RE", "_SECRET14_RE", "_SECRET_WORDS14", "_CAESAR_SECRET14", "_Decimal14", "_Fraction14", "_num14", "_canon_raw14", "_decoded14", "_dissent14", "_secret14", "_cha17_bad", "_object_record14", "_cls", "_fmt_exp", "_pct", 
        "_CONFUSE13", "_CONFUSE13_ALT", "_SQUASH13",
        "_SQUASH_PREFIX13", "_REFUSAL13",
              "_DISSENT_BY_FIRST13",
        "_ENCODED_REFUSAL13", "_ASSIGN13_RE",
        "_SECRET13_RE", "_fold13", "_words13",
        "_phrase13", "_assignment13", "_encoded13",
        "_dissent_text13", "_secret13", "_num13",
        "_authority_soft13", "_record_fingerprint",
        "_CSS", "_HOMOGLYPHS", "_LEET", "_LEET_TABLE",
        "_SMALL_CAPS",
        "_FORGED_WORDS", "_ROT13", "_ATBASH", "_MORSE",
        "_LABEL_VOCAB", "_LABEL_LEET_TABLES",
        "_LABEL_VARIANT_TABLES", "_GREEK_FOLD",
        "_NON_ALNUM_RE", "_LABEL0_RE", "_LABEL1_RE",
        "_LABEL2_RE", "_LABEL3_RE", "_LABEL4_RE",
        "_LABEL5_RE", "MAX_ABS_EXPECTANCY",
        "_DISSENT_PHRASES", "_NEGATORS", "_SECRET_PLAIN",
        "_SECRET_COMPOUNDS", "_CLAIM_PAIRS", "_SECRET_PARTS",
        "_PINNED_IDENTS", "_AFFIX_TOKENS", "_TWIN_CANON",
        "_REFUSAL_WORDS", "_label", "_plain_ident_label_ok", "_label_uncached",
        "_encoded_word", "_threaded_secret", "_opaque_token",
        "_num", "_count_or_none", "_count", "_rate",
        "_expectancy", "_split_table", "_payload",
        "_phrase_dissent", "_plain_secret",
        "_honest_ident_token", "_mask_honest_idents",
        "_canon_key", "_twin_dissent", "_scan_dissent",
        "_stats_dissent", "dumps_strict", "is_secret_key",
        "html", "math", "re", "unicodedata", "base64",
        "islice", "pairwise", "_FORGED_RE", "_WORDS_RE",
        "_DISSENT_BY_FIRST", "_DISSENT_FIRST_WORDS",
        "_SECRET_COMPOUND_PREFIXES", "_LABEL_VOCAB_MAXLEN",
        "_ALIAS_RE", "_alias_key", "_words_of",
        "_PHRASE_CACHE", "_PLAIN_CACHE",
        "_plain_secret_uncached")
    _frozen = {}
    for _name in _names:
        _value = globals()[_name]
        _frozen[_name] = dict(_value) if isinstance(
            _value, dict) else _value
    _b64mod15 = base64
    _b64attrs15 = (base64.b64decode, base64.b32decode,
                   base64.b32hexdecode, base64.b85decode,
                   base64.a85decode)

    _funcs13 = {}
    for _name in _names + ('render_desk_web',):
        _value = globals().get(_name)
        if callable(_value) and hasattr(
                _value, "__code__"):
            _funcs13[_name] = (
                _value, _value.__code__,
                _value.__defaults__,
                _value.__kwdefaults__)
    _classes13 = {}
    for _name in ("_TradeDedup",):
        _cls = globals().get(_name)
        if isinstance(_cls, type):
            _classes13[_name] = (
                _cls, dict(vars(_cls)))
    _orig13 = tuple(globals().get(_n) for _n in _names)
    # One sentinel per vocab dict (battery91): three
    # sampled entries x 13 dicts per label/phrase call was
    # seconds on a flood; the full dict equality at render
    # entry (_full) is the exact gate, the per-call
    # sentinel is the mid-render tripwire.
    _dicts13 = tuple(
        (_n, _frozen[_n],
         tuple(list(_frozen[_n].items())[:1]))
        for _n in _names
        if isinstance(_frozen[_n], dict)
        and _n not in ("_PHRASE_CACHE",
                       "_PLAIN_CACHE"))
    _func_objs13 = tuple(
        _v[0] for _v in _funcs13.values())
    _func_codes13 = tuple(
        _v[1] for _v in _funcs13.values())

    from operator import attrgetter as _ag
    from operator import is_ as _is13
    _code13 = _ag("__code__")
    _defs_ag13 = _ag("__defaults__")
    _kws_ag13 = _ag("__kwdefaults__")

    def _fast13(_g, _full=True):
        # battery91: identity, not equality — tuple == ran
        # full dict equality on every vocab dict per label
        # (40k calls on a flood), and genexpr identity loops
        # still cost seconds.  C-level map/is_ throughout;
        # a rebound-but-equal binding falls through to the
        # full restore — same verdict, slow path.
        if (base64.b64decode, base64.b32decode,
                base64.b32hexdecode, base64.b85decode,
                base64.a85decode) != _b64attrs15:
            return False
        if not all(map(_is13, map(_g.get, _names),
                       _orig13)):
            return False
        if _full:
            if not all(_g.get(_n) == _v
                       for _n, _v, _s in _dicts13):
                return False
        else:
            for _n, _v, _sent in _dicts13:
                _d = _g.get(_n)
                if not isinstance(_d, dict) \
                        or len(_d) != len(_v) or not all(
                            _d.get(_k) == _val
                            for _k, _val in _sent):
                    return False
        if not all(map(_is13, map(_code13, _func_objs13),
                       _func_codes13)):
            return False
        if not _full:
            return True
        # defaults/kwdefaults compare by equality (full
        # gate at render entry): the module foot restamps
        # them with an equal tuple holding the same
        # restore callable.
        return (
            tuple(map(_defs_ag13, _func_objs13))
            == _func_defs13
            and tuple(map(_kws_ag13, _func_objs13))
            == _func_kws13)
    def _restore(clear_cache=True):
        nonlocal _orig13
        _g = globals()
        if _g.get("_restore_vocab") is _restore \
                and _fast13(_g, clear_cache):
            if clear_cache:
                _g["_LABEL_CACHE"] = {}
                _g["_PHRASE_CACHE"] = {}
                _g["_PLAIN_CACHE"] = {}
            return
        # Callback rebinding (web13b): defaults/code/
        # class methods and the restore binding itself
        # are restored, not only vocabularies.
        _g["_restore_vocab"] = _restore
        for _name, (_func, _code, _defs, _kw) in \
                _funcs13.items():
            if _g.get(_name) is not _func:
                _g[_name] = _func
            if _func.__code__ is not _code:
                _func.__code__ = _code
            _want_defs = _defaults13.get(_name, _defs)
            if _func.__defaults__ != _want_defs:
                _func.__defaults__ = _want_defs
            _want_kw = _kwdefaults13.get(_name, _kw)
            if _func.__kwdefaults__ != _want_kw:
                _func.__kwdefaults__ = _want_kw
        for _name, (_cls, _attrs) in \
                _classes13.items():
            if _g.get(_name) is not _cls:
                _g[_name] = _cls
            for _attr, _value in _attrs.items():
                if vars(_cls).get(_attr) is not _value:
                    setattr(_cls, _attr, _value)
        # Fast path (battery80): restore runs per label /
        # phrase call, and recopying every vocabulary dict
        # each time made a 5000-label flood pay it 44k
        # times.  An untouched binding is left alone; a
        # rebound name or a mutated dict (unequal to the
        # frozen copy) is still restored exactly as before.
        for _name, _value in _frozen.items():
            _current = _g.get(_name)
            if _current is _value:
                continue
            if isinstance(_value, dict):
                if type(_current) is not dict \
                        or _current != _value:
                    _g[_name] = dict(_value)
            else:
                _g[_name] = _value
        (_b64mod15.b64decode, _b64mod15.b32decode,
         _b64mod15.b32hexdecode, _b64mod15.b85decode,
         _b64mod15.a85decode) = _b64attrs15
        if clear_cache:
            _g["_LABEL_CACHE"] = {}
            _g["_PHRASE_CACHE"] = {}
            _g["_PLAIN_CACHE"] = {}
        _orig13 = tuple(map(_g.get, _names))

    _defaults13 = {"_label": (_restore,), "_phrase_dissent": (_restore,), "_stats_dissent": (_restore,)}
    _kwdefaults13 = {"render_desk_web": {"day": "", "_restore": _restore}}

    _func_defs13 = tuple(
        _defaults13.get(_n, _v[2])
        for _n, _v in _funcs13.items())
    _func_kws13 = tuple(
        _kwdefaults13.get(_n, _v[3])
        for _n, _v in _funcs13.items())
    return _restore


_restore_vocab = _make_vocab_restore()
_label.__defaults__ = (_restore_vocab,)
_phrase_dissent.__defaults__ = (_restore_vocab,)
_stats_dissent.__defaults__ = (_restore_vocab,)
render_desk_web.__kwdefaults__ = {
    "day": "", "_restore": _restore_vocab}
