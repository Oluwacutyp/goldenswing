"""PaperExecutor — a simulated broker driven by bars.

Orders placed now fill at the NEXT bar's open, adjusted by half the
round-trip spread cost (the other half is charged on exit) — the same
$0.45/oz cost model as the backtest harness.  Open positions are
managed by the shared Phase-2 :class:`ExitStepper` (buffered
structural stop, partial bank at the first pool, trail after +1.5R,
72-bar time stop), so a paper trade lives and dies by exactly the
rules the backtest validated.

Every close is reported through the ``on_close`` callback as a
:class:`CloseRecord` (and returned from :meth:`advance` as events) —
that is the feed the trade journal and the risk guards consume.
Nothing here pretends to be a real fill: it is a simulation, labelled
as one everywhere it surfaces.
"""
from __future__ import annotations

import math
import re
import time as _time
import unicodedata
from dataclasses import dataclass
from dataclasses import fields as _dc_fields
from datetime import datetime

from ..backtest.harness import COST_PER_OZ, ExitConfig
from . import manager as _manager14
from .executor import (
    AccountState,
    Executor,
    OrderRequest,
    OrderResult,
    Position,
    _finite_positive,
    validate_order_request,
)
from .manager import (
    ExitEvent,
    ExitStepper,
    TrackedPosition,
    _affix_base,
    _bar_key,
    _clean_targets,
    _close_reason,
    _container_dissent,
    _direction,
    _fin,
    _integral,
    _pos_fin,
    _variant_canons14,
)
from .risk import SymbolSpec, gold_spec


@dataclass
class CloseRecord:
    ticket: int
    alert_id: str
    symbol: str
    direction: int
    entry_price: float
    exit_price: float           # final tranche's exit price
    reason: str                 # stop | trail | timeout | manual
    pnl_money: float            # total, incl. banked partials
    r_net: float                # pnl / initial money at risk
    hold_bars: int              # exit bar - signal bar (backtest parity)
    partial_taken: bool = False
    wicked_inv: bool = False


@dataclass
class _Meta:
    alert_id: str = ""
    magic: int = 0
    open_time: object = None
    banked_pnl: float = 0.0
    initial_risk_money: float = 0.0
    final_reason: str = ""


def _ticket(value) -> int | None:
    """Integral positive ticket or None (True used to hit ticket 1)."""
    out = _integral(value)
    return out if out is not None and out > 0 else None


_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    "\u0585": "o", "\u1d21": "w", "\u0280": "r",
    "\u03c1": "p", "\u03c4": "t", "\u03ba": "k",
    "\u03b9": "i", "\u0131": "i", "\u043f": "n",
    "\u0433": "r", "\u0501": "d", "\u04c0": "l",
    "\u0578": "n", "\u0561": "a", "\u057d": "u",
    "\u0251": "a", "\u0261": "g", "\u1d0f": "o",
    "\u1d1b": "t", "\u1d0b": "k", "\u0274": "n",
    "\u1d18": "p", "\u1d04": "c", "\u1d07": "e",
}


def _alert_identity(value) -> str:
    """Candidate identity canonicalized (exec7c): case /
    fullwidth / homoglyph / zero-width / word-joiner /
    combining respellings of one alert_id queued a second
    exposure past the duplicate guard."""
    if not isinstance(value, str):
        return ""
    decomposed = unicodedata.normalize(
        "NFKD", str.__str__(value))
    # Leet in word position (exec10c): "a1ert" is "alert"
    # in costume and queued a second exposure.
    _leet = {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"}
    _folded = []
    for _i, _c in enumerate(decomposed):
        if _c in _leet:
            _prev = decomposed[_i - 1] if _i else ""
            _nxt = decomposed[_i + 1] \
                if _i + 1 < len(decomposed) else ""
            if (_prev.isalpha() and not _nxt.isdigit()) or \
                    (_nxt.isalpha() and not (
                        _prev.isalpha() or _prev.isdigit())):
                _c = _leet[_c]
        _folded.append(_c)
    decomposed = "".join(_folded)
    kept = []
    for c in decomposed:
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        c = _CONFUSABLES.get(c, c)
        # Size7c: separator respellings ("a_1" / "a 1" for
        # "a-1") are one candidate, never a second exposure.
        kept.append("-" if c.isspace() or c == "_" else c)
    parts = []
    for part in "".join(kept).casefold().split("-"):
        if not part:
            continue
        # "a1.0" is the integral-float respelling of "a1".
        if part.endswith(".0") and part[:-2].isalnum():
            part = part[:-2]
        parts.append(part)
    # i/l are one glyph in identity costume (exec10c).
    return "-".join(parts).replace("i", "l")



_SECRET_KEY_NORMS = frozenset(
    _bar_key(w) for w in (
        "password", "passwd", "passphrase", "pwd", "secret",
        "token", "apikey", "privatekey", "private", "cookie",
        "credential", "credentials", "session", "authorization",
        "seedphrase", "mnemonic", "auth", "pin", "pincode",
        "otp", "cvv", "cvc", "iban", "seed", "recoverycode",
        "recoveryphrase", "passcode", "accesscode", "authcode",
        "verificationcode", "securitycode", "cardnumber",
        "accountnumber", "routingnumber", "sortcode",
        "logincode", "walletseed", "onetimecode", "twofactor",
        "2fa"))
_SECRET_HONEST = frozenset(_bar_key(w) for w in (
    "sweepindex", "pinbar", "tokencount", "secretary",
    "author", "authority", "privateer", "fencingtoken"))
_SECRET_HONEST_PREFIX = tuple(_bar_key(w) for w in (
    "sessionopen", "sessionhigh", "sessionlow", "sessionclose",
    "sessionname", "sessionopening", "sessionrange", "pinbar"))
_SECRET_SUFFIX = tuple(_bar_key(w) for w in (
    "token", "secret", "password", "passwd", "passphrase",
    "apikey", "privatekey", "cookie", "credential",
    "credentials", "authorization", "secretkey", "pincode",
    "passcode", "accesscode", "authcode", "verificationcode",
    "securitycode", "logincode", "recoverycode",
    "recoveryphrase", "otp", "cvv", "iban", "walletseed",
    "seedphrase"))
_SECRET_PREFIX = tuple(_bar_key(w) for w in (
    "secretkey", "secretphrase", "sessionid", "sessioncookie",
    "sessiontoken", "sessionkey", "authorization",
    "privatekey", "privatephrase", "seedphrase",
    "recoverycode", "recoveryphrase"))


def _is_secret_key(value) -> bool:
    """Secret key synonyms (exec11c/12c): pwd / pin / otp /
    recovery_code rode imported banked legs into export;
    honest session_*/pin_bar/sweep_index stand."""
    if not isinstance(value, str):
        return False
    norm = _bar_key(value)
    if norm.endswith("s") and len(norm) > 3:
        norm = norm[:-1]
    if norm in _SECRET_HONEST or norm.startswith(
            _SECRET_HONEST_PREFIX):
        return False
    # Affix/value twin (exec13c): password_usd /
    # password_value rode imported legs into export.
    norm = _affix_base(norm)
    if norm in _SECRET_HONEST:
        return False
    if norm in _SECRET_KEY_NORMS or norm.endswith(
            _SECRET_SUFFIX) or norm.startswith(_SECRET_PREFIX):
        return True
    # Encoded twin (exec14c): a base85/ascii85 "password"
    # key rode imported legs into export.  Honest
    # identifiers (token_count, fencing_token, registry
    # names) have no variants and stand.
    from .mt5_config import _variant_strings14
    for variant in _variant_strings14(value):
        vnorm = _affix_base(_bar_key(variant))
        if vnorm.endswith("s") and len(vnorm) > 3:
            vnorm = vnorm[:-1]
        if vnorm not in _SECRET_HONEST and (
                vnorm in _SECRET_KEY_NORMS
                or vnorm.endswith(_SECRET_SUFFIX)
                or vnorm.startswith(_SECRET_PREFIX)):
            return True
    return False


# Plain-English secret dress (exec12c): "the password for the
# account is X" / "pass code is X" / "card number X" leaked;
# honest session_open/pin_bar labels stand (no separator
# after the secret noun).
_SECRET_TEXT_RE = re.compile(
    r"(?i)\bauthorization\s*[:=]\s*(?:basic|bearer)(?:\s+token)?\s+\S+|[\"']?[\w-]*?(?:p[a4]ssw[o0]rd|passwd|passphrase|pass[\s_-]?code|pwd|secret(?:[\s_-]?(?:key|phrase))?|token|api[\s_-]?key|private[\s_-]?(?:key|phrase)|credentials?|cookie(?:\s+value)?|session(?:[\s_-]?(?:id|cookie|token|key))?|authorization|pin(?:[\s_-]?code)?|otp|cvv|cvc|iban|seed(?:[\s_-]?phrase)?|recovery[\s_-]?(?:phrase|code)|one[\s_-]?time[\s_-]?code|verification[\s_-]?code|security[\s_-]?code|access[\s_-]?code|auth[\s_-]?code|login[\s_-]?(?:code|details)|card[\s_-]?number|(?:bank[\s_-]?)?account[\s_-]?number|routing[\s_-]?number|sort[\s_-]?code|two[\s_-]?factor(?:[\s_-]?code)?|2fa(?:[\s_-]?code)?|wallet[\s_-]?seed)(?:\s+for\s+(?:the\s+)?[\w-]+)?[\"']?\s*(?:[:=]|\bis\b|\bare\b|\bwas\b|\bwere\b|\bvalue\b\s*(?:[:=]|\bis\b)?|-)\s*[\"']?[^\s\"']+|\b(?:password|passwd|pwd|passcode|card[\s_-]?number|iban|sort[\s_-]?code|wallet[\s_-]?seed|two[\s_-]?factor[\s_-]?code)\s+[^\s\"']+|\b(?:pin|otp|cvv|cvc)\s+(?=[^\s\"']*\d)[^\s\"']+|\b(?:bearer|basic)(?:\s+token)?\s+\S+"
    r"|(\w[\w+.-]*://[^\s/:@]+:)[^\s/@]+(@)")


def _fold_secret_text(text: str) -> str:
    """Invisible/confusable label dress folded (exec13c):
    pass\u202eword / password<tag>= / passw\u0585rd leaked
    past the ASCII label regex.  Format/combining chars are
    dropped; a confusable folds only beside ASCII letters,
    so honest foreign words stand."""
    kept = []
    for i, c in enumerate(text):
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        flanked = (prev.isascii() and prev.isalpha()) or \
            (nxt.isascii() and nxt.isalpha())
        if c in _CONFUSABLES and flanked:
            c = _CONFUSABLES[c]
        # Unknown non-ASCII letter inside an ASCII label
        # is dress (exec14c), never prose.
        if flanked and not c.isascii() and c.isalpha():
            continue
        kept.append(c)
    return "".join(kept)


_SECRET_PHRASE_RE = re.compile(
    r"(?i)\b(password|passwd|passphrase|pass[ _-]?code|"
    r"secret(?:[ _-](?:phrase|key))?|seed[ _-]phrase|"
    r"recovery[ _-]phrase|private[ _-](?:key|phrase)|"
    r"mnemonic(?:[ _-]phrase)?|access[ _-]code|"
    r"auth[ _-]code|credentials?|token|api[ _-]?key|"
    r"otp[ _-]code|cvv|cvc|iban|card[ _-]number|"
    r"sort[ _-]code|wallet[ _-]seed)"
    r"\s*(?:\((?:base32|base64|rot13|reversed|hex|encoded)\)"
    r"|\[(?:base32|base64|rot13|reversed|hex|encoded)\])?"
    r"\s*(?:is|are|was|were|[:=])\s*[^.;\n]+")


def _scrub_secret_text(value):
    _restore_pin14()
    if not isinstance(value, str):
        return value
    text = _fold_secret_text(str.__str__(value))
    # Twin/encoded/bare/fresh dress (exec14c): enclosed,
    # entity/percent/QP/base85 labels, bare JWT/AWS/IBAN
    # shapes and fresh phrases leaked past the label regex.
    from .mt5_config import _redact_encoded_label13
    text = _redact_encoded_label13(text)
    # Phrase tail (exec13c): a multi-word / split / quoted /
    # parenthetically-dressed secret leaked its tail past the
    # single-token label regex.
    text = _SECRET_PHRASE_RE.sub(r"\1 is <redacted>", text)
    return _SECRET_TEXT_RE.sub(
        lambda m: (m.group(1) + "<redacted>" + m.group(2))
        if m.group(1) else "<redacted>", text)


def _clean_label(value, limit=255):
    """Bounded plain label, secret shapes scrubbed."""
    if not isinstance(value, str):
        return ""
    return _scrub_secret_text(str.__str__(value))[:limit]


_GOLD_SYMBOL_RE = re.compile(
    r"XAUUSD([A-Za-z]|[._-][A-Za-z0-9]{1,3})?")


def _is_gold_symbol(value) -> bool:
    """Broker gold spelling (modes8b): XAUUSD / XAUUSDm /
    XAUUSD.r are one asset; xauusd / XAU_USD / XAUUSDXYZ are
    respellings, never the traded instrument."""
    return isinstance(value, str) and bool(
        _GOLD_SYMBOL_RE.fullmatch(str.__str__(value)))


def _is_book_symbol(spec_name, value) -> bool:
    """This paper book trades exactly its spec instrument
    (modes8b): a foreign symbol filled at the gold bar and
    journaled foreign P&L, while the gold broker suffix
    XAUUSDm filled but never marked equity (last_close is
    keyed by the spec name).  Gold spellings are one book;
    any other spec trades its exact name only."""
    if _is_gold_symbol(spec_name):
        return _is_gold_symbol(value)
    return isinstance(spec_name, str) and isinstance(value, str) \
        and str.__str__(value) == str.__str__(spec_name)


def _open_time(value):
    """Plain bounded open-time label (modes8b): a junk bar
    time object rode into Position/export verbatim."""
    if isinstance(value, str):
        plain = str.__str__(value)
        return plain if len(plain) <= 64 and all(
            c.isprintable() for c in plain) else None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        plain = int.__int__(value)
        return plain if abs(plain) <= 2 ** 63 else None
    if isinstance(value, float):
        plain = float.__float__(value)
        return plain if math.isfinite(plain) else None
    iso = getattr(value, "isoformat", None)
    if callable(iso):
        try:
            text = iso()
        except Exception:  # noqa: BLE001 - junk label absent
            return None
        return _open_time(text) if isinstance(text, str) else None
    return None


def _bar_time_key(value) -> float | None:
    """Comparable bar-time key (modes8b): the live loops
    advance the paper book at a CONSTANT positional index
    (t = len(closed)-1 on a trimmed buffer) with increasing
    bar timestamps — index alone cannot tell the next bar
    from a replay there.  Junk/future labels carry no key."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        key = _fin(value)
    elif isinstance(value, datetime):
        try:
            # Evil tzinfo (exec13c): utcoffset raising crashed
            # advance; flipping offsets priced one bar at two
            # instants.  Offset must be stable and real.
            if value.tzinfo is not None:
                off1 = value.utcoffset()
                off2 = value.utcoffset()
                if off1 is None or off1 != off2 or abs(
                        off1.total_seconds()) > 14 * 3600:
                    return None
            key = float(value.timestamp())
        except Exception:  # noqa: BLE001 - junk stamp absent
            return None
    elif isinstance(value, str):
        text = str.__str__(value).strip()
        if not text or len(text) > 64:
            return None
        try:
            key = float(datetime.fromisoformat(
                text.replace("Z", "+00:00")).timestamp())
        except (OverflowError, OSError, ValueError):
            return None
    else:
        return None
    if key is None or not math.isfinite(key) \
            or key > _time.time() + 2 * 86400.0:
        return None     # future stamp never poisons the cursor
    return key


def _on_spec_grid(spec, volume) -> bool:
    """Volume on the spec's broker grid inside its envelope
    (size7c): an off-grid / below-minimum / above-maximum paper
    volume booked a position no broker could hold, and its
    partial legs banked dust off every grid.  A junk spec grid
    refuses — no assumed grid mints lots."""
    vol = _pos_fin(volume)
    vmin = _pos_fin(getattr(spec, "volume_min", None))
    vmax = _pos_fin(getattr(spec, "volume_max", None))
    step = _pos_fin(getattr(spec, "volume_step", None))
    if vol is None or vmin is None or vmax is None \
            or step is None or not 0.001 <= vmin <= vmax <= 100.0 \
            or not 0.001 <= step <= 1.0 \
            or not vmin - 1e-12 <= vol <= vmax + 1e-12:
        return False
    q = round(vol / step)
    # Decimal hair (exec13c): 0.0100000001 booked off-grid
    # lots inside the old 1e-9 absolute tolerance; float
    # sums sit within ~1e-12 relative of the grid.
    return q >= 1 and abs(q * step - vol) <= max(
        1e-12, vol * 1e-12)


def _snapshot_request(request) -> OrderRequest | None:
    """The validated shape, captured once (exec7c TOCTOU):
    a request subclass whose volume property claimed 0.01
    while __dict__ stored 100 validated at 0.01 and booked
    100 lots through the __dict__ copy.  Every field is read
    exactly once into a plain OrderRequest; that snapshot is
    what gets validated, margined and booked."""
    try:
        def _field(name, default=None):
            return getattr(request, name, default)

        def _num_or_raw(name):
            raw = _field(name)
            num = _pos_fin(raw)
            return num if num is not None else raw

        targets_raw = _field("targets")
        if isinstance(targets_raw, list):
            targets = list(list.__iter__(targets_raw))[:64]
        elif isinstance(targets_raw, tuple):
            targets = list(tuple.__iter__(targets_raw))[:64]
        elif targets_raw is None or targets_raw == []:
            targets = []
        else:
            # Dying generator / foreign container (exec9b):
            # silently dropping targets booked a different
            # trade than the one requested.  Sentinel refuses
            # in validation, named.
            targets = [None]
        symbol = _field("symbol")
        alert = _field("alert_id", "")
        comment = _field("comment", "")
        kind = _field("order_kind", "market")
        direction_raw = _field("direction")
        return OrderRequest(
            symbol=str.__str__(symbol)
            if isinstance(symbol, str) else symbol,
            direction=_direction(direction_raw)
            if _direction(direction_raw) is not None
            else direction_raw,
            volume=_num_or_raw("volume"),
            stop_loss=_num_or_raw("stop_loss"),
            entry_ref=_fin(_field("entry_ref", 0.0)) or 0.0,
            take_profit=_pos_fin(_field("take_profit")),
            targets=[_pos_fin(t) if _pos_fin(t) is not None else t
                     for t in targets],
            atr=_fin(_field("atr", 0.0)) or 0.0,
            risk_money=_fin(_field("risk_money", 0.0)) or 0.0,
            alert_id=str.__str__(alert)
            if isinstance(alert, str) else "",
            bar_index=_integral(_field("bar_index", 0)) or 0,
            magic=_integral(_field("magic", 0)) or 0,
            comment=str.__str__(comment)
            if isinstance(comment, str) else "",
            order_kind=str.__str__(kind)
            if isinstance(kind, str) else "market",
            order_price=_fin(_field("order_price", 0.0)) or 0.0,
            is_scalp=_field("is_scalp", False) is True)
    except Exception:  # noqa: BLE001 - unreadable request shape
        return None


# Respelled-form memo (battery92): the bar pump judged
# the same key set bar after bar, re-canonicalizing the
# known fields and re-deriving every extra key's encoded
# variants per bar (batch18 stall in run_bars).  Forms
# are a pure function of the key spelling, so memoize
# them per key; the twin verdict is still computed
# against the known set asked about, every call.
# Bounded: a key flood clears the memo (honest key sets
# re-warm in one bar) and over-long keys are judged
# direct, never stored.
_RESPELL_MEMO: dict = {}
_RESPELL_MEMO_CAP = 2048
_RESPELL_MEMO_MAX_KEY = 128


def _respell_forms(value) -> tuple:
    """(canon, affix canon, variant canons or None) for
    one key spelling; variants fill lazily on demand."""
    if not isinstance(value, str):
        return "", "", ()
    key = str.__str__(value)
    if len(key) > _RESPELL_MEMO_MAX_KEY:
        canon = _bar_key(key)
        return canon, _affix_base(canon), None
    forms = _RESPELL_MEMO.get(key)
    if forms is None:
        canon = _bar_key(key)
        forms = (canon, _affix_base(canon), None)
        if len(_RESPELL_MEMO) >= _RESPELL_MEMO_CAP:
            _RESPELL_MEMO.clear()
        _RESPELL_MEMO[key] = forms
    return forms


def _respell_variants(value) -> tuple:
    canon, affix, variants = _respell_forms(value)
    if variants is not None:
        return variants
    variants = _variant_canons14(value)
    if isinstance(value, str):
        key = str.__str__(value)
        if len(key) <= _RESPELL_MEMO_MAX_KEY:
            if len(_RESPELL_MEMO) >= _RESPELL_MEMO_CAP \
                    and key not in _RESPELL_MEMO:
                _RESPELL_MEMO.clear()
            _RESPELL_MEMO[key] = (canon, affix, variants)
    return variants


def _field_canon(value) -> str:
    """Canonical field spelling for import twins (exec10c):
    a respelled duplicate (balanc3 / v0lume) beside the exact
    field made the restored state ambiguous."""
    return _respell_forms(value)[0]


def _has_respelled_twin(raw: dict, known) -> bool:
    if isinstance(known, (tuple, list, set, frozenset)):
        # No string key outside the known set is no twin,
        # whatever the canons say — the honest bar shape
        # never pays for canonicalizing the known fields.
        extras = [k for k in list(dict.keys(raw))
                  if isinstance(k, str) and k not in known]
        if not extras:
            return False
    else:
        extras = None
    canon = {_field_canon(k) for k in known}
    # Encoded twin (exec14c): a base85 "open"/"entry_price"
    # beside the exact field filled/restored on ambiguous
    # truth.  Honest extra keys have no variants.
    keys = extras if extras is not None \
        else list(dict.keys(raw))
    return any(isinstance(k, str) and k not in known
               and (_field_canon(k) in canon
                    or any(variant in canon
                           for variant in
                           _respell_variants(k)))
               for k in keys)


def _valid_bar(bar, book_symbol=None) -> tuple[int, float, float, float, float] | None:
    """(index, open, high, low, close) for a sane bar, else None.

    A corrupt bar is ABSENT (exec3 audit): a NaN bar used to fill
    at NaN and poison the balance forever, a crossed/negative/inf
    bar filled at fabricated prices, a missing key / string open /
    NaN index raised mid-pump after earlier fills had booked.
    """
    _restore_pin14()
    if not isinstance(bar, dict):
        return None
    # Respelled duplicate fields / foreign symbol (exec10c):
    # {"open": 4000, "0pen": 10} filled at the exact spelling
    # while the twin said foreign, a EURUSD bar filled the
    # gold book, and respelled time/volume/index evaded the
    # replay and corrupt-volume reads.  Protective-only.
    if len(dict.keys(bar)) > 512:
        return None     # key flood hides twins (exec11c)
    if _has_respelled_twin(bar, (
            "index", "time", "open", "high", "low", "close",
            "volume", "symbol")):
        return None
    # Nested wrapper dissent (exec12c): meta/details/quote/
    # data naming another open/low beside the exact bar
    # filled on ambiguous truth.  Protective-only; honest
    # scalar facts (sweep_index/session_*/pin_bar) stand.
    _price_keys = ("open", "hlgh", "low", "close", "bld",
                   "ask", "prlce", "last", "o", "h", "l", "c")
    _twins = []
    for _k, _v in list(dict.items(bar))[:512]:
        _canon = _respell_forms(_k)[1]
        # Container/generator dissent (exec13c): list/set/
        # generator wrappers and deeper nests filled beside
        # the exact bar.
        if _container_dissent(_v, _price_keys):
            return None
        if _canon in ("ohlc", "quote", "prlces") and isinstance(
                _v, (list, tuple, set, frozenset)):
            return None
        if _canon in _price_keys and _k not in (
                "open", "high", "low", "close"):
            _twins.append((_canon, _v))
        elif _k not in ("open", "high", "low", "close"):
            # Encoded price twin (exec14c).
            for _variant in _respell_variants(_k):
                if _variant in _price_keys:
                    _twins.append((_variant, _v))
                    break
    if dict.get(bar, "time") is not None:
        # Future/junk bar stamp (exec11c): a bar dated a day
        # ahead filled now and poisoned the replay cursor so
        # the real next bar read as a replay.  Server-tz skew
        # is hours, never a day; an unreadable stamp is a
        # corrupt bar, not a timeless one.
        _tkey = _bar_time_key(dict.get(bar, "time"))
        if _tkey is None or _tkey > _time.time() + 6 * 3600.0:
            return None
    if "symbol" in bar and not _is_book_symbol(
            book_symbol or "XAUUSD", dict.get(bar, "symbol")):
        return None
    idx = _integral(dict.get(bar, "index"))
    o, h, l, c = (_pos_fin(dict.get(bar, k))
                  for k in ("open", "high", "low", "close"))
    # Exec6c coherence: open/close outside [low, high] or
    # outside the price envelope filled/closed at fabricated
    # prices (open=200 on a 90-110 bar filled at 200) while
    # the stepper refused the same bar — the pump and the
    # manager must read one bar truth.  A negative index is
    # not a bar either.
    if idx is None or idx < 0 or None in (o, h, l, c) or h < l \
            or not l <= o <= h or not l <= c <= h \
            or max(o, h, l, c) > 1e7 or min(o, h, l, c) < 1e-4:
        return None
    # Affix/single-letter/synonym twin (exec13c): open_usd /
    # o / bid naming another market filled; an agreeing twin
    # (bid inside the bar) stands.
    _exact = {"open": o, "o": o, "hlgh": h, "h": h,
              "low": l, "l": l, "close": c, "c": c}
    for _canon, _v in _twins:
        _num = _pos_fin(_v)
        if _canon in _exact:
            if _num is None or _num != _exact[_canon]:
                return None
        elif _num is None or not l <= _num <= h:
            return None
    if "volume" in bar:
        # A present-but-corrupt volume (modes8b: NaN/-1/1.5/
        # "10") is a corrupt bar, absent for fills/banks and
        # protective-only for stops, like a corrupt price.
        # Zero volume is a real quiet bar.
        vol = _fin(dict.get(bar, "volume"))
        if vol is None or not 0.0 <= vol <= 1e15 \
                or vol != int(vol):
            return None
    return idx, o, h, l, c


class PaperExecutor(Executor):
    #: Standing book a junk constructor balance reads as.  The
    #: Exness subclass overrides it with its own $12 book — a
    #: junk balance there must never resurrect as $10,000.
    _standing_balance = 10_000.0
    _standing_spread_cost = COST_PER_OZ

    def __init__(self, spec: SymbolSpec | None = None, *,
                 balance: float = 10_000.0,
                 spread_cost: float = COST_PER_OZ,
                 exits: ExitConfig | None = None,
                 on_close=None, on_fill=None):
        self._spec = spec if isinstance(spec, SymbolSpec) else gold_spec()
        # Junk constructor money/spread reads as the standing
        # default, never NaN equity or a fabricated edge (a
        # negative spread paid the trader to enter).
        bal = _fin(balance)
        # A finite zero/negative balance is a REAL blown book
        # (stop-out floored it, import_state preserves it) —
        # never resurrect it as a funded default: place_order
        # refuses it as blown.  Only junk/nonfinite or a
        # magnitude-corrupt positive balance (nobody funded
        # 1e15) reads as the standing default.
        standing = _fin(getattr(type(self), "_standing_balance",
                                None))
        if standing is None or not 0.0 < standing <= 1e12:
            standing = 10_000.0
        self._balance = bal if bal is not None \
            and bal <= 1e12 else standing
        spread = _fin(spread_cost)
        if spread is None or spread > 100.0:
            # A $1e9/oz spread filled longs at 1e9 and shorts
            # below zero; corrupt cost reads as the standing one.
            spread = COST_PER_OZ
        self._half_spread = max(spread, 0.0) / 2.0
        self._stepper = ExitStepper(exits)
        self.on_close = on_close      # callable(CloseRecord) | None
        self.on_fill = on_fill        # callable(Position) | None
        self._next_ticket = 1
        self._pending_orders: list[tuple[int, OrderRequest]] = []
        self._pending_closes: list[tuple[int, float | None]] = []
        self._tracked: dict[int, TrackedPosition] = {}
        self._meta: dict[int, _Meta] = {}
        self._last_close: dict[str, float] = {}
        self.closed: list[CloseRecord] = []
        self._callback_errors: list[Exception] = []
        # Last bar index actually pumped (modes8b): a
        # redelivered/regressing bar is protective-only.
        self._last_bar_index: int | None = None
        self._last_bar_time_key: float | None = None

    def _book_symbol(self) -> str:
        name = getattr(self._spec, "name", None)
        return str.__str__(name) if isinstance(name, str) \
            and name else "XAUUSD"

    def _is_replay(self, idx: int, bar=None) -> bool:
        # Time identity wins when both bars carry it: a newer
        # timestamp at the same/regressed positional index is
        # the next bar (trimmed-buffer live loop), the same
        # or an older timestamp is a replay/revision.
        key = _bar_time_key(dict.get(bar, "time")) \
            if isinstance(bar, dict) else None
        last_key = _fin(getattr(self, "_last_bar_time_key", None))
        if key is not None and last_key is not None:
            return key <= last_key
        last = _integral(getattr(self, "_last_bar_index", None))
        return last is not None and idx <= last

    def _bar_scale_ok(self, o: float, c: float) -> bool:
        """Foreign-scale bar guard (exec9b): a bar at 10
        against a 4000 book filled/closed/manual-closed at
        fabricated prices and minted equity.  Reference is
        the last close, else open entries / pending refs;
        a >50% jump from it is a foreign print, protective
        only (mirrors the account_state last_close cap)."""
        ref = None
        if isinstance(self._last_close, dict):
            ref = _pos_fin(dict.get(
                self._last_close, self._book_symbol()))
        if ref is None and isinstance(self._tracked, dict):
            for pos in list(dict.values(self._tracked)):
                ref = _pos_fin(getattr(pos, "entry_price", None))
                if ref is not None:
                    break
        if ref is None and isinstance(
                self._pending_orders, list):
            for _t, req in list(list.__iter__(
                    self._pending_orders)):
                ref = _pos_fin(getattr(req, "entry_ref", None)) \
                    or _pos_fin(getattr(req, "stop_loss", None))
                if ref is not None:
                    break
        if ref is None:
            return True
        # Exactly half / 1.5x is foreign scale too (exec10c,
        # the exec9c stepper boundary): a -50% print booked.
        return ref * 0.5 < o < ref * 1.5 \
            and ref * 0.5 < c < ref * 1.5

    def _note_bar(self, idx: int, bar=None) -> None:
        self._last_bar_index = idx
        key = _bar_time_key(dict.get(bar, "time")) \
            if isinstance(bar, dict) else None
        if key is not None:
            self._last_bar_time_key = key

    # ------------------------------------------------------------ helpers
    def _money(self, distance: float, volume: float) -> float:
        dist, vol = _fin(distance), _pos_fin(volume)
        if dist is None or vol is None:
            return 0.0
        out = _fin(self._spec.money_for_move(abs(dist), vol))
        # Negative money for a distance (exec11c) inverted
        # every P&L sign — unreadable, never minted.
        return out if out is not None and out >= 0 else 0.0

    def _pnl(self, direction: int, entry: float, price: float,
             volume: float) -> float | None:
        dist = _fin((price - entry) * direction)
        if dist is None:
            return None
        money = self._money(dist, volume)
        return money if dist >= 0 else -money

    def _half_spread_value(self) -> float:
        # Mutated half-spread (exec11c): a negative half
        # filled longs 100 points favourable and paid exits.
        # Junk reads as the standing cost, never an edge.
        half = _fin(getattr(self, "_half_spread", None))
        if half is not None and 0.0 <= half <= 50.0:
            return half
        standing = _fin(getattr(
            type(self), "_standing_spread_cost", None))
        return (standing if standing is not None
                and 0.0 <= standing <= 100.0
                else COST_PER_OZ) / 2.0

    def _exit_price(self, raw: float, direction: int) -> float:
        return raw - direction * self._half_spread_value()

    def _fire(self, callback, arg) -> None:
        """Invoke a user callback without letting its failure
        corrupt the pump: pending work is already consumed, the
        rest of the bar still processes, and the first error
        re-raises from advance() once state is consistent (an
        on_fill raise used to double-fill on the next bar)."""
        if callback is None:
            return
        try:
            callback(arg)
        except BaseException as exc:  # noqa: BLE001 - re-raised by advance()
            # Exec10c: a callback BaseException aborted the
            # pump mid-bar and silently ate the remaining
            # pending fills/closes.  Defer it like any other
            # callback error: state completes, then it raises.
            self._callback_errors.append(exc)
        finally:
            # Callback rebinding (exec14c): an on_fill that
            # rebinds the dissent/scrub judges disarmed every
            # later decision.  Restore the pinned judges.
            _restore_pin14()
            _manager14._restore_pin14()

    def _meta_for(self, ticket: int) -> _Meta:
        meta = self._meta.get(ticket)
        if meta is None:
            meta = self._meta[ticket] = _Meta()
        return meta

    # -------------------------------------------------------- Executor API
    def account_state(self) -> AccountState:
        balance = _fin(self._balance)
        balance = balance if balance is not None else 0.0
        floating = 0.0
        try:
            tracked = list(dict.values(self._tracked)) \
                if isinstance(self._tracked, dict) else []
        except Exception:  # noqa: BLE001 - unreadable book
            tracked = []
        _seen_ids: set[int] = set()
        for pos in tracked:
            # Aliased object under two tickets (exec9b)
            # double-counted floating equity.
            if id(pos) in _seen_ids:
                continue
            _seen_ids.add(id(pos))
            d = _direction(getattr(pos, "direction", None))
            entry = _pos_fin(getattr(pos, "entry_price", None))
            volume = _pos_fin(getattr(pos, "volume", None))
            if d is None or entry is None or volume is None:
                continue
            # Exec7c: a mutated 1000-lot volume minted floating
            # equity; the book caps at orig / envelope.
            _orig = _pos_fin(getattr(pos, "orig_volume", None))
            volume = min(volume, _orig if _orig is not None
                         else 100.0, 100.0)
            _sym = getattr(pos, "symbol", "")
            _key = self._book_symbol() if _is_book_symbol(
                self._book_symbol(), _sym) else _sym
            last = _pos_fin(dict.get(self._last_close, _key, entry)
                            if isinstance(self._last_close, dict)
                            else entry) or entry
            # Exec6c: a mutated/imported last_close at 1e12
            # minted floating equity from nothing.
            if last > 1e7 or abs(last - entry) >= entry * 0.5:
                last = entry
            pnl = self._pnl(d, entry, last, volume)
            if pnl is not None:
                floating += pnl
        equity = balance + floating
        if not math.isfinite(equity):
            equity = balance
        return AccountState(balance=balance, equity=equity,
                            free_margin=equity)

    def symbol_spec(self, symbol: str) -> SymbolSpec:
        if not _is_book_symbol(self._book_symbol(), symbol):
            raise KeyError(
                f"paper executor trades {self._book_symbol()}, "
                f"not {symbol}")
        return self._spec

    def positions(self, symbol: str | None = None) -> list[Position]:
        out = []
        _seen_pos: set[int] = set()
        _items = list(dict.items(self._tracked)) \
            if isinstance(self._tracked, dict) else []
        for ticket, pos in _items:
            # Exec7c: junk ticket keys / the same position
            # object aliased under two tickets double-counted
            # the book.
            if type(ticket) is not int or ticket <= 0 \
                    or id(pos) in _seen_pos:
                continue
            _seen_pos.add(id(pos))
            _pos_sym = getattr(pos, "symbol", None)
            if isinstance(_pos_sym, str):
                _pos_sym = str.__str__(_pos_sym)
            if symbol is not None and _pos_sym != symbol and not (
                    _is_book_symbol(self._book_symbol(), symbol)
                    and _is_book_symbol(
                        self._book_symbol(), _pos_sym)):
                continue
            meta = dict.get(self._meta, ticket) \
                if isinstance(self._meta, dict) else None
            meta = meta or _Meta()
            entry = _pos_fin(getattr(pos, "entry_price", None)) or 0.0
            volume = min(_pos_fin(getattr(pos, "volume", None))
                         or 0.0, 100.0)
            stop = _pos_fin(getattr(pos, "active_stop", None))
            _dir = _direction(pos.direction) or 0
            if stop is None or not entry or _dir == 0:
                stop = None
            # A stop beyond entry on the profit side is a
            # trail locked in profit (battery53), not junk:
            # it stays the reported sl with zero remaining
            # risk.  (Exec9b's wrong-side nulling hid the
            # trail modify_sl was judged against.)
            out.append(Position(
                ticket=ticket, symbol=_pos_sym,
                direction=_dir,
                volume=volume, entry_price=entry,
                sl=stop, magic=meta.magic,
                alert_id=meta.alert_id, open_time=meta.open_time,
                risk_money=self._money(
                    max((entry - stop) * _dir, 0.0), volume)
                if stop is not None else 0.0))
        return out

    def place_order(self, request: OrderRequest) -> OrderResult:
        if not isinstance(request, OrderRequest):
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        # Snapshot once (exec7c): validate/margin/book all
        # judge the same captured shape.
        request = _snapshot_request(request)
        if request is None:
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        refusal = validate_order_request(request)
        if refusal is not None:
            return refusal
        if request.order_kind != "market":
            # Never convert a resting order to market
            # (exec9b): limit/stop queued here filled at the
            # next bar open regardless of order_price.  Paper
            # is a market-fill simulation; pending kinds
            # refuse named instead of converting.
            return OrderResult(
                False, message=f"paper executor does not rest "
                               f"{request.order_kind} orders — "
                               "refused, never converted to "
                               "market",
                reason_code="order.invalid_request")
        if not _is_book_symbol(self._book_symbol(),
                               request.symbol):
            return OrderResult(
                False, message=f"paper executor trades "
                               f"{self._book_symbol()}, not "
                               f"{request.symbol!r} — no foreign "
                               f"fill at the gold bar",
                reason_code="order.symbol_unavailable")
        # One book identity (modes8b): XAUUSDm books as the
        # spec name so positions/equity/journal agree.
        request.symbol = self._book_symbol()
        # Blown book: a finite balance <= 0 (or an unmeasurable
        # one) takes no new risk — the Exness subclass refuses
        # the same state with its margin checks; the base paper
        # book must not be softer (import_state can restore a
        # blown balance into either).
        _bal = _fin(self._balance)
        if _bal is None or _bal <= 0:
            return OrderResult(
                False, message="account blown (balance <= 0) — "
                               "no new risk on a blown book",
                reason_code="order.no_money")
        # Size6c: the same candidate twice is ONE exposure — a
        # duplicate alert_id already pending or open refuses
        # named instead of doubling the position (the live path
        # dedups by fingerprint; paper must not be softer).
        if not _on_spec_grid(self._spec, request.volume):
            return OrderResult(
                False, message=f"volume {request.volume!r} is "
                "off the broker volume grid / outside the spec "
                "envelope — no paper lots minted off-grid",
                reason_code="order.invalid_volume")
        alert = _alert_identity(request.alert_id)
        # Size7c: the duplicate scan judges STORED containers —
        # a lying/hostile pending book that dies mid-iteration
        # refuses named instead of crashing or waving a second
        # exposure through.
        try:
            _pending = list(list.__iter__(self._pending_orders)) \
                if isinstance(self._pending_orders, list) else None
            _tracked_keys = list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else None
            _meta_ok = isinstance(self._meta, dict)
        except Exception:  # noqa: BLE001 - hostile book
            _pending = _tracked_keys = None
            _meta_ok = False
        if _pending is None or _tracked_keys is None or not _meta_ok:
            return OrderResult(
                False, message="pending/open book unreadable — "
                "duplicate exposure cannot be ruled out",
                reason_code="order.duplicate_candidate")
        def _same_shape(r) -> bool:
            # Empty-alert identity: the candidate SHAPE is the
            # identity — the identical order twice is one
            # exposure, alert id or not (size7c).
            return (
                _alert_identity(getattr(r, "symbol", ""))
                == _alert_identity(request.symbol)
                and getattr(r, "direction", None)
                == request.direction
                and _pos_fin(getattr(r, "volume", None))
                == _pos_fin(request.volume)
                and _pos_fin(getattr(r, "stop_loss", None))
                == _pos_fin(request.stop_loss)
                and _pos_fin(getattr(r, "entry_ref", None))
                == _pos_fin(request.entry_ref)
                and _integral(getattr(r, "bar_index", None))
                == _integral(request.bar_index))
        _dup = any(
            _alert_identity(getattr(r, "alert_id", "")) == alert
            if alert else _same_shape(r)
            for _t, r in _pending if isinstance(r, OrderRequest))
        if not _dup:
            for t in _tracked_keys:
                _m = dict.get(self._meta, t) or _Meta()
                if alert:
                    _dup = _alert_identity(
                        getattr(_m, "alert_id", "")) == alert
                else:
                    _pos = dict.get(self._tracked, t)
                    _dup = _pos is not None and (
                        not _alert_identity(
                            getattr(_m, "alert_id", ""))
                        and _alert_identity(
                            getattr(_pos, "symbol", ""))
                        == _alert_identity(request.symbol)
                        and getattr(_pos, "direction", None)
                        == request.direction
                        and _pos_fin(getattr(
                            _pos, "orig_volume", None))
                        == _pos_fin(request.volume)
                        and _integral(getattr(
                            _pos, "signal_bar", None))
                        == _integral(request.bar_index))
                if _dup:
                    break
        if _dup:
            return OrderResult(
                False, message=f"duplicate candidate {alert!r} "
                "already pending/open — one exposure per alert",
                reason_code="order.duplicate_candidate")
        entry_ref = _pos_fin(request.entry_ref)
        if entry_ref is not None and \
                (entry_ref - request.stop_loss) * request.direction <= 0:
            return OrderResult(
                False, message="stop is on the wrong side of the entry "
                               "reference — no honest size exists")
        ticket = _ticket(self._next_ticket) or 1
        taken = set(self._tracked) | {t for t, _ in self._pending_orders}
        while ticket in taken:
            ticket += 1
        self._next_ticket = ticket + 1
        # The snapshot is already a plain copy; a later caller
        # mutation cannot rewrite the pending order.
        self._pending_orders.append((ticket, request))
        return OrderResult(True, ticket=ticket, volume=request.volume,
                           message="queued — fills at next bar open (paper)")

    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        tkt = _ticket(ticket)
        if tkt is None or not _finite_positive(sl):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: sl {sl!r} is not a "
                        f"finite positive price",
                reason_code="order.invalid_stops")
        if tp is not None and not _finite_positive(tp):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: tp {tp!r} is not a "
                        f"finite positive price",
                reason_code="order.invalid_stops")
        pos = self._tracked.get(tkt)
        if pos is None:
            return OrderResult(False, message=f"no open position {tkt}")
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        if d is None or entry is None \
                or getattr(pos, "closed", False) is True:
            return OrderResult(False, ticket=tkt,
                               message="position geometry is degenerate")
        new_sl = _pos_fin(sl)
        # Never widen against the ACTIVE stop (trail included):
        # 89.5 -> 50 rewrote risk 107 -> 502, and 95 under a 105
        # trail returned ok while the stop never moved (a lie).
        active = pos.active_stop
        if active > 0 and ((d == 1 and new_sl < active)
                           or (d == -1 and new_sl > active)):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: {new_sl} widens the "
                        f"active stop {active}",
                reason_code="order.invalid_stops")
        # Wrong side of the market: a long stop at/above the last
        # close (entry when no close is known) is not protection.
        ref = _pos_fin(dict.get(
            self._last_close,
            self._book_symbol() if _is_book_symbol(
                self._book_symbol(),
                getattr(pos, "symbol", None))
            else getattr(pos, "symbol", None))
            if isinstance(self._last_close, dict)
            else None) or entry
        if not entry * 0.5 < ref < entry * 1.5:
            # Foreign-scale last_close (exec11c): ref=1e12
            # waved a long stop at 5000 through the wrong-side
            # check and stranded the position unmanaged.
            ref = entry
        if (d == 1 and new_sl >= ref) or (d == -1 and new_sl <= ref):
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: {new_sl} is on the "
                        f"wrong side of {ref}",
                reason_code="order.invalid_stops")
        if tp is not None and (_pos_fin(tp) - ref) * d <= 0:
            return OrderResult(
                False, ticket=tkt,
                message=f"modify_sl refused: tp {tp} is on the "
                        f"wrong side of {ref}",
                reason_code="order.invalid_stops")
        pos.stop0 = new_sl   # manual stop replaces the structural one
        if tp is not None:
            # Exec6c: the TP leg was validated then silently
            # dropped — ok=True with no target booked.  It
            # rides as the position's target book.
            pos.targets = (_pos_fin(tp),)
        return OrderResult(True, ticket=tkt,
                           message="stop updated (paper)")

    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        tkt = _ticket(ticket)
        if volume is not None and not _finite_positive(volume):
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {volume!r} is not a finite "
                        f"positive lot size",
                reason_code="order.invalid_close_volume")
        if tkt is None or tkt not in self._tracked:
            return OrderResult(False, message=f"no open position {ticket}")
        # Exec6c: an oversize / duplicate close queue (100 lots
        # + a full close on a 0.10 position) booked whatever
        # the pump capped it to.  Pending closes may not claim
        # more than the position holds.
        current = _pos_fin(self._tracked[tkt].volume)
        if current is None:
            return OrderResult(False, ticket=tkt,
                               message="position volume degenerate")
        claimed = 0.0
        for _t, _v in list(self._pending_closes):
            if _t == tkt:
                _cv = _pos_fin(_v) if _v is not None else current
                # Exec7c: a mutated negative claim refunded the
                # close budget and queued an oversize close.
                claimed += _cv if _cv is not None else current
        want = _pos_fin(volume) if volume is not None else current
        # Size7c: a partial close leg sits on the broker grid
        # (or is the whole remainder) — off-grid dust closes
        # booked a remainder no grid holds.
        if volume is not None and want != current \
                and not _on_spec_grid(self._spec, want):
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {want} is off the broker "
                "volume grid",
                reason_code="order.invalid_close_volume")
        if claimed + want > current + 1e-9:
            return OrderResult(
                False, ticket=tkt,
                message=f"close volume {want} exceeds remaining "
                        f"{max(0.0, current - claimed)} lots",
                reason_code="order.invalid_close_volume")
        self._pending_closes.append(
            (tkt, want if volume is not None else None))
        return OrderResult(True, ticket=tkt,
                           message="queued — closes at next bar open (paper)")

    def close_all(self, symbol: str | None = None) -> list[OrderResult]:
        return [self.close_position(p.ticket)
                for p in self.positions(symbol)]

    # ------------------------------------------------------------ bar pump
    def advance(self, bar: dict) -> list[dict]:
        """Feed one bar: fill pending orders at its open, execute
        pending closes at its open, then manage every open position
        through the bar.  Returns event dicts (fills/partials/closes).
        A corrupt bar is absent: no fills, closes, or last_close.
        """
        _restore_pin14()
        _manager14._restore_pin14()
        # Callback TOCTOU (exec12c): an on_fill callback
        # rewriting the caller's bar dict mid-advance forced
        # a same-bar stop close on a bar that never printed
        # it.  The pump judges one snapshot.
        if isinstance(bar, dict):
            bar = dict(dict.items(bar))
        valid = _valid_bar(bar, self._book_symbol())
        if valid is None:
            # Exec6c: a corrupt bar is absent for fills/closes,
            # but its adverse extreme never vetoes protection —
            # a fabricated favourable leg rode a position
            # through its stop.  Stop-only pass, priced at the
            # stop level (the open is unreadable).
            return self._protective_advance(bar)
        idx, o, _h, _l, c = valid
        if not self._bar_scale_ok(o, c):
            return self._protective_advance(bar)
        if self._is_replay(idx, bar):
            # Redelivered/regressing bar (modes8b): absent for
            # fills, manual closes, partials, trail and the
            # time stop — replaying one flat bar manufactured
            # a timeout, replaying the partial bar closed on
            # its own trail.  Pending work survives; a revised
            # adverse extreme still protects, stop-only.
            return self._protective_advance(bar)
        self._note_bar(idx, bar)
        self._last_close[self._book_symbol()] = c
        events: list[dict] = []

        # Consume pending work BEFORE any callback can raise, so
        # a callback failure never replays a fill/close next bar.
        pending_closes, self._pending_closes = self._pending_closes, []
        pending_orders, self._pending_orders = self._pending_orders, []

        # Junk pending entries (exec11c) crashed the pump
        # mid-bar; only stored 2-tuples are pending work.
        if not isinstance(pending_closes, list):
            pending_closes = []
        if not isinstance(pending_orders, list):
            pending_orders = []
        pending_closes = [
            e for e in list(list.__iter__(pending_closes))
            if isinstance(e, (list, tuple)) and len(e) == 2]
        pending_orders = [
            e for e in list(list.__iter__(pending_orders))
            if isinstance(e, (list, tuple)) and len(e) == 2]

        # 1. manual closes at the open
        for ticket, volume in pending_closes:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            self._close_volume(
                pos, volume,
                self._exit_price(o, _direction(pos.direction) or 1),
                "manual", idx, events)

        # 2. pending orders fill at the open
        for ticket, req in pending_orders:
            self._fill(ticket, req, bar, idx, o, events)

        # 3. manage open positions through this bar
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            for ev in self._stepper.step(pos, bar, idx):
                if ticket not in self._tracked:
                    break
                self._price_event(pos, ev, bar, events)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _protective_advance(self, bar) -> list[dict]:
        """Stop-only pass over a corrupt bar (exec6c): the
        stepper reads the adverse extreme alone; a stop close
        prices at its level.  No fills, no manual closes, no
        last_close, no horizon count — pending work survives."""
        events: list[dict] = []
        if not isinstance(bar, dict):
            return events
        idx = _integral(dict.get(bar, "index"))
        if idx is not None and self._is_replay(idx, bar):
            # Replay/revision (modes8b): structural stop only,
            # judged directly — the stepper would close on a
            # trail earned on this very bar (active next bar
            # only) and mutate bars_held/best_r on a bar that
            # already counted once.
            for ticket in list(dict.keys(self._tracked)) \
                    if isinstance(self._tracked, dict) else []:
                pos = self._tracked.get(ticket)
                if pos is None:
                    continue
                d = _direction(getattr(pos, "direction", None))
                stop0 = _pos_fin(getattr(pos, "stop0", None))
                entry = _pos_fin(getattr(pos, "entry_price", None))
                adverse = _pos_fin(dict.get(
                    bar, "low" if d == 1 else "high")) \
                    if d is not None else None
                if d is None or stop0 is None or entry is None \
                        or adverse is None \
                        or (entry - stop0) * d <= 0:
                    continue
                if (d == 1 and adverse <= stop0) or \
                        (d == -1 and adverse >= stop0):
                    inv = _pos_fin(
                        getattr(pos, "invalidation", None))
                    self._close_volume(
                        pos, None, self._exit_price(stop0, d),
                        "stop", idx, events,
                        wicked=inv is not None and (
                            (d == 1 and adverse < inv)
                            or (d == -1 and adverse > inv)))
            if self._callback_errors:
                errors, self._callback_errors = \
                    self._callback_errors, []
                raise errors[0]
            return events
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            for ev in self._stepper.step(
                    pos, bar, idx if idx is not None and idx >= 0
                    else 0):
                if ev.kind != "close" or ticket not in self._tracked:
                    continue
                d = _direction(pos.direction) or 1
                level = _pos_fin(ev.level)
                if level is None:
                    continue
                self._close_volume(
                    pos, None, self._exit_price(level, d),
                    ev.reason if isinstance(ev.reason, str)
                    else "stop",
                    idx if idx is not None and idx >= 0
                    else (_integral(pos.signal_bar) or 0),
                    events, wicked=ev.wicked_inv is True)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _fill(self, ticket: int, req: OrderRequest, bar: dict,
              idx: int, o: float, events: list[dict]) -> None:
        # Re-validate at fill: a pending request mutated (or
        # imported) into junk never books.  Snapshot first
        # (exec7c): the stepper re-read flipping fields after
        # validation judged them.
        if not isinstance(req, OrderRequest):
            return
        req = _snapshot_request(req)
        if req is None \
                or validate_order_request(req) is not None \
                or not _on_spec_grid(self._spec, req.volume) \
                or ticket in self._tracked:
            return
        if req.order_kind != "market":
            events.append({"kind": "fill_refused",
                           "ticket": ticket, "price": o,
                           "reason": "pending order kind "
                                     "never converts to "
                                     "market (paper)"})
            return
        if not _is_book_symbol(self._book_symbol(), req.symbol):
            # Imported/mutated foreign pending (modes8b) never
            # fills at the gold bar.
            events.append({"kind": "fill_refused",
                           "ticket": ticket, "price": o,
                           "reason": "foreign symbol"})
            return
        req.symbol = self._book_symbol()
        # Exec7c: a pending fill on a blown/NaN book booked
        # new risk the place-order gate would have refused
        # (imported queue, balance since blown).
        _bal = _fin(self._balance)
        if _bal is None or _bal <= 0:
            events.append({"kind": "fill_refused",
                           "ticket": ticket, "price": o,
                           "reason": "account blown at fill"})
            return
        d = req.direction
        fill = _pos_fin(o + d * self._half_spread_value())
        if fill is None:
            return
        _ref = _pos_fin(req.entry_ref) or _pos_fin(req.stop_loss)
        if _ref is not None and not (
                _ref * 0.5 < fill < _ref * 1.5):
            events.append({"kind": "fill_refused",
                           "ticket": ticket, "price": fill,
                           "reason": "foreign-scale fill "
                                     "against entry reference"})
            return
        # Exec6c gap-through-target: an open beyond the first
        # target is no longer the setup that was sized — the
        # fill booked entry past TP with the target book
        # filtered wrong-side and risk multiples of planned.
        _targets = [t for t in _clean_targets(
            getattr(req, "targets", None))]
        _entry_ref = _pos_fin(getattr(req, "entry_ref", None))
        if _targets and _entry_ref is not None:
            _ahead = [t for t in _targets
                      if (t - _entry_ref) * d > 0]
            if _ahead and (fill - min(
                    _ahead, key=lambda t: abs(t - _entry_ref))) * d > 0:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": fill,
                               "reason": "gapped through target"})
                return
        pos = self._stepper.open(ticket=ticket, request=req,
                                 fill_price=fill, entry_bar=idx)
        events.append({"kind": "fill", "ticket": ticket,
                       "price": fill,
                       "volume": _pos_fin(req.volume) or 0.0})
        if pos.closed:
            # Fill through the stop (or degenerate geometry): the
            # position is unmanageable — close it immediately at
            # the fill instead of booking it naked forever.
            exit_price = self._exit_price(fill, d)
            pnl = self._pnl(d, fill, exit_price, _pos_fin(req.volume))
            pnl = pnl if pnl is not None else 0.0
            self._balance = (_fin(self._balance) or 0.0) + pnl
            risk_money = self._money(abs(fill - req.stop_loss),
                                     _pos_fin(req.volume))
            record = CloseRecord(
                ticket=ticket, alert_id=req.alert_id,
                symbol=req.symbol, direction=d, entry_price=fill,
                exit_price=exit_price, reason="stop", pnl_money=pnl,
                r_net=(pnl / risk_money if risk_money > 0 else 0.0),
                hold_bars=idx - req.bar_index, partial_taken=False,
                wicked_inv=True)
            self.closed.append(record)
            events.append({"kind": "close", "ticket": ticket,
                           "price": exit_price,
                           "volume": _pos_fin(req.volume) or 0.0,
                           "pnl": pnl,
                           "reason": "stop"})
            self._fire(self.on_close, record)
            return
        self._tracked[ticket] = pos
        self._meta[ticket] = _Meta(
            alert_id=req.alert_id, magic=req.magic,
            open_time=_open_time(dict.get(bar, "time"))
            if isinstance(bar, dict) else None,
            initial_risk_money=self._money(pos.risk_price, pos.volume))
        filled = [p for p in self.positions() if p.ticket == ticket]
        if filled:
            self._fire(self.on_fill, filled[0])

    # ------------------------------------------------------------- pricing
    def _price_event(self, pos: TrackedPosition, ev: ExitEvent,
                     bar: dict, events: list[dict]) -> None:
        # Callback TOCTOU (exec12c): an on_fill callback
        # rewriting the caller's bar dict mid-advance forced
        # a same-bar stop close on a bar that never printed
        # it.  The pump judges one snapshot.
        if isinstance(bar, dict):
            bar = dict(dict.items(bar))
        valid = _valid_bar(bar, self._book_symbol())
        if valid is None:
            return
        idx, o, _h, _l, c = valid
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        volume = _pos_fin(ev.volume)
        if d is None or entry is None or volume is None:
            return
        _kind = getattr(ev, "kind", None)
        if not isinstance(_kind, str):
            return  # lying-__eq__ kind (exec6c)
        _kind = str.__str__(_kind)
        _reason = getattr(ev, "reason", None)
        if isinstance(_reason, str):
            _reason = str.__str__(_reason)
        if _kind == "partial":
            level = _pos_fin(ev.level)
            # Exec6c: partial volume capped at what the
            # position holds (a 100-lot partial on 0.10 lots
            # credited ~$95k) and the level must sit in favour.
            current = _pos_fin(pos.volume)
            if level is None or current is None \
                    or (level - entry) * d <= 0:
                return
            # Exec7c conservation: a replayed/distinct second
            # partial credited the bank again while apply()
            # refused the volume drain — money minted per
            # replay.  One partial banks once.
            if getattr(pos, "_partial_applied", False) is True \
                    or getattr(pos, "_paper_partial_banked",
                               False) is True:
                return
            # Exec7c bar coherence: a partial level beyond the
            # bar's favourable extreme (149 on a 111-high bar)
            # banked at a price that never printed.
            if (d == 1 and level > _h) or (d == -1 and level < _l):
                return
            volume = min(volume, current)
            raw = level
            if (d == 1 and o > level) or (d == -1 and o < level):
                raw = o                      # gapped through: take the open
            price = self._exit_price(raw, d)
            pnl = self._pnl(d, entry, price, volume)
            if pnl is None:
                return
            pos._paper_partial_banked = True
            meta = self._meta_for(pos.ticket)
            meta.banked_pnl = (_fin(meta.banked_pnl) or 0.0) + pnl
            self._balance = (_fin(self._balance) or 0.0) + pnl
            self._stepper.apply(pos, ev)
            events.append({"kind": "partial", "ticket": pos.ticket,
                           "price": price, "volume": volume, "pnl": pnl})
            return
        if _kind != "close":
            return
        # Unknown/respelled close reasons never dispatch
        # (exec7c); the stepper's reasons are a closed set.
        _reason = _close_reason(_reason)
        if _reason is None:
            return
        # close
        if ev.level is None:
            raw = c                          # timeout: the bar's close
        else:
            level = _pos_fin(ev.level)
            if level is None:
                return
            # Bar coherence (exec7c): a close level the bar
            # never reached (and the open did not gap through)
            # priced the exit at a fabricated level.
            if (d == 1 and level < _l and o >= level) \
                    or (d == -1 and level > _h and o <= level):
                return
            raw = level
            if (d == 1 and o < level) or (d == -1 and o > level):
                raw = o                      # gapped through the stop
        price = self._exit_price(raw, d)
        self._close_volume(pos, None, price, _reason, idx,
                           events, wicked=ev.wicked_inv is True)

    def _close_volume(self, pos: TrackedPosition, volume: float | None,
                      price: float, reason: str, bar_index: int,
                      events: list[dict], wicked: bool = False) -> None:
        d = _direction(pos.direction)
        entry = _pos_fin(pos.entry_price)
        current = _pos_fin(pos.volume)
        px = _fin(price)
        if d is None or entry is None or current is None or px is None:
            return
        if volume is None:
            vol = current
        else:
            want = _pos_fin(volume)
            if want is None:
                return
            vol = min(want, current)
        pnl = self._pnl(d, entry, px, vol)
        if pnl is None:
            return
        meta = self._meta_for(pos.ticket)
        self._balance = (_fin(self._balance) or 0.0) + pnl
        pos.volume = max(0.0, current - vol)
        events.append({"kind": "close", "ticket": pos.ticket, "price": px,
                       "volume": vol, "pnl": pnl, "reason": reason})
        if pos.volume > 1e-9:
            return                          # partial manual close: still open
        banked = _fin(meta.banked_pnl) or 0.0
        total_pnl = banked + pnl
        initial = _fin(meta.initial_risk_money) or 0.0
        signal_bar = _integral(pos.signal_bar)
        record = CloseRecord(
            ticket=pos.ticket, alert_id=meta.alert_id, symbol=pos.symbol,
            direction=d, entry_price=entry,
            exit_price=px, reason=reason, pnl_money=total_pnl,
            r_net=(total_pnl / initial if initial > 0 else 0.0),
            hold_bars=(bar_index - signal_bar
                       if signal_bar is not None else 0),
            partial_taken=bool(pos.partial_done),
            wicked_inv=bool(pos.wicked_inv or wicked))
        self.closed.append(record)
        self._tracked.pop(pos.ticket, None)
        self._meta.pop(pos.ticket, None)
        self._fire(self.on_close, record)

    # ------------------------------------------------------- persistence
    def export_state(self) -> dict:
        """JSON-serializable snapshot for cron --once ticks.

        Carries everything ``advance`` needs to keep managing open
        positions across processes: the exit-stepper state per tracked
        position, pending orders/closes, balance and the ticket counter.
        The journal stays the record of closed trades — ``closed`` is
        deliberately NOT persisted (it is rebuilt from the journal).
        """
        from dataclasses import asdict

        def _clean(value):
            # Timestamps -> ISO strings; everything else must already
            # be JSON-safe (floats/ints/strs/bools/None/lists/dicts).
            if hasattr(value, "isoformat"):
                try:
                    return value.isoformat()
                except Exception:
                    return str(value)
            return value

        return {
            "balance": self._balance,
            "next_ticket": self._next_ticket,
            "last_bar_index": _integral(
                getattr(self, "_last_bar_index", None)),
            "last_bar_time": _fin(
                getattr(self, "_last_bar_time_key", None)),
            "tracked": {str(t): {k: _clean(v)
                                 for k, v in asdict(pos).items()}
                        for t, pos in self._tracked.items()},
            "meta": {str(t): {k: _clean(v)
                              for k, v in asdict(m).items()}
                     for t, m in self._meta.items()},
            "pending_orders": [
                (t, asdict(req)) for t, req in self._pending_orders],
            "pending_closes": [[t, v] for t, v in self._pending_closes],
            "last_close": dict(self._last_close),
        }

    def import_state(self, state: dict | None) -> None:
        """Restore a snapshot from :meth:`export_state` (cron resume).

        Every field is validated/sanitized (exec3 audit): corrupt
        entries are skipped with the rest intact, extra fields are
        ignored, missing meta is rebuilt, and the ticket counter
        can never collide with a live/pending ticket.  A non-dict
        state changes nothing.
        """
        if not isinstance(state, dict) or not dict.__len__(state):
            return
        # Stored snapshot (exec7c): a dict subclass whose
        # get()/items() flip or raise mid-import.
        state = dict(dict.items(state))
        # Respelled top-level twin (exec10c): {"balance":
        # 10000, "balanc3": 5} restored ambiguous money.
        # Ambiguous snapshot changes nothing.
        if _has_respelled_twin(state, (
                "balance", "next_ticket", "last_bar_index",
                "last_bar_time", "tracked", "meta",
                "pending_orders", "pending_closes",
                "last_close")):
            return
        tracked: dict[int, TrackedPosition] = {}
        raw_tracked = state.get("tracked")
        if isinstance(raw_tracked, dict):
            for key, raw in list(dict.items(raw_tracked)):
                tkt = _ticket(_integral(key) if not isinstance(key, str)
                              else _parse_ticket_key(key))
                if tkt is not None and tkt in tracked:
                    continue  # duplicate/respelled key: first wins
                pos = self._sanitize_tracked(tkt, raw) \
                    if tkt is not None else None
                if pos is not None:
                    tracked[tkt] = pos
        meta: dict[int, _Meta] = {}
        raw_meta = state.get("meta")
        if isinstance(raw_meta, dict):
            for key, raw in list(dict.items(raw_meta)):
                tkt = _parse_ticket_key(key) if isinstance(key, str) \
                    else _ticket(key)
                if tkt is not None and tkt in tracked \
                        and tkt not in meta \
                        and isinstance(raw, dict):
                    meta[tkt] = _sanitize_meta(raw)
        for tkt, _pos in tracked.items():
            meta.setdefault(tkt, _Meta())
            # Exec6c forged-money coherence: initial risk is
            # geometry (risk x orig), never an imported claim
            # (0.01 minted r_net ~1e11); banked P&L beyond a
            # 50%-of-entry move on the whole position is not
            # money this trade could have banked.
            _m = meta[tkt]
            _m.initial_risk_money = self._money(
                _pos.risk_price, _pos.orig_volume)
            _bank_cap = self._money(_pos.entry_price * 0.5,
                                    _pos.orig_volume)
            if abs(_m.banked_pnl) > _bank_cap:
                _m.banked_pnl = 0.0

        pending_orders: list[tuple[int, OrderRequest]] = []
        raw_orders = state.get("pending_orders")
        if isinstance(raw_orders, (list, tuple)):
            _items = list(list.__iter__(raw_orders)) \
                if isinstance(raw_orders, list) \
                else list(tuple.__iter__(raw_orders))
            _seen_alerts = {
                _alert_identity(m.alert_id)
                for m in meta.values() if _alert_identity(m.alert_id)}
            # Empty-alert shape identity (modes8b): place_order
            # dedups the identical shape as ONE exposure, but
            # import filled it twice — and again against an
            # already-open empty-alert position.
            _seen_shapes: set = set()
            _open_shapes = {
                (_direction(_p.direction),
                 _pos_fin(_p.orig_volume),
                 _integral(_p.signal_bar))
                for _t, _p in tracked.items()
                if not _alert_identity(
                    getattr(meta.get(_t), "alert_id", ""))}
            for item in _items[:256]:
                parsed = _sanitize_pending_order(item)
                if parsed is None:
                    continue
                tkt, request = parsed
                if tkt in tracked or any(t == tkt
                                         for t, _ in pending_orders):
                    continue
                if not _is_book_symbol(self._book_symbol(),
                                       request.symbol):
                    continue
                request.symbol = self._book_symbol()
                # Exec7c: imported duplicate/respelled alert
                # ids filled twice past the place-order guard.
                _aid = _alert_identity(request.alert_id)
                if _aid and _aid in _seen_alerts:
                    continue
                if _aid:
                    _seen_alerts.add(_aid)
                else:
                    _shape = (
                        _direction(request.direction),
                        _pos_fin(request.volume),
                        _pos_fin(request.stop_loss),
                        _pos_fin(request.entry_ref),
                        _integral(request.bar_index))
                    _open_shape = (
                        _direction(request.direction),
                        _pos_fin(request.volume),
                        _integral(request.bar_index))
                    if _shape in _seen_shapes \
                            or _open_shape in _open_shapes:
                        continue
                    _seen_shapes.add(_shape)
                pending_orders.append((tkt, request))

        pending_closes: list[tuple[int, float | None]] = []
        raw_closes = state.get("pending_closes")
        if isinstance(raw_closes, (list, tuple)):
            _close_items = list(list.__iter__(raw_closes)) \
                if isinstance(raw_closes, list) \
                else list(tuple.__iter__(raw_closes))
            _claimed: dict[int, float] = {}
            for item in _close_items[:256]:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    continue
                tkt = _ticket(item[0])
                volume = item[1]
                if tkt is None or tkt not in tracked:
                    continue
                if volume is not None:
                    volume = _pos_fin(volume)
                    if volume is None:
                        # Negative/NaN/str close volume grew the
                        # position and credited the balance.
                        continue
                # Exec7c: duplicate pending closes may not
                # claim more than the position holds.
                _held = _pos_fin(tracked[tkt].volume) or 0.0
                _want = volume if volume is not None else _held
                if _claimed.get(tkt, 0.0) + _want > _held + 1e-9:
                    continue
                _claimed[tkt] = _claimed.get(tkt, 0.0) + _want
                pending_closes.append((tkt, volume))

        balance = _fin(state.get("balance"))
        if balance is not None and abs(balance) <= 1e9:
            self._balance = balance
        # Exec5: torn snapshot {"balance":500} (no tracked key)
        # wiped live positions.  Absent keys keep current book;
        # only present keys replace.
        if "tracked" in state:
            self._tracked = tracked
            self._meta = meta
        if "pending_orders" in state:
            self._pending_orders = pending_orders
        if "pending_closes" in state:
            self._pending_closes = pending_closes
        last_close: dict[str, float] = {}
        raw_last = state.get("last_close")
        if isinstance(raw_last, dict):
            for symbol, value in list(dict.items(raw_last)):
                px = _pos_fin(value)
                # Respelled symbol keys canonicalize to the
                # traded instrument only (exec7c).
                if isinstance(symbol, str) and px is not None \
                        and px <= 1e7 and _is_book_symbol(
                            self._book_symbol(), symbol):
                    last_close[self._book_symbol()] = px
        if "last_close" in state:
            self._last_close = last_close
        # Replay cursor (modes8b): restored, derived from the
        # book for pre-cursor states, and capped — a forged
        # 1e9 cursor must not halt the book forever, and a
        # cursor behind the book cannot rewind it.
        _derived = [
            v for v in (
                [_integral(_p.entry_bar) for _p
                 in self._tracked.values()]
                + [_integral(_p.signal_bar) for _p
                   in self._tracked.values()]
                + [_integral(_r.bar_index) for _t, _r
                   in self._pending_orders])
            if v is not None and 0 <= v <= 1_000_000]
        _cursor = _integral(state.get("last_bar_index"))
        if _cursor is None or not 0 <= _cursor <= 1_000_000:
            _cursor = None
        _candidates = _derived + (
            [_cursor] if _cursor is not None else [])
        if _candidates:
            self._last_bar_index = max(_candidates)
        elif "last_bar_index" in state:
            self._last_bar_index = None
        _time_key = _bar_time_key(state.get("last_bar_time"))
        if _time_key is not None:
            self._last_bar_time_key = _time_key
        elif "last_bar_time" in state:
            self._last_bar_time_key = None
        existing = list(self._tracked) + [t for t, _ in self._pending_orders]
        next_ticket = _ticket(state.get("next_ticket")) or 1
        if existing:
            next_ticket = max(next_ticket, max(existing) + 1)
        self._next_ticket = next_ticket

    def _sanitize_tracked(self, tkt: int, raw) -> TrackedPosition | None:
        if not isinstance(raw, dict):
            return None
        raw = dict(dict.items(raw))
        if _has_respelled_twin(
                raw, {f.name for f in _dc_fields(TrackedPosition)}):
            return None
        # Nested/plain dissent (exec12c): details naming a
        # foreign entry, or a live account_kind, beside the
        # exact tracked row restored ambiguous exposure.
        for _k, _v in list(dict.items(raw)):
            if _k == "banked_legs":
                continue
            _canon = _respell_forms(_k)[1]
            # Container/affix dissent (exec13c): a list-wrapped
            # or currency-affixed entry/account_kind restored
            # ambiguous exposure beside the exact row.
            if _container_dissent(_v, (
                    "entryprlce", "volume", "symbol",
                    "dlrectlon", "stop0", "lnvalldatlon")):
                return None
            if _canon in ("ohlc", "quote") and isinstance(
                    _v, (list, tuple, set, frozenset)):
                return None
            if _canon in ("entryprlce", "accountklnd",
                          "envlronment") and _k not in (
                    "entry_price", "account_kind",
                    "environment"):
                return None
        _kind = raw.get("account_kind") or raw.get("environment")
        if isinstance(_kind, str) and _kind.strip().casefold() \
                not in ("demo", "test", "trial", "paper"):
            return None
        d = _direction(raw.get("direction"))
        volume = _pos_fin(raw.get("volume"))
        orig = _pos_fin(raw.get("orig_volume")) or volume
        entry = _pos_fin(raw.get("entry_price"))
        invalidation = _pos_fin(raw.get("invalidation"))
        stop0 = _pos_fin(raw.get("stop0"))
        if d is None or None in (volume, orig, entry, invalidation,
                                 stop0):
            return None
        # Exec5 forged restore envelope + wrong-side stop.
        if volume > 100.0 or orig > 100.0 or entry > 1e7 \
                or invalidation > 1e7 or stop0 > 1e7 \
                or (entry - stop0) * d <= entry * 1e-5 \
                or (entry - stop0) * d > entry * 0.5 \
                or (entry - invalidation) * d < 0 \
                or not _on_spec_grid(self._spec, orig):
            # Dust/off-grid orig, epsilon stop distance
            # (exec11c): a 0.0001-lot import booked a position
            # no broker grid holds; epsilon risk denominated
            # R on fiction.  A partial remainder volume may
            # sit off-grid honestly — orig may not.
            return None
        risk = _pos_fin(raw.get("risk_price"))
        # Exec7c coherence: an imported risk below the true
        # stop distance denominated R on fiction.
        risk = max(risk or 0.0, abs(entry - stop0))
        if _pos_fin(risk) is None:
            return None
        symbol = raw.get("symbol")
        if not _is_book_symbol(self._book_symbol(), symbol):
            # Foreign/absent identity (modes8b) is absent,
            # never relabelled as this book's instrument.
            return None
        symbol = self._book_symbol()
        if _is_gold_symbol(symbol) and entry < 100.0:
            return None     # foreign-scale gold (exec12c)
        # Exec6c: wrong-side targets are not targets; a
        # partial price that is not one of the declared pools
        # (101 against a 110 target) banked early on import;
        # a trail beyond the best excursion (+1R allowance)
        # stop-closed at a fabricated level; best_r beyond a
        # 50% excursion is corrupt.
        targets = tuple(
            t for t in _clean_targets(raw.get("targets"))
            if (t - entry) * d > 0)
        partial_price = _pos_fin(raw.get("partial_price"))
        if partial_price is not None and partial_price not in targets:
            partial_price = None
        _best = _fin(raw.get("best_r"))
        _max_r = entry * 0.5 / risk if risk > 0 else 0.0
        best_r_clean = _best if _best is not None \
            and 0 < _best <= _max_r else 0.0
        trail_level = _pos_fin(raw.get("trail_level"))
        if trail_level is not None and (
                (trail_level - entry) * d
                > max(best_r_clean, 1.0) * risk
                or not entry * 1e-5 < risk <= entry * 0.5
                and (trail_level - entry) * d > 0):
            trail_level = None
        signal_bar = _integral(raw.get("signal_bar"))
        entry_bar = _integral(raw.get("entry_bar"))
        bars_held = _integral(raw.get("bars_held"))
        tiers_done = _integral(raw.get("tiers_done"))
        worst_r = _fin(raw.get("worst_r"))
        atr = _fin(raw.get("atr"))
        banked = raw.get("banked_pnl", 0.0)
        legs = raw.get("banked_legs")
        alert_id = raw.get("alert_id")
        opened_at = _pos_fin(raw.get("opened_at"))
        if opened_at is not None and opened_at > \
                _time.time() + 6 * 3600.0:
            opened_at = None
        return TrackedPosition(
            ticket=tkt, symbol=symbol, direction=d,
            volume=volume, orig_volume=max(orig, volume),
            entry_price=entry,
            signal_bar=signal_bar if signal_bar is not None
            and 0 <= signal_bar <= 10_000_000 else 0,
            entry_bar=entry_bar if entry_bar is not None
            and 0 <= entry_bar <= 10_000_000
            else (signal_bar if signal_bar is not None
                  and 0 <= signal_bar <= 10_000_000 else 0),
            invalidation=invalidation, stop0=stop0, risk_price=risk,
            alert_id=_clean_label(alert_id),
            targets=targets,
            partial_price=partial_price,
            partial_done=raw.get("partial_done") is True,
            best_r=best_r_clean,
            trail_level=trail_level,
            wicked_inv=raw.get("wicked_inv") is True,
            closed=False,
            atr=atr if atr is not None and 0 < atr <= entry
            else 0.0,
            no_partial=raw.get("no_partial") is True,
            tiers_done=tiers_done if tiers_done is not None
            and 0 <= tiers_done <= 1000 else 0,
            bars_held=bars_held if bars_held is not None
            and 0 <= bars_held <= 10000 else 0,
            worst_r=worst_r if worst_r is not None
            and 0 < worst_r <= 1000.0 else 0.0,
            is_scalp=raw.get("is_scalp") is True,
            opened_at=opened_at,
            profit_lock_done=raw.get("profit_lock_done") is True,
            banked_pnl=(_fin(banked) if _fin(banked) is not None
                        and abs(_fin(banked)) <= self._money(
                            entry * 0.5, max(orig, volume))
                        else None),
            # Copied legs (exec7c): imported dicts aliased the
            # caller's objects — later mutation rewrote the
            # audit trail.
            # Secret dress in legs (exec11c): secret keys and
            # secret-shaped string values never ride export.
            banked_legs=[
                {k: (_scrub_secret_text(v)
                     if isinstance(v, str) else v)
                 for k, v in dict.items(leg)
                 if not _is_secret_key(k)}
                for leg in list(list.__iter__(legs))[:64]
                if isinstance(leg, dict)]
            if isinstance(legs, list) else [],
            management_horizon=_clean_label(
                raw.get("management_horizon"), 64),
            management_policy_id=_clean_label(
                raw.get("management_policy_id"), 128))

    def shift_bar_indices(self, delta: int) -> None:
        """Shift positional bar indices by ``delta`` (buffer rebase).

        The exit stepper's time-stop counts bars positionally; when the
        bar buffer is rebased (old bars dropped), every stored index
        moves by the same delta so hold-time arithmetic is preserved.
        A junk delta (str/NaN/bool/non-integral) is a no-op — NaN
        used to kill the time stop silently.
        """
        shift = _integral(delta)
        if not shift or abs(shift) > 10_000_000:
            return
        _last = _integral(getattr(self, "_last_bar_index", None))
        if _last is not None:
            self._last_bar_index = _last + shift
        for pos in self._tracked.values():
            for name in ("signal_bar", "entry_bar"):
                current = _integral(getattr(pos, name, None))
                if current is not None:
                    setattr(pos, name, current + shift)
        for _t, req in self._pending_orders:
            current = _integral(getattr(req, "bar_index", None))
            if current is not None:
                req.bar_index = current + shift


def _parse_ticket_key(key) -> int | None:
    """JSON object keys arrive as digit strings; anything else is
    not a ticket (\"1.5\"/\"x\"/\"-3\" never parse into one)."""
    if isinstance(key, str):
        # ASCII digits only (exec7c): superscript "²" crashed
        # int(), fullwidth/Arabic digits aliased ticket 1.
        text = str.__str__(key)
        if text and all(c in "0123456789" for c in text) \
                and len(text) <= 18:
            return _ticket(int(text))
        return None
    return _ticket(key)


def _sanitize_meta(raw: dict) -> _Meta:
    raw = dict(dict.items(raw))
    if _has_respelled_twin(raw, (
            "alert_id", "magic", "open_time", "banked_pnl",
            "initial_risk_money", "final_reason")):
        return _Meta()
    alert_id = raw.get("alert_id")
    magic = _integral(raw.get("magic"))
    banked = _fin(raw.get("banked_pnl"))
    initial = _fin(raw.get("initial_risk_money"))
    final_reason = raw.get("final_reason")
    open_time = raw.get("open_time")
    return _Meta(
        alert_id=_clean_label(alert_id),
        magic=magic if magic is not None and 0 <= magic < 2 ** 63
        else 0,
        open_time=_open_time(open_time),
        banked_pnl=banked if banked is not None else 0.0,
        initial_risk_money=initial if initial is not None
        and initial > 0 else 0.0,
        # Only a canonical close reason is a final reason;
        # secret dress there never exports (exec11c).
        final_reason=_close_reason(final_reason) or "")


def _sanitize_pending_order(item) -> tuple[int, OrderRequest] | None:
    if not isinstance(item, (list, tuple)) or len(item) != 2:
        return None
    tkt = _ticket(item[0])
    raw = item[1]
    if tkt is None or not isinstance(raw, dict):
        return None
    known = {f.name for f in _dc_fields(OrderRequest)}
    if _has_respelled_twin(raw, known):
        return None
    kwargs = {k: v for k, v in list(dict.items(raw))
              if k in known}
    # Copied targets (modes8b): the imported request aliased
    # the caller's list — mutating it after import re-planned
    # the partial bank past every validation.
    if isinstance(kwargs.get("targets"), list):
        kwargs["targets"] = list(
            list.__iter__(kwargs["targets"]))[:64]
    elif isinstance(kwargs.get("targets"), tuple):
        kwargs["targets"] = list(
            tuple.__iter__(kwargs["targets"]))[:64]
    if not {"symbol", "direction", "volume", "stop_loss"} <= set(kwargs):
        return None
    try:
        request = OrderRequest(**kwargs)
    except TypeError:
        return None
    if validate_order_request(request) is not None:
        return None
    if request.order_kind != "market":
        return None     # never rests, never converts (exec9b)
    entry_ref = _pos_fin(request.entry_ref)
    if entry_ref is not None and \
            (entry_ref - request.stop_loss) * request.direction <= 0:
        return None
    request.alert_id = _clean_label(request.alert_id)
    request.comment = _clean_label(request.comment, 128)
    return tkt, request


# Callback pin (exec14c): a fill/close callback rebinding
# the dissent/scrub judges must not disarm the next
# decision.  Entry points restore the import-time objects.
_PIN14_FUNCS = {}
_PIN14_TABLES = {}


def _restore_pin14() -> None:
    for _name, _pinned in _PIN14_FUNCS.items():
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned
    for _name, _pinned in _PIN14_TABLES.items():
        if globals().get(_name) is not _pinned:
            globals()[_name] = _pinned


for _pin14_name in ("_bar_key", "_affix_base",
                    "_container_dissent", "_variant_canons14",
                    "_is_secret_key", "_scrub_secret_text",
                    "_fold_secret_text", "_clean_label",
                    "_has_respelled_twin", "_valid_bar",
                    "_field_canon", "_respell_forms",
                    "_respell_variants"):
    _PIN14_FUNCS[_pin14_name] = globals()[_pin14_name]
for _pin14_name in ("_SECRET_KEY_NORMS", "_SECRET_HONEST",
                    "_SECRET_HONEST_PREFIX", "_SECRET_SUFFIX",
                    "_SECRET_PREFIX", "_CONFUSABLES",
                    "_RESPELL_MEMO", "_RESPELL_MEMO_CAP",
                    "_RESPELL_MEMO_MAX_KEY"):
    _PIN14_TABLES[_pin14_name] = globals()[_pin14_name]
del _pin14_name
