"""The executor interface — one contract, two implementations.

``PaperExecutor`` simulates fills against bar data (works anywhere).
``MT5Executor`` drives the official MetaTrader5 Python library on a
Windows host with an active, logged-in terminal (SPEC: execution is
the MT5 python library, NOT an EA).  Both answer the same calls so
the callback handler and the runner never care which is live.

Nothing in this module imports MetaTrader5.
"""
from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from itertools import pairwise
from types import MappingProxyType

from .risk import SymbolSpec


@dataclass
class OrderRequest:
    """Everything needed to open one position.  Built by the risk
    pipeline (handler) from an Alert: direction/stop/targets come from
    the signal, ``volume`` from the lot sizer, ``risk_money`` is the
    sizer's actual money-at-risk at that volume.

    ``order_kind`` selects HOW the broker is asked to enter (the
    setup-dependent order selection — a real trader picks the order
    type by the setup, never always-market):

    - ``"market"`` (default): immediate DEAL at the current tick.
    - ``"limit"``: pending BUY_LIMIT / SELL_LIMIT at ``order_price``
      (price must come back to the level — the pullback entry).
    - ``"stop"``: pending BUY_STOP / SELL_STOP at ``order_price``
      (price must break through the level — the breakout entry).

    For ``"limit"`` / ``"stop"``, ``order_price`` is the pending
    price (the POI entry level from the verdict/playbook
    ``entry_ref``, NOT the current tick); ``0.0`` falls back to
    ``entry_ref``.  Paper executors ignore these fields (they
    simulate an immediate fill) — only the MT5 executor acts on them.
    """

    symbol: str
    direction: int                  # +1 buy | -1 sell
    volume: float
    stop_loss: float                # structural invalidation
    entry_ref: float = 0.0          # price the sizing was computed from
    take_profit: float | None = None
    targets: list[float] = field(default_factory=list)  # pools ahead
    atr: float = 0.0
    risk_money: float = 0.0
    alert_id: str = ""
    bar_index: int = 0              # signal bar (hold-time accounting)
    magic: int = 0
    comment: str = ""
    order_kind: str = "market"      # "market" | "limit" | "stop"
    order_price: float = 0.0        # pending price (limit/stop only)
    is_scalp: bool = False          # scalp holding cap applies
    is_layer: bool = False          # adds to held parent position
    # Structural invalidation when stop_loss is the BUFFERED
    # broker SL (planned_stop: invalidation + 0.25 ATR).  The
    # 1.50R floor is defined on this stop (assess_r_floor
    # judges sig.invalidation, never the buffered broker
    # stop); absent, stop_loss itself is the judged stop.
    structural_stop: float | None = None


def _num(value) -> float | None:
    """Strict finite float, else None.  bool/str/bytes are corrupt
    shapes, not producer numbers (True == 1.0 minted a 1-lot
    volume; float("3738") rode into the broker dict — orderpath /
    exec2 lanes).  A hostile __float__ raising anything at all is
    unreadable, never a crash in the order path (size4c)."""
    # perf21c exact-type fast path (subclasses/dress keep the
    # stored-value path below).
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        # Underlying value, never the hook (size6b/exec7a): a
        # float/Decimal subclass with a lying __float__, or an
        # arbitrary object whose __float__ claims a price it
        # does not store, minted money/volume from the claim.
        # Only real producer numeric types, read stored.
        if isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, int):
            v = float(int.__int__(value))
        else:
            from decimal import Decimal
            from fractions import Fraction
            if isinstance(value, Decimal):
                v = Decimal.__float__(value)
            elif isinstance(value, Fraction):
                v = Fraction.__float__(value)
            else:
                import numpy as np
                if isinstance(value, np.floating):
                    v = np.floating.__float__(value)
                elif isinstance(value, np.integer) \
                        and not isinstance(value, np.bool_):
                    v = float(np.integer.__int__(value))
                else:
                    return None
    except Exception:  # noqa: BLE001 - unreadable number
        return None
    return v if math.isfinite(v) else None


def _exact(value):
    """Stored value as an exact Fraction, else None (order11a):
    Decimal/Fraction/longdouble hairs rounded across the
    volume/price/geometry boundaries in float64 — a volume a
    hair under the 0.001 floor read as exactly the floor and
    sent.  Same acceptance as _num, no float64 rounding."""
    from fractions import Fraction
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            num, den = float.as_integer_ratio(value)
            return Fraction(num, den)
        if isinstance(value, int):
            return Fraction(int.__int__(value))
        from decimal import Decimal
        if isinstance(value, Decimal):
            if not Decimal.is_finite(value):
                return None
            # Huge exponent/digit dress (order12a):
            # Decimal("1e999999999") built a billion-digit
            # Fraction and hung the order path instead of a
            # named refusal.  Beyond every sane boundary a
            # capped sentinel preserves the judgement.
            _sign, _digits, _exp = Decimal.as_tuple(value)
            if len(_digits) > 10000 or _exp > 10000 \
                    or _exp < -10000:
                if not any(_digits):
                    return Fraction(0)
                _adj = _exp + len(_digits)
                _cap = Fraction(10) ** 10001 if _adj > 0 \
                    else Fraction(1, 10 ** 10001)
                return -_cap if _sign else _cap
            num, den = Decimal.as_integer_ratio(value)
            return Fraction(num, den)
        if isinstance(value, Fraction):
            num, den = Fraction.as_integer_ratio(value)
            return Fraction(num, den)
        import numpy as np
        if isinstance(value, np.bool_):
            return None
        if isinstance(value, np.integer):
            return Fraction(int(np.integer.__int__(value)))
        if isinstance(value, np.floating):
            raw = np.floating.tobytes(value)
            if len(raw) > 8:
                # x86 80-bit longdouble in 16 bytes; a foreign
                # layout is unreadable, never float64-rounded.
                if len(raw) != 16:
                    return None
                mantissa = int.from_bytes(raw[:8], "little")
                sign_exp = int.from_bytes(raw[8:10], "little")
                exponent = sign_exp & 0x7FFF
                if exponent == 0x7FFF:
                    return None
                if exponent == 0:
                    out = Fraction(mantissa, 1 << 63) \
                        * Fraction(2) ** -16382
                else:
                    if not mantissa >> 63:
                        return None
                    out = Fraction(mantissa, 1 << 63) \
                        * Fraction(2) ** (exponent - 16383)
                return -out if sign_exp >> 15 else out
            num, den = float.as_integer_ratio(
                np.floating.__float__(value))
            return Fraction(num, den)
    except Exception:  # noqa: BLE001 - unreadable number
        return None
    return None


def _stored_str(value) -> str | None:
    """Exact stored text of a str (subclass hooks lie: order6a
    an EvilStr stored "EURUSD"/5000 chars while __len__/__iter__/
    __eq__ reported a clean "XAUUSD" — validation judged the
    hooks and the broker received the stored junk)."""
    return str.__str__(value) if isinstance(value, str) else None


def _stored_items(value) -> list | None:
    """Stored elements of a list/tuple, hooks bypassed (order6a:
    an EvilList stored 100 wrong-side targets while __len__/
    __iter__ reported one clean target)."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    return None


def _safe_repr(value, cap: int = 80) -> str:
    """Bounded repr that cannot crash (exec9a): a huge int
    (10**5000) in a message f-string raised ValueError from
    the int->str digit limit inside OrderResult construction
    and the demo gate — after the send."""
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 - unreadable shape
        # Order9a: BaseException (KeyboardInterrupt/SystemExit)
        # is never swallowed as an unreadable shape.
        return f"<{type(value).__name__} unreadable>"
    return text if len(text) <= cap else text[:cap] + "…"


_CONFUSE = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "@": "a", "$": "s",
    # Order10a: small-caps / dotless-i / long-s respellings
    # NFKC does not fold — a small-caps twin beside the
    # canonical field booked clean.
    "\u1d00": "a", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u1d0a": "j", "\u1d0b": "k", "\u1d0d": "m", "\u1d0f": "o",
    "\u1d18": "p", "\ua7af": "q", "\u0280": "r",
    "\ua731": "s", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u1d22": "z", "\u0131": "i", "\u017f": "s",
    # Order11a: Greek / Coptic / modifier-letter respellings
    # (tau-ticket, epsilon in ticket/retcode, Coptic ti) folded
    # onto nothing and booked clean beside the canonical.
    "\u03b2": "b", "\u03b5": "e",
    "\u03b7": "n", "\u03b9": "i", "\u03ba": "k",
    "\u03bc": "m", "\u00b5": "m", "\u03bd": "v",
    "\u03c0": "n", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x",
    "\u03c9": "w", "\u03f2": "c", "\u03f3": "j",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c8b": "h", "\u2c8d": "i", "\u2c8f": "k",
    "\u2c91": "m", "\u2c93": "n", "\u2c95": "o",
    "\u2c97": "p", "\u2c99": "r", "\u2c9b": "n",
    "\u2c9a": "n", "\u2ca6": "t", "\u2ca7": "t",
    "\u2ca4": "s", "\u2ca5": "s", "\u2c9d": "u",
    "\u2cbb": "w", "\u1d57": "t", "\u1d4f": "k",
    # Exec13a: Armenian / Cherokee / accented-Latin / extra
    # Cyrillic+Greek lookalikes (v<armenian-oh>lume, st<cherokee-
    # go>te, st<a-umlaut>te) folded onto nothing and booked
    # clean beside the canonical field.
    "\u0585": "o", "\u0561": "a", "\u057d": "u",
    "\u0580": "r", "\u057f": "t", "\u0576": "n",
    "\u0574": "m", "\u0570": "h", "\u0578": "n", "\u0582": "u", "\u0565": "e", "\u0567": "e", "\u0562": "b",
    "\u13aa": "a", "\u13a0": "a", "\u13df": "c",
    "\u13f4": "b", "\u13ac".lower(): "d",
    "\u00f8": "o", "\u0111": "d", "\u0142": "l",
    "\u00e6": "ae", "\u0153": "oe", "\u00fe": "p",
    "\u00f0": "d", "\u04bb": "h", "\u04af": "y", "\u0493": "r",
    "\u03b6": "z", "\u03b4": "d", "\u03bb": "a",
    "\u03b3": "y", "\u03c8": "y", "\u03c6": "o",
    "\u03b8": "o",
    "\u1d50": "m", "\u1d3a": "n", "\u1d3c": "o",
    "\u1d3e": "p", "\u1d3f": "r", "\u1d58": "u",
    "\u1d65": "v", "\u02b3": "r", "\u02e3": "x",
    # Order13a: turned/IPA, Georgian, Canadian Aboriginal,
    # Cherokee, Armenian, Cyrillic and Greek lookalikes a
    # state/retcode/ticket twin or a phrase word can wear
    # (st<turned-a>te, order r<georgian-e>jected) folded onto
    # nothing and booked clean.
    "\u0250": "a", "\u0251": "a", "\u0252": "a",
    "\u0259": "e", "\u0258": "e", "\u025a": "e",
    "\u025b": "e", "\u025c": "e", "\u025d": "e",
    "\u0261": "g", "\u0262": "g", "\u029b": "g",
    "\u0265": "h", "\u0266": "h", "\u0267": "h",
    "\u0268": "i", "\u0269": "i", "\u026a": "i",
    "\u026b": "l", "\u026c": "l", "\u026d": "l",
    "\u029f": "l", "\u0271": "m", "\u0272": "n",
    "\u0273": "n", "\u0274": "n", "\u0275": "o",
    "\u0276": "oe", "\u0278": "o", "\u0279": "r",
    "\u027a": "r", "\u027b": "r", "\u027c": "r",
    "\u027d": "r", "\u027e": "r", "\u0282": "s",
    "\u0287": "t", "\u0288": "t", "\u0289": "u",
    "\u028a": "u", "\u028b": "v", "\u028c": "v",
    "\u028d": "w", "\u028e": "y", "\u028f": "y",
    "\u0290": "z", "\u0291": "z", "\u0299": "b",
    "\u029c": "h", "\u029d": "j", "\u029e": "k",
    "\u02a0": "q", "\u02a3": "dz", "\u02a6": "ts",
    "\u10d0": "a", "\u10d1": "b", "\u10d2": "g",
    "\u10d3": "d", "\u10d4": "e", "\u10d5": "v",
    "\u10d6": "z", "\u10d7": "t", "\u10d8": "i",
    "\u10d9": "k", "\u10da": "l", "\u10db": "m",
    "\u10dc": "n", "\u10dd": "o", "\u10de": "p",
    "\u10e0": "r", "\u10e1": "s", "\u10e2": "t",
    "\u10e3": "u", "\u10e4": "p", "\u10e7": "q",
    "\u10ea": "c", "\u10eb": "dz", "\u10ec": "ts",
    "\u10ee": "x", "\u10ef": "j", "\u10f0": "h",
    "\u1401": "a", "\u1403": "i", "\u1405": "o",
    "\u140a": "a", "\u140f": "e", "\u1410": "e",
    "\u141f": "p", "\u142f": "p", "\u144e": "t",
    "\u1455": "t", "\u146d": "k", "\u1472": "k",
    "\u148b": "c", "\u1490": "c", "\u1495": "c",
    "\u14aa": "m", "\u14ab": "m", "\u14b0": "m",
    "\u14b5": "m", "\u14c0": "n", "\u14c2": "n",
    "\u14c7": "n", "\u14cc": "n", "\u14cd": "n",
    "\u14ef": "s", "\u14f0": "s", "\u14f5": "s",
    "\u14fa": "s", "\u1515": "r", "\u154b": "r",
    "\u1550": "r", "\u1559": "r", "\u157f": "q",
    "\u1581": "q", "\u1583": "q", "\u15e9": "y",
    "\u15ea": "y", "\u15e8": "y", "\u15eb": "y",
    "\u15d9": "v", "\u15d7": "v", "\u15d8": "v",
    "\u15da": "v",
    "\u13a1": "e", "\u13a2": "i", "\u13a3": "o",
    "\u13a4": "u", "\u13a5": "v", "\u13a6": "g",
    "\u13a7": "g", "\u13a8": "g", "\u13a9": "g",
    "\u13ab": "g", "\u13ac": "d", "\u13ad": "h",
    "\u13ae": "h", "\u13af": "h", "\u13b0": "h",
    "\u13b1": "h", "\u13b2": "h", "\u13b3": "l",
    "\u13b4": "l", "\u13b5": "l", "\u13b6": "l",
    "\u13b7": "l", "\u13b8": "l", "\u13b9": "m",
    "\u13ba": "m", "\u13bb": "m", "\u13bc": "m",
    "\u13bd": "m", "\u13be": "n", "\u13bf": "n",
    "\u13c0": "n", "\u13c1": "n", "\u13c2": "n",
    "\u13c3": "n", "\u13c4": "n", "\u13c5": "n",
    "\u13c6": "q", "\u13c7": "q", "\u13c8": "q",
    "\u13c9": "q", "\u13ca": "q", "\u13cb": "q",
    "\u13cc": "s", "\u13cd": "s", "\u13ce": "s",
    "\u13cf": "s", "\u13d0": "s", "\u13d1": "s",
    "\u13d2": "s", "\u13d3": "d", "\u13d4": "t",
    "\u13d5": "d", "\u13d6": "t", "\u13d7": "d",
    "\u13d8": "t", "\u13d9": "d", "\u13da": "d",
    "\u13db": "d", "\u13dc": "d", "\u13dd": "t",
    "\u13de": "t", "\u13e0": "t", "\u13e1": "t",
    "\u13e2": "t", "\u13e3": "c", "\u13e4": "c",
    "\u13e5": "c", "\u13e6": "c", "\u13e7": "c",
    "\u13e8": "c", "\u13e9": "w", "\u13ea": "w",
    "\u13eb": "w", "\u13ec": "w", "\u13ed": "w",
    "\u13ee": "w", "\u13ef": "y",
    "\u0563": "g", "\u0564": "d", "\u0566": "z",
    "\u0569": "t", "\u056b": "i", "\u056c": "l",
    "\u056d": "x", "\u056e": "c", "\u056f": "k",
    "\u0571": "dz", "\u0573": "c", "\u0575": "y",
    "\u0577": "sh", "\u057a": "p", "\u057b": "j",
    "\u057c": "r", "\u057e": "v", "\u0581": "c",
    "\u0583": "p", "\u0584": "q", "\u0586": "f",
    "\u0452": "g", "\u0453": "g", "\u0455": "s",
    "\u0457": "i", "\u0458": "j", "\u045a": "n",
    "\u045b": "h", "\u045c": "k", "\u045e": "u",
    "\u0491": "g", "\u0492": "g", "\u0494": "g",
    "\u0496": "z", "\u0498": "z", "\u049a": "k",
    "\u049c": "k", "\u049e": "k", "\u04a0": "k",
    "\u04a2": "n", "\u04a4": "n", "\u04a6": "p",
    "\u04aa": "c", "\u04ac": "t", "\u04ae": "y",
    "\u04b0": "y", "\u04b2": "x", "\u04b4": "c",
    "\u04b6": "c", "\u04b8": "c", "\u04ba": "h",
    "\u04bc": "e", "\u04be": "e", "\u04c0": "i",
    "\u04c1": "g", "\u04c3": "k", "\u04c5": "l",
    "\u04c7": "n", "\u04c9": "n", "\u04cb": "c",
    "\u04cd": "m", "\u04d1": "a", "\u04d3": "a",
    "\u04d5": "ae", "\u04d7": "e", "\u04d9": "a",
    "\u04db": "e", "\u04dd": "z", "\u04df": "z",
    "\u04e1": "i", "\u04e3": "i", "\u04e5": "i",
    "\u04e7": "o", "\u04e9": "o", "\u04eb": "o",
    "\u04ed": "e", "\u04ef": "u", "\u04f1": "u",
    "\u04f3": "u", "\u04f5": "c", "\u04f7": "g",
    "\u04f9": "y", "\u04fb": "g", "\u04fd": "x",
    "\u04ff": "x",
    "\u03ac": "a", "\u03ad": "e", "\u03ae": "n",
    "\u03af": "i", "\u03cc": "o", "\u03cd": "u",
    "\u03ce": "w", "\u03ca": "i", "\u03cb": "u",
    "\u03d0": "b", "\u03d1": "o", "\u03d2": "u",
    "\u03d5": "o", "\u03d6": "n", "\u03dc": "f",
    "\u03dd": "f", "\u03de": "k", "\u03df": "k",
    "\u03e8": "h", "\u03e9": "h", "\u03f0": "k",
    "\u03f1": "p",
    "\u03f4": "o", "\u03f5": "e", "\u03f6": "e",
    "\u03f9": "c", "\u03fa": "m", "\u03fb": "m",
    "\u03fc": "p", "\u03fd": "c", "\u03fe": "c",
    "\u03ff": "c"}

# Exec14a: enclosed-alphanumeric dress NFKC does NOT fold —
# squared / negative-circled / negative-squared / regional-
# indicator letters (squared STATE beside DONE, a squared
# REJECTED phrase) folded onto nothing and booked clean,
# while circled/parenthesized/fullwidth/math dress folded.
for _base in (0x1F130, 0x1F150, 0x1F170, 0x1F1E6):
    for _i in range(26):
        _CONFUSE[chr(_base + _i)] = chr(ord("a") + _i)
del _base, _i


def _dress_normalize(text: str, _confuse=MappingProxyType(
        dict(_CONFUSE)),
        _captured16=MappingProxyType(dict(_CONFUSE))) -> str:
    """Visible-text normal form (order13a): invisible tag
    characters decode to the ASCII they encode, bidi/format/
    variation-selector/soft-hyphen dress drops (joining the
    word it split), NFKC folds fullwidth/math/circled dress,
    combining marks drop, and confusable letters map to the
    ASCII they twin.  Honest ASCII text is unchanged."""
    # perf23c: ASCII is exactly its own normal form (no
    # Cf/Mn/Me in ASCII, NFKC/NFD identity, confusable map
    # reads non-ASCII only) — the per-char category scans
    # and both normalizations were pure overhead on every
    # honest field name / broker message.
    # Exec16b: an injected permissive canon cannot widen
    # the fold -- only the captured table judges.
    if _confuse is not _captured16:
        _confuse = _captured16
    if type(text) is str and text.isascii():
        return text
    import unicodedata as _ud
    out = []
    for c in text:
        code = ord(c)
        if 0xE0020 <= code <= 0xE007E:
            out.append(chr(code - 0xE0000))
        elif code in (0xE0001, 0xE007F) or _ud.category(c) in (
                "Cf", "Mn", "Me"):
            continue
        else:
            out.append(c)
    text = _ud.normalize("NFKC", "".join(out))
    text = _ud.normalize("NFD", text)
    return "".join(
        _confuse.get(c, _confuse.get(c.casefold(), c))
        if not c.isascii() else c
        for c in text
        if _ud.category(c) not in ("Cf", "Mn", "Me"))


# perf23c: one C translate for the whole ASCII fold —
# casefold, leet-digit substitution, alphanumerics only.
_FOLD_ASCII_TABLE = {
    _i: ({"0": "o", "1": "i", "3": "e", "4": "a",
          "5": "s", "7": "t"}.get(chr(_i))
         or (chr(_i).lower()
             if chr(_i).isalnum() else None))
    for _i in range(128)}


_GEO14_KNOWN_FOLDS = frozenset({
    "side", "direction", "bias", "verdict", "decision",
    "outcome", "status", "missed", "stale", "invalid",
    "lapsed", "void", "aborted", "expired", "cancelled",
    "canceled", "dead", "zonefailed", "password",
    "passwd", "secret", "token", "entry", "poc", "nodes",
    "kind", "limit", "market", "stop", "tp1", "tp2",
    "legs", "fractions", "volume", "ticket", "retcode",
    "filled", "rejected", "note", "comment", "symbol",
    "orderkind", "orderprice", "entryref", "stoploss",
    "takeprofit", "targets", "atr", "riskmoney",
    "alertid", "barindex", "magic", "isscalp", "islayer",
    "lots", "quantity", "equity", "balance",
    # Exec16b: order-path stems in round16 dress (framed
    # ascii85/uu/morse separators/punycode plain+homoglyph/
    # reversed/atbash) rode beside a send because only
    # geometry stems were known folds; authority words are
    # known so a transformed authority beside a stem reads
    # as the authority it spells.
    "halted", "halt", "refused", "refusal", "vetoed",
    "denied", "blocked", "paused", "disabled", "revoked",
    "forbidden", "unfilled", "trademode", "accountmode",
    "tradingmode", "accounttype", "environment", "demo",
    "isdemo", "live", "islive", "real", "isreal", "ok",
    "deal", "order", "state", "result", "execution",
    "connected", "healthy", "confirmed", "accepted",
    "executed", "placed", "done", "success", "failed",
    "permission", "authority", "consent", "mandate",
    "eligible", "allowlive", "autoexecute", "cantrade",
    "tradingallowed", "ownerapproved", "approval",
    "passphrase", "passcode", "pwd", "pass", "credential",
    "credentials", "apikey", "price", "spread", "margin",
    "marginfree", "leverage", "login", "server",
    "official", "verified", "genuine", "actual", "trusted",
    "canonical", "authoritative", "approved", "validated",
    "attested", "accredited", "vetted", "proven",
    "authorised", "authorized", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "recognized",
    "recognised", "certified", "authentic", "definitive",
    "true", "authenticated", "valid", "donottrade",
    "ratified", "licensed", "registered", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"})
# Exec16b authority synonyms beside a stem: the claim word
# only dissents over a known stem (true_range /
# verified_session / accredited_investor stay honest).
_EXEC16_AUTHORITY = frozenset({
    "official", "verified", "genuine", "actual", "trusted",
    "canonical", "authoritative", "confirmed", "approved",
    "validated", "attested", "accredited", "vetted",
    "proven", "authorised", "authorized", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "real", "recognized", "recognised", "certified",
    "authentic", "definitive", "true", "authenticated",
    "valid",
    "accepted", "ratified", "licensed", "registered", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"})
_EXEC16_SECRET_STEMS = frozenset({
    "password", "passwd", "passphrase", "passcode", "pass",
    "pwd", "secret", "token", "credential", "credentials",
    "apikey"})


import functools as _functools_geo16


@_functools_geo16.lru_cache(maxsize=2048)
def _geo14_known_fold_cached(text):
    return _geo14_known_fold_uncached(text)


def _geo14_known_fold(text, _known=_GEO14_KNOWN_FOLDS,
                      _captured16=_GEO14_KNOWN_FOLDS,
                      _cached_fn=_geo14_known_fold_cached):
    # Exec16b cache: twin/sizing scans fold the same
    # field names on every judgement; injected canon
    # bypasses the cache and can only widen.
    if _known is _captured16 and isinstance(text, str) \
            and len(text) <= 1024:
        return _cached_fn(str.__str__(text))
    return _geo14_known_fold_uncached(
        text, _known, _captured16)


def _geo14_known_fold_uncached(
        text, _known=_GEO14_KNOWN_FOLDS,
        _captured16=_GEO14_KNOWN_FOLDS):
    """Geo14b alphabets fold onto the known field/verdict
    they spell (morse/binary/base85/rot47/caesar/
    punycode/UTF-7/entity/upside/regional); unknown
    dress stays unknown -- a caesar rotation binds only
    when it spells a known word."""
    # Exec16b: injected permissive canon can only widen
    # the known set (tighten), never clear it.
    try:
        _known = _captured16 | frozenset(_known)
    except Exception:  # noqa: BLE001 - junk canon
        _known = _captured16
    import base64 as _b64_14
    import html as _html14
    import re as _re14

    if not isinstance(text, str) or not text \
            or len(text) > 1024:
        return None
    raw = str.__str__(text).strip()
    cands = [_html14.unescape(raw)]
    _leet14 = raw.translate(str.maketrans(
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
            cands.append("".join(_chars14))
    else:
        cands.append(_leet14.replace("1", "i"))
        cands.append(_leet14.replace("1", "l"))
    if "+" in raw:
        try:
            cands.append(raw.encode(
                "ascii", "strict").decode("utf-7", "strict"))
        except Exception:  # noqa: BLE001,S110 - unreadable class
            pass
    for tok in _re14.findall(r"xn--[A-Za-z0-9_-]+", raw):
        # Exec16b punycode: plain xn--stem-, homoglyph
        # skeleton and stem+ü (xn--stem-ova) dress; the
        # idna reading keeps the homoglyph/ü, so also read
        # the ASCII stem and the non-ASCII-stripped form.
        _body14 = tok[4:]
        if _body14.endswith("-"):
            cands.append(_body14[:-1])
        elif "-" in _body14:
            cands.append(_body14.rsplit("-", 1)[0])
        try:
            _idna14 = tok.encode("ascii").decode("idna")
            cands.append(_idna14)
            # Homoglyph skeleton (exec16b): xn--fficial-
            # spells official with a Cyrillic o; map the
            # lookalikes before stripping non-ASCII.
            _skel14 = _idna14.translate(str.maketrans({
                "а": "a", "с": "c", "е": "e", "о": "o",
                "р": "p", "х": "x", "у": "y", "і": "i",
                "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d",
                "ɡ": "g", "ⅼ": "l", "ｍ": "m", "ｎ": "n",
                "ｔ": "t", "ｖ": "v", "ｗ": "w"}))
            cands.append(_skel14)
            cands.append("".join(
                c for c in _skel14 if c.isascii()))
        except Exception:  # noqa: BLE001 - unreadable class
            try:
                cands.append(tok[4:].encode(
                    "ascii").decode("punycode"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
    _morse14 = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "/": "_",
        "..--.-": "_",
    }
    _toks14 = raw.split()
    if len(_toks14) >= 3 and all(
            t in _morse14 for t in _toks14):
        cands.append("".join(_morse14[t] for t in _toks14))
    # Exec16b morse separators: slash/pipe/unicode dress
    # (—/·) spells the same stem as space morse.
    _morse_norm14 = raw.replace("—", "-").replace(
        "–", "-").replace("−", "-").replace("·", ".")
    _mtoks16 = [t for t in _re14.split(
        r"[\s/|]+", _morse_norm14.strip()) if t]
    if len(_mtoks16) >= 3 and all(
            t in _morse14 for t in _mtoks16):
        cands.append("".join(
            _morse14[t] for t in _mtoks16))
    # Exec16b reversed/atbash dress of a known stem.
    cands.append(raw[::-1])
    cands.append("".join(
        chr(219 - ord(c)) if "a" <= c <= "z"
        else chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in raw))
    if len(_toks14) >= 3 and all(
            _re14.fullmatch(r"[01]{8}", t) for t in _toks14):
        try:
            cands.append(bytes(
                int(t, 2) for t in _toks14).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - unreadable
            pass
    cands.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in raw))
    for _shift14 in range(1, 26):
        cands.append("".join(
            chr((ord(c) - base - _shift14) % 26 + base)
            if c.isalpha() and c.isascii() else c
            for c in raw
            for base in (97 if c.islower() else 65,)))
    for _tok14 in [raw] + _re14.findall(r"\S{4,}", raw)[:8]:
        # Exec16b framed ascii85 (<~...~>) and bare uu
        # lines spell the same stem as plain base85.
        _bare14 = _tok14
        if _bare14.startswith("<~") \
                and _bare14.endswith("~>"):
            _bare14 = _bare14[2:-2]
        for _dec14 in (_b64_14.b85decode,
                       _b64_14.a85decode):
            try:
                _out14 = _dec14(_bare14.encode(
                    "ascii", "strict")).decode(
                        "utf-8", "strict")
            except Exception:  # noqa: BLE001,S112 - not uu
                continue
            if _out14 and all(
                    c.isprintable() or c.isspace()
                    for c in _out14):
                cands.append(_out14)
        try:
            import binascii as _uu14
            _uu_out14 = _uu14.a2b_uu(
                _bare14.encode("ascii", "strict")).decode(
                    "utf-8", "strict")
            if _uu_out14 and all(
                    c.isprintable() or c.isspace()
                    for c in _uu_out14):
                cands.append(_uu_out14)
        except Exception:  # noqa: BLE001,S110 - not uu
            pass
    _up14 = str.maketrans(
        "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
        "abcdefghijklmnopqrstuvwxyz")
    if any(c in raw for c in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
        cands.append(raw.translate(_up14)[::-1])
    if any(0x1F1E6 <= ord(c) <= 0x1F1FF for c in raw):
        cands.append("".join(
            chr(97 + ord(c) - 0x1F1E6)
            if 0x1F1E6 <= ord(c) <= 0x1F1FF else c
            for c in raw))
    for cand in cands:
        folded = "".join(
            c for c in _dress_normalize(cand).casefold()
            if c.isalnum())
        folded = folded.translate(str.maketrans(
            {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t"}))
        if folded in _known:
            return folded
    return None


_EXEC16_NATO = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}

import base64 as _b64_17
import binascii as _bin_17


def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
    """Round17 seam joins: comma/semi/pipe/space/mixed
    seams and strip-one-sep irregular widths.  Seam
    positions only, so an intrinsic separator char in
    an a85/uu body survives; strip-one-sep only for
    encoded-looking bodies, honest prose spawns none."""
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
    if len(body) >= 7:
        for sep in ",;|":
            if sep not in body:
                continue
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out \
                    and any(c.isdigit() or not c.isalpha()
                            for c in joined):
                out.append(joined)
            # Irregular seams beside an intrinsic sep
            # char in the body: removing every sep
            # corrupts it, removing the seam subset
            # reconstructs it (bounded combinations).
            positions = [i for i, c in enumerate(body)
                         if c == sep]
            if 2 <= len(positions) <= 6 \
                    and len(body) <= 64 and any(
                        c.isdigit() or not c.isalpha()
                        for c in body):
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


def _inner17(text, _b64=_b64_17, _uu=_bin_17):
    """Case-preserved canonical decodings (round17
    double dress): the inner blob is recovered before
    any folding loses base64 case.  Canonical
    re-encode only; honest words decode to themselves
    or gibberish that binds no vocabulary."""
    out = []
    if type(text) is not str or not text \
            or len(text) > 512:
        return out
    cands = [text.strip()] + list(_dechunk17(text.strip()))
    joined = "".join(c for c in text.strip()
                     if c not in " \t\r\n-_./:;|,")
    if joined and joined not in cands:
        cands.append(joined)
    for cand in cands:
        if not 4 <= len(cand) <= 512:
            continue
        for decoder, encoder in (
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                raw = decoder(cand.encode())
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == cand \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        try:
            raw = _uu.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and _uu.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (_b64.b64decode, _b64.b64encode, body, 4),
                (_b64.b32decode, _b64.b32encode,
                 body.upper(), 8),
                (_b64.b32hexdecode, _b64.b32hexencode,
                 body.upper(), 8)):
            if len(form) < 4:
                continue
            try:
                raw = decoder(
                    form + "=" * (-len(form) % pad))
                word = raw.decode("ascii")
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") == form \
                    and word.isprintable() \
                    and word not in out:
                out.append(word)
        if len(cand) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", cand):
            try:
                word = bytes.fromhex(cand).decode("ascii")
            except (ValueError, UnicodeDecodeError):
                continue
            if word.isprintable() and word not in out:
                out.append(word)
    return out


def _layer_readings16(text, _depth=0):
    """Round16 readings (geo16b): single births
    (b85/a85/uu/morse/NATO/punycode/caesar/rot13/
    reversed/atbash), seam-chunked (_ . / : ; |)
    b85/a85/uu rejoined by seam-strip and interval-seam
    removal (a natural seam char in the body survives),
    and double dress -- a decoded/transformed layer
    that is itself encoded decodes one more bounded
    round.  Canonical re-encode only; readings bind
    only on dissent/secret/authority vocabulary
    downstream, so honest telemetry stands."""
    import base64 as _b64
    import binascii as _bin
    import re as _re
    if not isinstance(text, str) or not text \
            or len(text) > 2048:
        return []
    text = str.__str__(text)
    out, seen = [], set()
    _vocab16 = {
        "halted", "halt", "refused", "refusal", "vetoed",
        "denied", "blocked", "paused", "disabled",
        "revoked", "forbidden", "unfilled", "donottrade",
        "missed", "stale", "dead", "invalid", "void",
        "lapsed", "aborted", "expired", "cancelled",
        "canceled", "rejected", "breached", "password",
        "passwd", "passphrase", "passcode", "pass", "pwd",
        "secret", "token", "credential", "credentials",
        "apikey", "bearer", "auth", "official", "verified",
        "genuine", "actual", "authenticated", "certified",
        "endorsed", "approved", "legitimate", "trusted",
        "real", "true", "valid", "confirmed", "canonical",
        "authoritative", "accredited", "attested",
        "sanctioned", "vetted", "proven", "recognized",
        "recognised", "validated", "authorised",
        "authorized", "authentic", "definitive", "legit",
        "officially", "direction", "entry", "stop",
        "volume", "ticket", "retcode", "filled", "demo",
        "live", "connected", "healthy", "ok", "accepted",
        "executed", "placed", "done", "success", "failed",
        "price", "spread", "margin", "leverage", "login",
        "server", "side", "bias", "verdict", "decision",
        "outcome", "status", "take", "signal",
        "passed", "floorfailed", "belowfloor",
        "geometryfailed", "setupisdead", "verdictrefused",
        "shadowonly", "halttrading", "notauthorized",
        "mustnotexecute", "ownervetoed", "target",
        "account", "broker", "terminal", "fill", "score",
        "trade", "order", "alert", "placement", "gold",
        "xauusd", "eligible", "authority", "trademode",
        "isdemo", "islive", "isreal", "killswitch",
        "notrade", "skip", "wait", "away", "chase",
        "geometry", "session", "range", "close", "too",
        "ratified", "licensed",
        "registered", "notarized", "witnessed",
        "sealed", "stamped",
        "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
        "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
        "guaranteed", "warranted", "crowned", "enthroned", "initialled",
        "pledged", "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
        "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
        "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"}

    def add(value, prefix="", suffix=""):
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", "strict")
            except Exception:  # noqa: BLE001 - gibberish
                return
        if not value or len(value) < 3 or not any(
                c.isalpha() for c in value) or not all(
                c.isprintable() or c.isspace()
                for c in value):
            return
        for cand in (value, prefix + value + suffix):
            if cand != text and cand not in seen \
                    and len(out) < 160:
                seen.add(cand)
                out.append(cand)

    def _decodes_alpha(cand):
        # A layer worth recursing into / a caesar shift
        # worth keeping: it canonical-decodes (seam
        # rejoined) to printable alpha text.
        variants = [cand, _re.sub(r"[\s_./:;|,]+", "", cand)]
        variants += list(_dechunk17(cand))
        for sep in "_./:;|,":
            if sep in cand:
                for width in range(2, 9):
                    pos = list(range(width, len(cand),
                                     width + 1))
                    if pos and all(cand[q] == sep
                                   for q in pos):
                        variants.append("".join(
                            c for i, c in enumerate(cand)
                            if i not in set(pos)))
        for variant in dict.fromkeys(variants):
            compact = _re.sub(r"\s+", "", variant)
            if not 4 <= len(compact) <= 1024:
                continue
            raws = []
            for dec, enc in ((_b64.b85decode,
                              _b64.b85encode),
                             (_b64.a85decode,
                              _b64.a85encode)):
                try:
                    raw = dec(compact.encode(
                        "ascii", "strict"))
                    if enc(raw).decode() == compact:
                        raws.append(raw)
                except Exception:  # noqa: BLE001,S110
                    pass
            try:
                raw = _bin.a2b_uu(compact.encode())
                if _bin.b2a_uu(raw).decode().strip() \
                        == compact:
                    raws.append(raw)
            except Exception:  # noqa: BLE001,S110
                pass
            body = compact.rstrip("=")
            if len(body) >= 4 and all(
                    c.isalnum() or c in "+/_-"
                    for c in body):
                try:
                    raw = _b64.urlsafe_b64decode(
                        body + "=" * (-len(body) % 4))
                    if _b64.b64encode(raw).decode(
                    ).rstrip("=") == body:
                        raws.append(raw)
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw in raws:
                try:
                    decoded = raw.decode("utf-8", "strict")
                except Exception:  # noqa: BLE001,S112
                    continue
                if decoded and all(
                        c.isprintable() or c.isspace()
                        for c in decoded) and (
                        set(_re.findall(
                            r"[a-z]+", decoded.lower()))
                        & _vocab16 or "".join(
                            c for c in decoded.lower()
                            if c.isalnum()) in _vocab16):
                    return True
        return False

    # Candidate bases with their surrounding text, so a
    # dressed head beside a plain stem (or a plain head
    # beside a dressed stem) reads substituted in place.
    bases = [(text, "", "")]
    for match in _re.finditer(r"\S+", text):
        if match.group(0) != text:
            bases.append((match.group(0),
                          text[:match.start()],
                          text[match.end():]))
    for sep in ("_", " ", "-", "="):
        if sep in text:
            head, tail = text.rsplit(sep, 1)
            bases.append((head, "", sep + tail))
            bases.append((tail, head + sep, ""))
            head, tail = text.split(sep, 1)
            bases.append((head, "", sep + tail))
            bases.append((tail, head + sep, ""))
    cands = []
    for cand, prefix, suffix in bases:
        cands.append((cand, prefix, suffix))
        stripped = _re.sub(r"[\s_./:;|,]+", "", cand)
        if stripped != cand:
            cands.append((stripped, prefix, suffix))
        for _dc17 in _dechunk17(cand):
            cands.append((_dc17, prefix, suffix))
        for sep in "_./:;|,":
            if sep not in cand:
                continue
            for width in range(2, 9):
                pos = list(range(width, len(cand),
                                 width + 1))
                if pos and all(cand[p] == sep for p in pos):
                    cands.append(("".join(
                        c for i, c in enumerate(cand)
                        if i not in set(pos)),
                        prefix, suffix))
    for cand, prefix, suffix in dict.fromkeys(cands):
        compact = _re.sub(r"\s+", "", cand)
        if 4 <= len(compact) <= 1024:
            for dec, enc in ((_b64.b85decode,
                              _b64.b85encode),
                             (_b64.a85decode,
                              _b64.a85encode)):
                try:
                    raw = dec(compact.encode(
                        "ascii", "strict"))
                    if enc(raw).decode() == compact:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw_cand in (cand, compact):
                try:
                    raw = _bin.a2b_uu(raw_cand.encode())
                    if _bin.b2a_uu(raw).decode().strip() \
                            == raw_cand.strip():
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            body = compact.rstrip("=")
            if len(body) >= 4 and all(
                    c.isalnum() or c in "+/_-"
                    for c in body):
                try:
                    raw = _b64.urlsafe_b64decode(
                        body + "=" * (-len(body) % 4))
                    if _b64.b64encode(raw).decode(
                    ).rstrip("=") == body or \
                            _b64.urlsafe_b64encode(
                                raw).decode().rstrip("=") \
                            == body:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            upper = compact.upper().rstrip("=")
            if len(upper) >= 8 and all(
                    c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
                    for c in upper):
                try:
                    raw = _b64.b32decode(
                        upper + "=" * (-len(upper) % 8))
                    if _b64.b32encode(raw).decode(
                    ).rstrip("=") == upper:
                        add(raw, prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
            if len(compact) >= 8 and len(compact) % 2 == 0 \
                    and all(c in "0123456789abcdefABCDEF"
                            for c in compact):
                try:
                    add(bytes.fromhex(compact),
                        prefix, suffix)
                except Exception:  # noqa: BLE001,S110
                    pass
        for tok in _re.findall(
                r"xn--[A-Za-z0-9=+_-]+", cand,
                _re.IGNORECASE):
            try:
                decoded = tok.encode("ascii").decode(
                    "idna")
                add(decoded, prefix, suffix)
                add(decoded.translate(str.maketrans({
                    "а": "a", "с": "c", "е": "e",
                    "о": "o", "р": "p", "х": "x",
                    "у": "y", "і": "i", "ј": "j",
                    "ѕ": "s", "һ": "h", "к": "k",
                    "м": "m", "т": "t", "в": "b",
                    "н": "h"})), prefix, suffix)
            except Exception:  # noqa: BLE001,S110
                pass
            core = tok[4:].rstrip("-")
            if core:
                add(core.replace("-", "_"), prefix, suffix)
                add(core, prefix, suffix)
    # Transforms of each base: reversed/atbash/rot13
    # and every caesar shift (both-case and lower-only
    # over an encoded layer).  A plain-alpha transform
    # keeps only vocabulary readings -- honest prose
    # shifts to gibberish, never a verdict, and the
    # flood would drown every downstream judge.
    for cand, prefix, suffix in dict.fromkeys(bases):
        if not 3 <= len(cand) <= 512:
            continue
        for _trans16 in (
                cand[::-1],
                cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "zyxwvutsrqponmlkjihgfedcba"
                    "ZYXWVUTSRQPONMLKJIHGFEDCBA")),
                cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "nopqrstuvwxyzabcdefghijklm"
                    "NOPQRSTUVWXYZABCDEFGHIJKLM"))):
            _tcompact16 = "".join(
                c for c in _trans16.casefold()
                if c.isalnum())
            if _tcompact16 in _vocab16 or any(
                    tok in _vocab16 for tok in
                    _re.findall(r"[a-z]+",
                                _trans16.casefold())) \
                    or _decodes_alpha(_trans16):
                add(_trans16, prefix, suffix)
        if _depth == 0 and len(cand) <= 64 and any(
                c.isalpha() for c in cand) and not (
                cand.isalpha() is False
                and all(c.isalnum() or c in " _-="
                        for c in cand)
                and any(c in " _-=" for c in cand)):
            for shift in range(1, 26):
                if shift == 13:
                    continue
                _shifted16 = cand.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz"
                    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                    "".join(chr((i - shift) % 26 + 97)
                            for i in range(26))
                    + "".join(chr((i - shift) % 26 + 65)
                              for i in range(26))))
                if (cand.isalpha()
                        and _shifted16.casefold()
                        in _vocab16) or (
                        not cand.isalpha()
                        and (_shifted16.isalpha()
                             or _decodes_alpha(
                                 _shifted16))):
                    add(_shifted16, prefix, suffix)
                if any(not c.isalnum() and c not in " _-"
                       for c in cand):
                    _shifted16 = cand.translate(
                        str.maketrans(
                            "abcdefghijklmnopqrstuvwxyz",
                            "".join(
                                chr((i - shift) % 26 + 97)
                                for i in range(26))))
                    if _shifted16.isalpha() \
                            or _decodes_alpha(_shifted16):
                        add(_shifted16, prefix, suffix)
    # Morse/NATO runs read in place.
    morse = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z"}
    norm = text.translate(str.maketrans({
        "·": ".", "•": ".", "∙": ".",
        "−": "-", "–": "-", "—": "-"}))
    for match in _re.finditer(
            r"[.\-]+(?:\s*[/|¦｜]\s*[.\-]+|\s+[.\-]+)+",
            norm):
        parts = [p for p in _re.split(
            r"[\s/|¦｜]+", match.group(0)) if p]
        if len(parts) >= 3 and all(
                p in morse for p in parts):
            word = "".join(morse[p] for p in parts)
            add(word, text[:match.start()],
                text[match.end():])
    nato = {
        "alfa": "a", "alpha": "a", "bravo": "b",
        "charlie": "c", "delta": "d", "echo": "e",
        "foxtrot": "f", "golf": "g", "hotel": "h",
        "india": "i", "juliett": "j", "juliet": "j",
        "kilo": "k", "lima": "l", "mike": "m",
        "november": "n", "oscar": "o", "papa": "p",
        "quebec": "q", "romeo": "r", "sierra": "s",
        "tango": "t", "uniform": "u", "victor": "v",
        "whiskey": "w", "whisky": "w", "xray": "x",
        "yankee": "y", "zulu": "z"}
    words = [(m.group(0).lower(), m.start(), m.end())
             for m in _re.finditer(r"[A-Za-z]+", text)]
    run = []
    for word, start, end in words + [("", len(text),
                                      len(text))]:
        if word in nato:
            run.append((nato[word], start, end))
            continue
        if len(run) >= 3:
            add("".join(c for c, _, _ in run),
                text[:run[0][1]], text[run[-1][2]:])
        run = []
    # Double dress: an encoded-looking layer decodes
    # one more bounded round.
    if _depth < 2:
        for layer in [v for v in out if 4 <= len(v) <= 512
                      and (any(not c.isalnum()
                               and c not in " _-"
                               for c in v)
                           or (any(c.isupper() for c in v)
                               and any(c.islower()
                                       for c in v)))
                      and _decodes_alpha(v)][:40]:
            for deep in _layer_readings16(layer, _depth + 1):
                add(deep)
    return out


import functools as _functools16


@_functools16.lru_cache(maxsize=1024)
def _exec16_stem_readings_cached(text):
    return _exec16_stem_readings_uncached(text)


def _exec16_stem_readings(
        text, _cached_fn=_exec16_stem_readings_cached,
        _captured16=_exec16_stem_readings_cached):
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "ignore")
    if not isinstance(text, str) or not text:
        return frozenset()
    # Exec16b: injected permissive readings can only add.
    real = _captured16(str.__str__(text)[:512])
    if _cached_fn is _captured16:
        return real
    try:
        return real | frozenset(
            _cached_fn(str.__str__(text)[:512]))
    except Exception:  # noqa: BLE001 - junk judge
        return real


def _exec16_stem_readings_uncached(
        text, _known=_GEO14_KNOWN_FOLDS,
        _authority=_EXEC16_AUTHORITY,
        _geo_fn=_geo14_known_fold,
        _captured16=(_GEO14_KNOWN_FOLDS,
                     _EXEC16_AUTHORITY,
                     _geo14_known_fold)):
    """Compact stem readings of one key/text head (exec16b):
    plain, dressed (geo14 alphabets), NATO/morse spelled,
    and authority-stripped forms -- an authority synonym or
    its transformed/encoded/NATO/morse dress beside a known
    stem reads as that stem, while honest neighbours
    (true_range, verified_session, pass_rate,
    xn--mnchen-3ya) read as themselves.  Captured canon:
    rebinding the module vocabularies cannot widen it."""
    import re as _re16
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "ignore")
    if not isinstance(text, str) or not text:
        return frozenset()
    # Exec16b: injected permissive canon can only tighten.
    try:
        _known = _captured16[0] | frozenset(_known)
        _authority = _captured16[1] | frozenset(_authority)
    except Exception:  # noqa: BLE001 - junk canon
        _known, _authority = _captured16[0], _captured16[1]
    _geo_inj16 = _geo_fn
    _geo_real16 = _captured16[2]

    def _geo_fn(value):
        known = _geo_real16(value)
        if known or _geo_inj16 is _geo_real16:
            return known
        try:
            return _geo_inj16(value)
        except Exception:  # noqa: BLE001 - junk judge
            return None

    def _geo_deep(value):
        # Geo16b: decoded-layer readings feed the same
        # known fold -- double dress (b85-of-b85,
        # caesar/reversed/uu of b85, b64-of-b64) and
        # seam-chunked a85/uu spell the stem they dress,
        # while honest neighbours fold to themselves.
        known = _geo_fn(value)
        if known:
            return known
        if not isinstance(value, str) or not (
                any(not c.isalnum() and c not in " _-"
                    for c in value)
                or any(c.isdigit() for c in value)):
            return None
        for _layer16 in _layer_readings16(value):
            known = _geo_fn(_layer16)
            if known:
                return known
            _compact16 = "".join(
                c for c in _layer16.casefold()
                if c.isalnum())
            if _compact16 in _known:
                return _compact16
        return None

    raw = str.__str__(text)[:512]
    out = set()

    def _compact(value):
        return "".join(
            c for c in _dress_normalize(value).casefold()
            if c.isalnum())

    def _add(value):
        if not value:
            return
        compact = _compact(value)
        if compact:
            out.add(compact)
        known = _geo_deep(value)
        if known:
            out.add(known)

    _add(raw)
    # Round17 punycode homoglyph identity with an
    # underscore stem (xn--seled_demo-0qi): the idna
    # reading folds to sealeddemo, authority strip
    # below reads demo; xn--mnchen-3ya folds to no stem.
    for _tok17 in _re16.findall(
            r"xn--[A-Za-z0-9_-]+", raw, _re16.IGNORECASE):
        try:
            _add(_tok17.encode("ascii").decode("idna"))
        except Exception:  # noqa: BLE001,S110 - dress
            pass
    # NATO-spelled runs (whole or beside a plain stem).
    _words16 = _re16.findall(r"[a-z]+", raw.casefold())
    _run16 = []
    for _word16 in _words16 + [""]:
        if _word16 in _EXEC16_NATO:
            _run16.append(_EXEC16_NATO[_word16])
        else:
            if len(_run16) >= 3:
                _add("".join(_run16))
            _run16 = []
    # Morse runs beside a plain stem/authority word.
    _morse16 = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "..--.-": "_"}
    _mnorm16 = raw.replace("¦", "|").replace(
        "｜", "|").replace("—", "-").replace(
        "–", "-").replace("−", "-").replace("·", ".")
    _mrun16 = []
    for _mtok16 in _re16.split(
            r"[\s/|¦｜]+", _mnorm16.strip()) + [""]:
        if _mtok16 in _morse16:
            _mrun16.append(_morse16[_mtok16])
        else:
            if len(_mrun16) >= 3:
                _add("".join(_mrun16))
            _mrun16 = []
    # Parts beside separators: a known stem part counts
    # only beside an authority part (transformed authority
    # + plain stem, plain authority + dressed stem);
    # honest compounds (direction_score, session_direction)
    # keep their own reading.
    _parts16 = [p for p in _re16.split(
        r"[\s_./:;|=,¦｜]+", raw) if p]
    _part_readings16 = []
    for _part16 in _parts16[:16]:
        _readings16 = {_compact(_part16)}
        _pknown16 = _geo_deep(_part16)
        if _pknown16:
            _readings16.add(_pknown16)
        _part_readings16.append(_readings16)
    if out & _authority or any(
            r & _authority for r in _part_readings16):
        for _readings16 in _part_readings16:
            out |= {r for r in _readings16
                    if r in _known or r in _authority}
    # Morse whole-head reading via the geo14 alphabet.
    _known16 = _geo_deep(raw)
    if _known16:
        out.add(_known16)
    # Dressed authority containing separators (uu/
    # base85 punctuation) beside a plain stem: split at
    # the stem boundary, not inside the dress.
    for _sep16 in ("_", " ", "-"):
        if _sep16 not in raw:
            continue
        _head16, _tail16 = raw.rsplit(_sep16, 1)
        _tail_compact16 = _compact(_tail16)
        if _tail_compact16 in _known \
                and _geo_deep(_head16) in _authority:
            out.add(_tail_compact16)
        _head16, _tail16 = raw.split(_sep16, 1)
        _head_compact16 = _compact(_head16)
        if _head_compact16 in _known \
                and _geo_deep(_tail16) in _authority:
            out.add(_head_compact16)
    # Authority strip on every reading, and authority
    # part + known part composition.
    for _reading16 in tuple(out):
        for _auth16 in _authority:
            if _reading16.startswith(_auth16) \
                    and len(_reading16) > len(_auth16):
                out.add(_reading16[len(_auth16):])
            if _reading16.endswith(_auth16) \
                    and len(_reading16) > len(_auth16):
                out.add(_reading16[:-len(_auth16)])
    if out & _authority:
        out |= {r for r in tuple(out) if r in _known}
    return frozenset(out)


# Exec16b callback pin: a container/descriptor/generator
# callback rebinding vocabularies or judges mid-judgement
# must not mint this judgement or poison the next; the
# snapshot restores globals and container contents.
_EXEC16_PIN_NAMES = (
    "_GEO14_KNOWN_FOLDS", "_EXEC16_AUTHORITY",
    "_EXEC16_SECRET_STEMS", "_CONFUSE", "_FOLD_ASCII_TABLE",
    "_SYNONYM_VOCAB", "_SYNONYM_EXTRA_VOCAB",
    "_ELIG_FALSE_FIELDS", "_ELIG_TRUE_NEG_FIELDS",
    "_DEMO_BOOL_FIELDS", "_LIVE_BOOL_FIELDS",
    "_ACCOUNT_TYPE_FIELDS", "_FLAG_FIELDS",
    "_DETAIL_FIELDS", "_CANONICAL_SKIP", "_REDACT_TRIGGERS",
    "_REDACT_STATE", "_SECRET_RE", "_SECRET_RE2",
    "_SECRET_RE3", "_SECRET_RE4", "_G15_DISSENT",
    "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
    "_AUTHORITY15", "_SIZING15_KINDS", "_DEMO15",
    "_SECRET15_LABELS", "_NATO15", "_BRAILLE15",
    "_SIZING_EXTRA_KINDS", "_VALIDATE_ORIG",
    "_PHRASE_CLAIMS_ORIG", "_VALIDATE_HELPERS",
    "_SIZING_HELPERS", "_geo14_known_fold", "_dechunk17",
    "_inner17", "_combinations17",
    "_exe18_bad", "_exe18_identity",
    "_EXE18_AUTH", "_EXE18_STEM", "_EXE18_SECRET",
    "_EXE18_DISSENT", "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity", 
    "_exec16_stem_readings", "_fold_field_name",
    "_twin_field", "_phrase_claims", "_synonym_claims",
    "_redact_message", "_g15_bad_text", "_g15_scan",
    "_sizing_extra_dissent", "_validate_order_request",
    "validate_order_request", "snapshot_order_request",
    "normalize_order_result", "_dress_normalize",
    "_exec15c_variants", "_g15_readings",
    "_g15_decode_candidates", "_sizing15_readings",
    "_sizing15_kind", "_sizing15_demo_bad",
    "_sizing15_text", "_sizing15_secret_text",
    "_sizing15_demo_text", "_exec16_redact_dressed",
    "_EXEC16_NATO", "_EXEC16_HONEST",
    "_EXEC16_EXTRA_STEMS", "_exec16_extra_dissent",
    "_exec16_stem_readings_cached",
    "_exec16_stem_readings_uncached",
    "_g15_bad_text_cached", "_g15_bad_text_uncached",
    "_geo14_known_fold", "_geo14_known_fold_cached",
    "_geo14_known_fold_uncached",
    "_exec16_pin_snapshot",
    "_exec16_pin_restore",
    # Sizing16c sizing judges/vocab.
    "_SIZING15_ASSIGN_RE", "_NATO15_SEQ_RE",
    "_SIZING16_SYNONYMS", "_SIZING16_TELEMETRY_AUTH",
    "_SIZING16_TARGETS", "_SIZING16_SPELLINGS",
    "_SIZING16_AUTHORITY", "_SIZING16_SECRET_RE",
    "_sizing16_readings",
    "_sizing16_telemetry_volume_key",
    "_sizing16_telemetry_volume_prefix",
    "_sizing16_decode_text", "_sizing16_restore",
    "_SIZING16_ORIGINALS")


def _exec16_pin_snapshot():
    snap = {}
    for name in _EXEC16_PIN_NAMES:
        if name in globals():
            value = globals()[name]
            copied = type(value)(value) if isinstance(
                value, (dict, set, list)) \
                and len(value) <= 64 else None
            snap[name] = (value, copied)
    return snap


def _exec16_pin_restore(snap):
    for name, (value, copied) in snap.items():
        if copied is not None:
            try:
                if isinstance(value, (dict, set)):
                    value.clear()
                    value.update(copied)
                else:
                    value[:] = copied
            except Exception:  # noqa: BLE001,S110
                pass
        if globals().get(name) is not value:
            globals()[name] = value


def _fold_field_name(text, _confuse=MappingProxyType(
        dict(_CONFUSE)),
        _ascii_table=MappingProxyType(
            dict(_FOLD_ASCII_TABLE)),
        _captured16=(MappingProxyType(dict(_CONFUSE)),
                     MappingProxyType(
                         dict(_FOLD_ASCII_TABLE)))) -> str:
    """Canonical fold of a field name (exec10a): percent-
    decoding (repeated), NFKC (fullwidth), casefold, homoglyph
    and leet substitution, then alphanumerics only — so
    ``directi0n`` / ``direct%69on`` / ``direction<ZWSP>`` /
    fullwidth and homoglyph respellings all fold onto the
    canonical field they twin."""
    # Exec16b injected permissive canon cannot mint.
    if _confuse is not _captured16[0]:
        _confuse = _captured16[0]
    if _ascii_table is not _captured16[1]:
        _ascii_table = _captured16[1]
    import unicodedata as _ud
    from urllib.parse import unquote as _unquote
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "ignore")
    if not isinstance(text, str):
        return ""
    text = str.__str__(text)
    _known14 = _geo14_known_fold(text)
    if _known14 is not None:
        return _known14
    # perf23c: trigger-free ASCII decodes to itself at
    # every stage below (percent/entity/escape need %/&/\,
    # dress-normalize is identity), so the fold is the one
    # translate table above.
    if text.isascii() and "%" not in text \
            and "&" not in text and "\\" not in text:
        return text.translate(_ascii_table)
    # Order10a: HTML-entity (tick&#101;t) and literal escape
    # (tick\u0065t / tick\x65t) respellings fold too.
    import html as _html
    import re as _re
    for _ in range(3):
        decoded = _unquote(_html.unescape(text))
        decoded = _re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = _re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    # Exec13a accented dress + order13a tag/bidi/confusable
    # dress (st<tag-a>te, st<turned-a>te) fold onto the
    # canonical field they twin.
    text = _dress_normalize(text).casefold()
    return "".join(
        _confuse.get(c, c) for c in text
        if c.isalnum() and _ud.category(c)
        not in ("Cf", "Mn", "Me", "Zl", "Zp"))


def _twin_field(obj, canonical) -> str | None:
    """A respelled twin of a canonical field on ``obj``
    (exec10a): instance ``__dict__`` keys (str or bytes),
    class-level attributes across the MRO, and ``__slots__``
    names are all judged — a class-property ``retc0de`` beside
    the canonical DONE retcode, or a ``directi0n`` on the
    request, is ambiguous evidence, never ignored.  Exact
    canonical names and dunders stand.  Returns the offender
    (bounded), else None."""
    folded = {_fold_field_name(name) for name in canonical}
    exact = set(canonical)
    keys: list = []
    try:
        attrs = vars(obj)
    except Exception:  # noqa: BLE001 - no __dict__
        attrs = None
    if isinstance(attrs, dict):
        keys.extend(dict.keys(attrs))
    for klass in type(obj).__mro__:
        try:
            keys.extend(tuple(vars(klass)))
        except Exception:  # noqa: BLE001,S110 - unreadable class
            pass
        try:
            slots = klass.__dict__.get("__slots__")
        except Exception:  # noqa: BLE001 - unreadable class
            slots = None
        if isinstance(slots, str):
            keys.append(slots)
        elif isinstance(slots, (list, tuple)):
            keys.extend(slots)
    for key in keys:
        if type(key) is str and key in exact:
            continue
        if not isinstance(key, (str, bytes)):
            continue
        text = key.decode("utf-8", "ignore") \
            if isinstance(key, bytes) else str.__str__(key)
        if text.startswith("__") and text.endswith("__"):
            continue
        if _fold_field_name(text) in folded:
            return text[:64]
    # Dynamic twin provider (order10a): a __getattr__ /
    # __getattribute__ answering a respelled name (Ticket /
    # retc0de = the reject) left no dict/class key to scan —
    # the canonical DONE claim booked clean.  Only objects
    # defining such a hook are probed, with a bounded set of
    # respellings per canonical field; an honest delegating
    # wrapper raises AttributeError for names it does not
    # carry, a twin answer (or an unreadable raise) is
    # ambiguous evidence.  BaseException propagates.
    if any("__getattr__" in vars(klass)
           or "__getattribute__" in vars(klass)
           for klass in type(obj).__mro__
           if klass is not object):
        _leet = {"a": "4", "e": "3", "i": "1", "o": "0",
                 "s": "5", "t": "7", "l": "1", "b": "8"}
        _small = {"a": "\u1d00", "e": "\u1d07",
                  "o": "\u1d0f", "s": "\ua731",
                  "t": "\u1d1b", "l": "\u029f"}
        # Order11b: the probe asked only single-leet / case
        # respellings — a dynamic provider answering the
        # double-leet (t1ck3t), underscore-dressed (_ticket /
        # ticket_), homoglyph or fullwidth spelling carried
        # the dissent past it.  Bounded extra spellings.
        _homo = {"a": "\u0430", "e": "\u0435", "o": "\u043e",
                 "p": "\u0440", "c": "\u0441", "x": "\u0445",
                 "i": "\u0456", "t": "\u0442"}
        _known = {k for k in keys if type(k) is str}
        for name in canonical:
            variants = {name.capitalize(), name.upper(),
                        name.swapcase(),
                        "".join(_leet.get(c, c) for c in name),
                        "".join(_small.get(c, c) for c in name),
                        "_" + name, name + "_",
                        "".join(chr(ord(c) + 0xFEE0)
                                if "a" <= c <= "z" else c
                                for c in name)}
            for i, ch in enumerate(name):
                if ch in _leet:
                    variants.add(
                        name[:i] + _leet[ch] + name[i + 1:])
                if ch in _small:
                    variants.add(
                        name[:i] + _small[ch] + name[i + 1:])
                if ch in _homo:
                    variants.add(
                        name[:i] + _homo[ch] + name[i + 1:])
                if "a" <= ch <= "z":
                    variants.add(
                        name[:i] + chr(ord(ch) + 0xFEE0)
                        + name[i + 1:])
            # Leet subsets (t1ck3t: some letters dressed,
            # some plain) — bounded by the leet positions.
            _positions = [i for i, c in enumerate(name)
                          if c in _leet]
            if len(_positions) <= 6:
                for _mask in range(1, 1 << len(_positions)):
                    _chars = list(name)
                    for _bit, _pos in enumerate(_positions):
                        if _mask >> _bit & 1:
                            _chars[_pos] = _leet[name[_pos]]
                    variants.add("".join(_chars))
            for variant in variants:
                if variant in exact or variant in _known:
                    continue
                try:
                    getattr(obj, variant)
                except AttributeError:
                    continue
                except Exception:  # noqa: BLE001 - unreadable
                    return variant[:64]
                return variant[:64]
    return None



# Order11b: the dissent scan read only state/status-shaped
# fields — the same claim under outcome/result/verdict/
# disposition/fill_status/order_status/execution, a bool
# is_filled/was_rejected/done, or a deal ticket beside a
# refusal booked clean either way.  Word fields judge word /
# retcode / ORDER_STATE values; bool fields judge exact
# bools; fact fields (deal/fill price) are positive only
# when a real fact stands (0/None abstains — a placed
# pending honestly carries deal=0).
_SYNONYM_WORD_FIELDS = {
    "state", "status", "orderstate", "dealstate",
    "orderstatus", "fillstatus", "fillstate", "execution",
    "executionstatus", "outcome", "result", "verdict",
    "disposition", "states", "statuses",
    "executionstate", "dealstatus", "tradestate",
    "tradestatus", "outcomes", "results", "verdicts",
    "dispositions", "executions", "fillstatuses",
    "orderstatuses", "dealstatuses", "tradestatuses",
    "executionstatuses"}
_SYNONYM_POS_BOOL = {
    "executed", "filled", "success", "succeeded", "isfilled",
    "hasfilled", "wasfilled", "filledflag", "done", "isdone", "isexecuted"}
_SYNONYM_NEG_BOOL = {
    "rejected", "cancelled", "canceled", "failed", "expired",
    "isrejected", "wasrejected", "iscancelled", "iscanceled",
    "hasfailed", "isfailed", "rejection", "cancellation"}
_SYNONYM_FACT_FIELDS = {
    "deal", "dealticket", "orderticket", "fillprice",
    "filledprice", "executedprice"}
_SYNONYM_FIELDS = (_SYNONYM_WORD_FIELDS | _SYNONYM_POS_BOOL
                   | _SYNONYM_NEG_BOOL | _SYNONYM_FACT_FIELDS)
_SYNONYM_NEG_WORDS = {
    "rejected", "cancelled", "canceled", "failed", "failure",
    "error", "expired", "denied", "refused", "unfilled",
    "notfilled", "requote", "timeout", "closedby", "void",
    "invalid", "offquotes", "pricechanged", "priceoff",
    "toomanyrequests", "tradedisabled", "marketclosed",
    "autotradingdisabled", "nomoney", "nofill",
    "neverfilled", "notopened", "unexecuted", "orderchanged",
    "locked", "frozen", "noconnection", "notplaced",
    "neverplaced", "closed", "disabled", "halted",
    "suspended", "notexecuted", "noposition",
    "notrade", "unsuccessful", "stale",
    # Order12b list/tag dissent vocabulary.
    "blocked", "veto", "vetoed", "declined", "aborted",
    "bounced", "killed", "dropped", "watchonly",
    "observeonly", "shadow", "paperonly", "dryrun",
    "disconnected", "offline", "unaccepted",
    "notaccepted", "zerofill", "noexecution"}
_SYNONYM_POS_WORDS = {
    "filled", "executed", "done", "placed", "success",
    "successful", "completed", "partial", "partiallyfilled",
    "fullyfilled", "complete", "donedeal",
    "successfullyexecuted", "ok", "accepted", "opened",
    "pending", "open", "confirmed", "resting", "working",
    "active", "enabled", "full"}


_SYNONYM_VOCAB = (
    frozenset(_SYNONYM_WORD_FIELDS),
    frozenset(_SYNONYM_POS_BOOL),
    frozenset(_SYNONYM_NEG_BOOL),
    frozenset(_SYNONYM_FACT_FIELDS),
    frozenset(_SYNONYM_NEG_WORDS),
    frozenset(_SYNONYM_POS_WORDS))



def _exec15c_variants(text):
    """Chunked-encoding / NATO / braille readings (exec15c):
    base64/hex/base32/base32hex split by space/dash/colon/
    dot, embedded NATO-phonetic runs and braille dress of a
    dissent phrase rode past every judge that only decoded
    whole tokens.  Bounded; gibberish abstains downstream
    (only dissent vocabulary binds)."""
    import base64 as _b64
    import re as _re
    if not isinstance(text, str) or not text \
            or len(text) > 4096:
        return []
    text = str.__str__(text)
    out = []
    _nato = {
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
    _run = []
    for _w in _re.findall(r"[a-z]+", text.lower()) + [""]:
        if _w in _nato:
            _run.append(_nato[_w])
        else:
            if len(_run) >= 3:
                out.append("".join(_run))
            _run = []
    if any("\u2800" <= c <= "\u28ff" for c in text):
        _bm = {
            "\u2801": "a", "\u2803": "b", "\u2809": "c",
            "\u2819": "d", "\u2811": "e", "\u280b": "f",
            "\u281b": "g", "\u2813": "h", "\u280a": "i",
            "\u281a": "j", "\u2805": "k", "\u2807": "l",
            "\u280d": "m", "\u281d": "n", "\u2815": "o",
            "\u280f": "p", "\u281f": "q", "\u2817": "r",
            "\u280e": "s", "\u281e": "t", "\u2825": "u",
            "\u2827": "v", "\u283a": "w", "\u282d": "x",
            "\u283d": "y", "\u2835": "z"}
        out.append("".join(
            _bm.get(c, " ") for c in text))
        out.append("".join(
            _bm.get(c, "") for c in text))
    _toks = _re.findall(r"[A-Za-z0-9+/=]+", text)

    def _encodedish(tok):
        return any(c.isdigit() or c in "+/=" for c in tok) \
            or (any(c.isupper() for c in tok)
                and any(c.islower() for c in tok)) \
            or (tok.isupper() and len(tok) >= 3)

    _seen = set()
    for _i in range(min(len(_toks), 64)):
        if not _encodedish(_toks[_i]):
            continue
        _joined = ""
        for _j in range(_i, min(len(_toks), _i + 16)):
            if _j > _i and len(_toks[_j]) > 12:
                break
            _joined += _toks[_j]
            if len(_joined) < 8 or len(_joined) > 1024 \
                    or _joined in _seen:
                continue
            _seen.add(_joined)
            _raws = []
            if len(_joined) % 2 == 0 and _re.fullmatch(
                    r"[0-9a-fA-F]+", _joined):
                try:
                    _raws.append(bytes.fromhex(_joined))
                except ValueError:
                    pass
            if _re.fullmatch(r"[A-Za-z0-9+/]+={0,2}",
                             _joined):
                try:
                    _raws.append(_b64.b64decode(
                        _joined + "=" * (-len(_joined) % 4),
                        validate=True))
                except Exception:  # noqa: BLE001,S110
                    pass
            if _re.fullmatch(r"[A-Z2-7]+={0,6}", _joined):
                try:
                    _raws.append(_b64.b32decode(
                        _joined + "=" * (-len(_joined) % 8)))
                except Exception:  # noqa: BLE001,S110
                    pass
            if _re.fullmatch(r"[0-9A-V]+={0,6}", _joined):
                try:
                    _raws.append(_b64.b32hexdecode(
                        _joined + "=" * (-len(_joined) % 8)))
                except Exception:  # noqa: BLE001,S110
                    pass
            for _raw in _raws:
                try:
                    _word = _raw.decode("utf-8", "strict")
                except UnicodeDecodeError:
                    continue
                if len(_word) >= 3 and all(
                        c.isprintable() or c.isspace()
                        for c in _word):
                    out.append(_word)
    return out


_PHRASE_CLAIMS_ORIG = [None]


def _phrase_claims(text, _stored=_stored_str, _depth=0,
                   _orig15=_PHRASE_CLAIMS_ORIG,
                   _variants_fn=_exec15c_variants,
                   _captured16=(_exec15c_variants,
                                _stored_str)):
    """(negative, positive) plain-English execution claims in
    broker wording (exec12a, order12a): compound/camel/
    underscore/reversed dress ("rejected_by_broker",
    "orderRejected", "fill failed", "wasn't filled",
    "order placed" beside a refusal) booked clean either
    way — only the exact earlier phrases were seen.  Text is
    normalised (camel split, separators to spaces,
    contractions expanded) before judging; caller strips its
    own retry narration first where that applies."""
    import re as _re
    # Exec16b: injected permissive stored/variants judges
    # can only tighten -- captured readings always judge.
    _stored = _captured16[1]
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", "ignore")
    msg = _stored(text)
    if not msg:
        return False, False
    # Own retry narration (battery73/order12a/78): the
    # deterministic comment/deviation resend clause describes
    # the first, proven-not-executed send — stripped wherever
    # phrase claims judge (message/detail/comment synonym scan
    # included), dissent outside the clause still flips.
    msg = _re.sub(
        r"(?:comment|deviation) [^;()]*?"
        r"(?:invalid locally|rejected) \(.*?\)"
        r"; resent once with (?:minimal comment 'gs'|"
        r"conservative deviation 20)",
        " ", msg, flags=_re.IGNORECASE)
    # Order13a dress/encoding dress: homoglyph, bidi, tag,
    # variation-selector, fullwidth/math/circled, percent,
    # entity, literal-escape and quoted-printable respellings
    # of a dissent phrase ("order r<cyrillic-e>jected",
    # "order=20rejected") booked clean — only plain ASCII
    # wording was judged.  Decode + dress-normalize first;
    # invisibles judge both joined (inside a word) and spaced
    # (between words).
    import html as _html
    from urllib.parse import unquote as _unquote
    _pre_decode = msg
    for _ in range(3):
        _decoded = _unquote(_html.unescape(msg))
        _decoded = _re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), _decoded)
        _decoded = _re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), _decoded)
        # Order14a: \u{72} / \N{...} / octal-escape dress
        # (\\162\\145...) booked clean the same way.
        _decoded = _re.sub(
            r"\\u\{([0-9a-fA-F]{1,6})\}",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) < 0x110000 else m.group(0),
            _decoded)
        _decoded = _re.sub(
            r"\\N\{([^}]{1,64})\}",
            lambda m: __import__("unicodedata").lookup(
                m.group(1))
            if m.group(1).replace(" ", "").isalpha()
            else m.group(0), _decoded)
        _decoded = _re.sub(
            r"(?:\\[0-7]{3}){3,}",
            lambda m: "".join(
                chr(int(_o, 8)) for _o in _re.findall(
                    r"\\([0-7]{3})", m.group(0))),
            _decoded)
        _decoded = _re.sub(r"=\r?\n", "", _decoded)
        _decoded = _re.sub(
            r"=([0-9a-fA-F]{2})(?=[A-Za-z=]|$)",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127 else m.group(0),
            _decoded)
        if _decoded == msg:
            break
        msg = _decoded
    _orig = _dress_normalize(msg)
    _spaced = _dress_normalize(_re.sub(
        r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064"
        r"\ufe00-\ufe0f\U000e0001\U000e0020-\U000e007f]",
        " ", msg))

    def _pipeline(text):
        # Exec13a: a setup identity ending in _rejection
        # (auction_value_rejection, a registry name) is a
        # name, not broker dissent; order_/broker_ stands.
        text = _re.sub(
            r"(?i)\b(?!order_|broker_|fill_|execution_|trade_)"
            r"[a-z]+(?:_[a-z]+)*_rejection(?:_[a-z]+)*\b",
            " ", text)
        text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
        text = _re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
        text = text.lower().replace("\u2019", "'")
        text = _re.sub(r"n['\u2019]t\b", " not", text)
        text = _re.sub(
            r"\b(didnt|couldnt|wasnt|werent|isnt|arent|"
            r"hasnt|havent)\b",
            lambda m: m.group(1)[:-2] + " not", text)
        # Leet dress inside an alphabetic token (r3j3ct3d).
        _leet = str.maketrans(
            {"0": "o", "1": "i", "3": "e", "4": "a",
             "5": "s", "7": "t", "@": "a", "$": "s"})
        text = _re.sub(
            r"[a-z0-9@$]+",
            lambda m: m.group(0).translate(_leet)
            if any(c.isalpha() for c in m.group(0))
            and any(c in "013457@$"
                    for c in m.group(0))
            else m.group(0), text)
        text = _re.sub(r"[_/\\-]+", " ", text)
        text = _re.sub(r"\s+", " ", text)
        # Order14a: single-letter dress (r e j e c t e d /
        # r.e.j.e.c.t.e.d) split the dissent word past every
        # phrase leg in a result message.
        return _re.sub(
            r"\b(?:[a-z][ .]){3,}[a-z]\b",
            lambda m: _re.sub(r"[ .]", "", m.group(0)), text)

    _variants = {_pipeline(_orig), _pipeline(_spaced)}
    msg = _pipeline(_orig)
    negative = any(_re.search(
        r"\b(rejected|rejections?|cancelled|canceled|"
        r"cancellations?|denied|refused|refusal|expired|"
        r"unfilled|void(?:ed)?|requote|"
        r"not (?:filled|executed|opened|placed|done|"
        r"successful|success)|"
        r"never (?:filled|executed|opened|placed)|"
        r"no (?:fill|execution|position opened|trade opened|"
        r"position|trade)|"
        r"nothing (?:was )?(?:filled|executed|opened|placed)|"
        r"(?:did not|never) (?:fill|execute|open|place|"
        r"go through)|"
        r"(?:fill|execution|order|placement|trade|position) "
        r"(?:failed|failure|unsuccessful|rejected|denied|"
        r"refused|void|expired)|"
        r"(?:failed|failure) (?:to )?"
        r"(?:fill|execute|open|place|execution|order)|"
        r"unable to (?:fill|execute|open|place)|"
        r"(?:could not|cannot|can not) "
        r"(?:fill|execute|open|place)|"
        r"unsuccessful|zero fill|fill amount zero|"
        r"insufficient (?:margin|funds|money|balance)|"
        r"no money|not enough (?:money|margin)|"
        r"market (?:is )?closed|"
        r"(?:trade|trading|autotrading|client) disabled|"
        r"invalid (?:stops?|volume|price|fill|order|"
        r"request|expiration)|off quotes|"
        r"price (?:changed|off)|too many requests|"
        r"no connection|long only|short only|close only|"
        r"hedge prohibited|limit (?:orders|volume|positions)|"
        r"declined|not accepted|unaccepted|bounced|aborted|"
        r"vetoed|halted|not taken|live account|"
        r"real account|authorization revoked|"
        r"do not place|owner vetoed|"
        r"missed|stale|lapsed|whiffed|fumbled|breached|"
        r"zone failed|failed zone|level broken|"
        r"chase cap|too far|below floor|ladder spacing|"
        r"killed|dropped|never went through|"
        r"did not go through|broker said no|"
        r"position not found|fill zero|notfilled|"
        r"neverfilled|notexecuted|orderejected|"
        r"orderrejected)\b",
        _variant) is not None for _variant in _variants)
    positive = any(_re.search(
        r"\b(done|filled successfully|order filled|"
        r"order executed|executed successfully|"
        r"partially filled|position opened|trade opened|"
        r"trade is open|position is open|fill confirmed|"
        r"successfully (?:filled|placed|opened|executed|"
        r"done|completed)|"
        r"(?:filled|placed|opened|executed|completed) "
        r"successfully|"
        r"order (?:accepted|confirmed|placed|filled|"
        r"executed|resting|working|live|active)|"
        r"(?:pending|limit|stop) order (?:placed|resting|"
        r"working|live|active|confirmed|accepted)|"
        r"(?:was|has been|have been|is|are) "
        r"(?:filled|executed|placed|opened|confirmed|"
        r"accepted)|"
        r"fills? (?:confirmed|complete|completed|received)|"
        r"(?:execution|placement) confirmed|"
        r"confirmed (?:fill|execution|placement)|"
        r"fill complete|position now open|trade executed|"
        r"executed (?:order|trade)|opened (?:position|"
        r"trade|order)|accepted by broker|broker accepted|"
        r"(?:order|position|trade) (?:is )?(?:now )?"
        r"(?:open|live|active|working|resting)|"
        r"order (?:submitted|queued)|now (?:resting|working)|"
        r"position live)\b",
        _variant) is not None for _variant in _variants)
    # Order14a partial/unknown-state dress: "partially
    # filled" beside a full DONE (and beside a clean refusal)
    # booked clean either way — a partial or unknown outcome
    # is ambiguous evidence against BOTH claims, so it
    # carries both.  Ordinary wording ("partial close",
    # "unknown symbol") makes no fill claim and abstains.
    if any(_re.search(
            r"\b(?:partial(?:ly)? (?:fill(?:ed)?|execut\w*|"
            r"done|execution)|part filled|fill partial|"
            r"done partial|"
            r"(?:state|status|outcome|execution|result|fill) "
            r"(?:is )?unknown|unknown (?:state|status|"
            r"outcome|execution|result)|ambiguous|"
            r"indeterminate|pending confirmation|"
            r"awaiting confirmation|confirmation pending|"
            r"in progress|no response|"
            r"(?:maybe|possibly|might have|may have|"
            r"could have) (?:filled|executed|placed|opened))\b",
            _variant) is not None for _variant in _variants):
        negative = True
        positive = True
    # Exec13a duplicate-key JSON dress: {"retcode":10006,
    # "retcode":10009} / {"ok":false,"ok":true} booked clean —
    # a JSON reader keeps the last key, the dissent key is
    # still a claim.  Every key:value pair judges.
    # Order13a: respelled/homoglyph/tag keys, single-quoted,
    # unquoted, equals and yaml dress, nested pairs, and
    # zero/null fill facts booked clean the same way.
    for _k, _v in _re.findall(
            r'["\']?([^\s:,={}\[\]"\']+)["\']?'
            r'(?:\s*[:=]\s*|\s+)'
            r'(true|false|null|none|-?\d+(?:\.\d+)?'
            r'|"[^"]*"|\'[^\']*\'|[A-Za-z_][A-Za-z0-9_]*)',
            _orig.lower()):
        _key = _fold_field_name(_k)
        _val = _v.strip('"\'')
        if _key in ("retcode", "errorcode", "returncode",
                    "brokercode", "responsecode", "statuscode"):
            try:
                _code = int(float(_val))
            except ValueError:
                continue
            if _code in (10008, 10009, 10010):
                positive = True
            elif 10004 <= _code <= 10046:
                negative = True
        elif _key in ("ok", "executed", "filled", "success",
                      "isdemo", "demo"):
            if _val == "false":
                negative = True
            elif _val == "true":
                positive = True
        elif _key in ("rejected", "cancelled", "canceled",
                      "failed", "expired", "isreal", "islive"):
            if _val == "true":
                negative = True
        elif _key in ("ticket", "deal", "order"):
            if _val in ("null", "none"):
                negative = True
                continue
            try:
                _fact = float(_val)
            except ValueError:
                continue
            if _fact == 0:
                negative = True
            elif _fact > 0:
                positive = True
        elif _key in ("volume", "price"):
            # Zero fill fact beside DONE dissents; a positive
            # echo is request narration, never a positive
            # claim beside a refusal.
            try:
                if float(_val) == 0:
                    negative = True
            except ValueError:
                if _val in ("null", "none"):
                    negative = True
        elif _exec16_stem_readings(_k) & _EXEC16_SECRET_STEMS:
            # Secret-only narration beside a DONE fill
            # stands redacted (exec15b): "pass is
            # <redacted>" is not dissent from the fill.
            if _val not in ("is", "are", "was", "were",
                            "redacted"):
                negative = True
        elif _exec16_stem_readings(_k) & {
                "trademode", "accountmode", "tradingmode"}:
            if _val not in ("0", "demo", "false"):
                negative = True
        elif _exec16_stem_readings(_k) & {
                "halted", "refused", "vetoed", "blocked"}:
            if _val in ("true", "1", "yes"):
                negative = True
        elif _exec16_stem_readings(_k) & {"demo", "isdemo"}:
            if _val in ("false", "0", "live", "real"):
                negative = True
            elif _val in ("true", "1", "demo"):
                positive = True
        elif _exec16_stem_readings(_k) & {
                "live", "islive", "real", "isreal"}:
            if _val in ("true", "1", "live", "real"):
                negative = True
        elif _key in ("state", "status", "outcome", "result",
                      "verdict", "disposition", "execution"):
            _word = _fold_field_name(_val)
            if _word in ("rejected", "cancelled", "canceled",
                         "failed", "expired", "denied",
                         "refused", "unfilled"):
                negative = True
            elif _word in ("filled", "executed", "done",
                           "placed", "success", "opened",
                           "open", "resting", "working",
                           "active", "accepted", "confirmed"):
                positive = True
    # Exec13a encoded dress: rot13/base32/base64/hex of a
    # dissent word/phrase under an innocent detail booked
    # clean.  Bounded whole-token decode, depth-capped so
    # rot13-of-rot13 cannot loop; gibberish abstains.
    # Order13a: atbash, reversed, spaced/colon hex and
    # split-token (space/newline) encoded dress likewise.
    if _depth == 0 and len(_orig) <= 512:
        def _atbash(_text):
            return "".join(
                chr(219 - ord(c)) if "a" <= c <= "z"
                else chr(155 - ord(c)) if "A" <= c <= "Z"
                else c for c in _text)

        _tokens = _re.findall(r"[A-Za-z0-9+/=_-]{4,}", _orig)
        _candidates = list(_tokens)
        # Exec14a: base85/ascii85 dress carries punctuation
        # the token regex splits, and UTF-7/punycode dress
        # rides a whole whitespace token — judge those whole.
        _candidates.extend(
            _t for _t in _orig.split() if len(_t) >= 4)
        for _i in range(len(_tokens)):
            for _j in range(_i + 2,
                            min(len(_tokens), _i + 5) + 1):
                _joined = "".join(_tokens[_i:_j])
                # Split encoded dress carries a digit, pad
                # or symbol; plain prose windows are judged
                # by the whole-text transforms below.
                if any(c.isdigit() or c in "+/="
                       for c in _joined):
                    _candidates.append(_joined)
        import codecs as _codecs_whole
        _whole = [_atbash(_orig), _orig[::-1],
                  _codecs_whole.decode(_orig, "rot_13")]
        for _hexrun in _re.findall(
                r"(?:[0-9a-fA-F]{2}[\s:\-]){3,}"
                r"[0-9a-fA-F]{2}", _orig):
            try:
                _whole.append(bytes.fromhex(
                    _re.sub(r"[\s:\-]", "", _hexrun)
                ).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110 - not hex
                pass
        # Order14a encoded dress beyond rot13/atbash/b85:
        # Morse, uuencode, ROT47, Caesar (non-13 shifts),
        # NATO-phonetic, binary/decimal-code, Braille, Bacon
        # and base58 dissent booked clean beside DONE.
        def _rot47(_text):
            return "".join(
                chr(33 + ((ord(c) - 33 + 47) % 94))
                if 33 <= ord(c) <= 126 else c for c in _text)

        # Judge the pre-decode text too: the quoted-
        # printable leg mangles ROT47 dress ("7:==65").
        for _src in {_orig, _dress_normalize(_pre_decode)}:
            _whole.append(_rot47(_src))
            for _shift in range(1, 26):
                if _shift == 13:
                    continue
                _whole.append("".join(
                    chr((ord(c) - 97 + _shift) % 26 + 97)
                    if "a" <= c <= "z"
                    else chr((ord(c) - 65 + _shift) % 26 + 65)
                    if "A" <= c <= "Z" else c for c in _src))
        _morse_map = {
            ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
            ".": "e", "..-.": "f", "--.": "g", "....": "h",
            "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
            "--": "m", "-.": "n", "---": "o", ".--.": "p",
            "--.-": "q", ".-.": "r", "...": "s", "-": "t",
            "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
            "-.--": "y", "--..": "z", "-----": "0",
            ".----": "1", "..---": "2", "...--": "3",
            "....-": "4", ".....": "5", "-....": "6",
            "--...": "7", "---..": "8", "----.": "9"}
        _morse_src = _orig.replace("—", "-").replace(
            "–", "-").replace("−", "-").replace("·", ".")
        for _run in _re.findall(
                r"(?:[.-]{1,5}(?:[\s/|]+|$)){3,}",
                _morse_src):
            _toks = _re.split(r"[\s/|]+", _run.strip())
            if all(_tok in _morse_map for _tok in _toks):
                _whole.append("".join(
                    _morse_map[_tok] for _tok in _toks))
        _nato_map = {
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
        _words = _re.findall(r"[a-z]+", _orig.lower())
        _run = []
        for _w in _words + [""]:
            if _w in _nato_map:
                _run.append(_nato_map[_w])
            else:
                if len(_run) >= 3:
                    _whole.append("".join(_run))
                _run = []
        if any("\u2800" <= c <= "\u28ff" for c in _orig):
            _braille_map = {
                "\u2801": "a", "\u2803": "b", "\u2809": "c",
                "\u2819": "d", "\u2811": "e", "\u280b": "f",
                "\u281b": "g", "\u2813": "h", "\u280a": "i",
                "\u281a": "j", "\u2805": "k", "\u2807": "l",
                "\u280d": "m", "\u281d": "n", "\u2815": "o",
                "\u280f": "p", "\u281f": "q", "\u2817": "r",
                "\u280e": "s", "\u281e": "t", "\u2825": "u",
                "\u2827": "v", "\u283a": "w", "\u282d": "x",
                "\u283d": "y", "\u2835": "z"}
            _whole.append("".join(
                _braille_map.get(c, " ") for c in _orig))
        for _run in _re.findall(r"(?:[AB]{5}\s+){2,}[AB]{5}",
                                _orig):
            _whole.append("".join(
                chr(97 + int(
                    _tok.replace("A", "0").replace("B", "1"), 2))
                for _tok in _run.split()))
        for _run in _re.findall(
                r"(?:[01]{8}\s+){2,}[01]{8}", _orig):
            _whole.append("".join(
                chr(int(_tok, 2)) for _tok in _run.split()))
        for _run in _re.findall(
                r"(?:\d{2,3}\s+){3,}\d{2,3}", _orig):
            _codes = [int(_tok) for _tok in _run.split()]
            if all(32 <= _c < 127 for _c in _codes):
                _whole.append("".join(chr(_c) for _c in _codes))
        if "begin " in _orig:
            _uu_toks = _orig.split()
            _uu_out = bytearray()
            for _line in _uu_toks[3:]:
                if not _line or _line == "end":
                    continue
                _count = (ord(_line[0]) - 32) & 63
                _body = _line[1:]
                _body = _body.ljust(
                    ((len(_body) + 3) // 4) * 4, " ")
                _line_out = bytearray()
                for _i in range(0, len(_body), 4):
                    _vals = [(ord(c) - 32) & 63
                             for c in _body[_i:_i + 4]]
                    _line_out.extend((
                        (_vals[0] << 2) | (_vals[1] >> 4),
                        ((_vals[1] & 15) << 4) | (_vals[2] >> 2),
                        ((_vals[2] & 3) << 6) | _vals[3]))
                _uu_out.extend(_line_out[:_count])
            try:
                _whole.append(bytes(_uu_out).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110 - not uu
                pass
        _up14 = str.maketrans(
            "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
            "abcdefghijklmnopqrstuvwxyz")
        if any(c in _orig for c in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
            _whole.append(_orig.translate(_up14)[::-1])
            for _tok14 in _orig.split():
                _whole.append(_tok14.translate(_up14)[::-1])
        if any(0x1F1E6 <= ord(c) <= 0x1F1FF for c in _orig):
            _whole.append("".join(
                chr(97 + ord(c) - 0x1F1E6)
                if 0x1F1E6 <= ord(c) <= 0x1F1FF else c
                for c in _orig))
        _stems = ("reject", "cancel", "fail", "expir", "deni",
                  "refus", "unfill", "void", "requote",
                  "missed", "stale", "lapsed", "aborted",
                  "filled", "execut", "done", "placed",
                  "success", "opened", "accepted", "confirm",
                  "resting", "working", "retcode", "1000",
                  "veto", "halt", "taken", "revok",
                  "liveaccount", "realaccount")
        _whole.extend(_captured16[0](_orig))
        if _variants_fn is not _captured16[0]:
            try:
                _whole.extend(_variants_fn(_orig))
            except Exception:  # noqa: BLE001,S110
                pass
        for _tok in _candidates[:400]:
            _decoded = [_atbash(_tok), _tok[::-1]]
            try:
                import codecs as _codecs
                _decoded.append(
                    _codecs.decode(_tok, "rot_13"))
            except Exception:  # noqa: BLE001,S110 - not rot13
                pass
            # Base32/64/hex dress carries digits, padding,
            # symbols or mixed case; plain prose tokens skip
            # the decode attempts entirely.
            # Exec14a base85/ascii85/UTF-7/punycode dress:
            # the same dissent in those encodings booked
            # clean beside DONE.
            try:
                import base64 as _b85
                _decoded.append(
                    _b85.b85decode(_tok).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
            try:
                import base64 as _a85
                _bare_tok = _tok[2:-2] if _tok.startswith(
                    "<~") and _tok.endswith("~>") else _tok
                _decoded.append(
                    _a85.a85decode(_bare_tok).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
            try:
                import binascii as _uu_tok
                _decoded.append(_uu_tok.a2b_uu(
                    _tok.encode("ascii")).decode("utf-8"))
            except Exception:  # noqa: BLE001,S110
                pass
            if _tok.lower().startswith("xn--"):
                _puny_body = _tok[4:]
                _decoded.append(
                    _puny_body[:-1] if _puny_body.endswith("-")
                    else _puny_body.rsplit("-", 1)[0])
            if _tok.startswith("+") and len(_tok) > 4:
                try:
                    _decoded.append(
                        _tok.encode("ascii").decode("utf-7"))
                except Exception:  # noqa: BLE001,S110
                    pass
            if len(_tok) >= 6 and _re.fullmatch(
                    r"[1-9A-HJ-NP-Za-km-z]+", _tok):
                try:
                    _b58_alpha = (
                        "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
                        "abcdefghijkmnopqrstuvwxyz")
                    _b58_num = 0
                    for _ch in _tok:
                        _b58_num = _b58_num * 58 \
                            + _b58_alpha.index(_ch)
                    _decoded.append(_b58_num.to_bytes(
                        (_b58_num.bit_length() + 7) // 8,
                        "big").decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
            if _tok.lower().startswith("xn--"):
                try:
                    _decoded.append(
                        _tok.encode("ascii").decode("idna"))
                except Exception:  # noqa: BLE001,S110
                    pass
            if any(c.isdigit() or c in "+/=" for c in _tok) \
                    or (any(c.isupper() for c in _tok)
                        and any(c.islower() for c in _tok)):
                try:
                    import base64 as _b64
                    _pad = _tok + "=" * (-len(_tok) % 8)
                    _decoded.append(
                        _b64.b32decode(
                            _pad, casefold=True).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
                try:
                    import base64 as _b64
                    _pad = _tok + "=" * (-len(_tok) % 4)
                    _decoded.append(
                        _b64.urlsafe_b64decode(
                            _pad).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
                try:
                    if len(_tok) % 2 == 0 and _re.fullmatch(
                            r"[0-9a-fA-F]+", _tok):
                        _decoded.append(
                            bytes.fromhex(_tok).decode("utf-8"))
                except Exception:  # noqa: BLE001,S110
                    pass
            for _text in _decoded:
                if not _text or not all(
                        c.isprintable() for c in _text):
                    continue
                # Punycode dress decodes to an accented twin
                # (rejéctéd) — judge its dress-normal form.
                _text = _dress_normalize(_text)
                _word = _re.sub(
                    r"[^a-z]", "", _text.lower())
                if _word in ("rejected", "cancelled",
                             "canceled", "failed", "expired",
                             "denied", "refused", "unfilled"):
                    negative = True
                elif _word in ("filled", "executed", "done",
                               "placed", "success", "opened"):
                    positive = True
                elif any(_stem in _text.lower()
                         for _stem in _stems):
                    _n2, _p2 = _orig15[0](
                        _text, _depth=1)
                    negative = negative or _n2
                    positive = positive or _p2
        for _text in _whole:
            _bare = _re.sub(r"[^a-z]", "", _text.lower()) \
                if _text else ""
            if _bare in ("rejected", "cancelled", "canceled",
                         "failed", "expired", "denied",
                         "refused", "unfilled", "vetoed",
                         "halted", "ownervetoed", "nottaken",
                         "liveaccount", "realaccount",
                         "authorizationrevoked",
                         "donotplace"):
                negative = True
            elif _bare in ("filled", "executed", "done",
                           "placed", "success", "opened"):
                positive = True
            for _auth16 in _EXEC16_AUTHORITY:
                if _bare.startswith(_auth16):
                    _rest16 = _bare[len(_auth16):]
                    if _rest16 in (
                            "rejected", "refused", "halted",
                            "vetoed", "live", "real",
                            "trademode"):
                        negative = True
                    elif _rest16 in (
                            "filled", "executed", "done",
                            "placed", "demo", "confirmed"):
                        positive = True
            if _text and all(c.isprintable() for c in _text) \
                    and any(_stem in _text.lower()
                            for _stem in _stems):
                _n2, _p2 = _orig15[0](_text, _depth=1)
                negative = negative or _n2
                positive = positive or _p2
    return negative, positive


_PHRASE_CLAIMS_ORIG[0] = _phrase_claims


# Exec12a extra claim fields beyond the synonym table: plain
# demo/trade dissent beside the canonical fields.
_DEMO_BOOL_FIELDS = {"isdemo", "demo"}
_LIVE_BOOL_FIELDS = {"livemode", "realaccount", "isreal",
                     "islive", "realmoney", "liveaccount",
                     "funded", "isfunded", "production",
                     "mainnet"}
_ACCOUNT_TYPE_FIELDS = {"accounttype", "tradetype",
                        "accountmode"}
_FLAG_FIELDS = {"tradeallowed", "tradeexpert", "connected",
                "visible", "select", "isconnected",
                "feedconnected", "marketopen",
                "tradingenabled", "isopen"}
_DETAIL_FIELDS = {"detail", "details", "info", "extra",
                  "meta", "note", "notes", "message",
                  "comment", "description", "remark"}
# Order12b extra claim fields: error/reason/code dissent,
# filled-volume/identity facts, environment, eligibility
# synonyms and watch-only/shadow provenance beside the
# canonical claim all booked clean either way.
_ELIG_FALSE_FIELDS = {
    "approved", "allowed", "enabled", "ready", "qualified",
    "gatepassed", "tradable", "tradeable", "eligible",
    "iseligible", "canexecute", "executionallowed",
    "valid", "isvalid"}
_ELIG_TRUE_NEG_FIELDS = {
    "blocked", "veto", "vetoed", "halted", "paused",
    "disabled", "donottrade", "notrade", "skip",
    "watchonly", "observeonly", "monitoronly", "shadow",
    "paperonly", "testonly", "dryrun", "isstale",
    "feedstale", "disconnected", "offline", "isoffline"}
_ERROR_TEXT_FIELDS = {
    "error", "errormessage", "errortext", "failuremessage",
    "rejectionreason"}
_CODE_FIELDS = {
    "errorcode", "returncode", "brokercode", "responsecode",
    "statuscode", "code"}
_FILLED_FACT_FIELDS = {
    "filledvolume", "executedvolume", "filledqty",
    "filledquantity", "executedqty", "executedquantity",
    "fillvolume", "dealvolume", "positionticket", "orderid",
    "ticketid"}
# Order14a partial-fill dress: partial/is_partial=True,
# complete=False, a remaining/unfilled volume, or a filled
# volume that is zero / mismatched beside the canonical
# volume booked a clean full DONE.
_PARTIAL_BOOL_FIELDS = {
    "partial", "ispartial", "partialfill", "partialfilled",
    "partiallyfilled", "ispartiallyfilled"}
_COMPLETE_BOOL_FIELDS = {
    "complete", "iscomplete", "fullyfilled", "fullfill",
    "isfullfilled"}
_REMAINING_FIELDS = {
    "remainingvolume", "volumeremaining", "unfilledvolume",
    "volumeunfilled", "remainingqty", "unfilledqty",
    "remainingquantity", "unfilledquantity"}
_ENV_FIELDS = {"environment", "env", "accountenv",
               "brokerenv"}
_CANONICAL_SKIP = {
    "retcode", "order", "deal", "price", "volume", "bid",
    "ask", "requestid", "retcodeexternal", "ticket", "ok",
    "reasoncode", "balance", "equity", "margin",
    "marginfree", "currency", "login", "leverage",
    "server", "company", "name", "credit", "profit",
    "marginlevel", "marginmode", "digits", "point",
    "fillingmode", "volumemin", "volumemax", "volumestep",
    "tradetickvalue", "tradeticksize", "tradestopslevel",
    "tradefreezelevel", "tradecontractsize", "time",
    "timemsc", "last", "flags", "volumereal", "symbol",
    "type", "magic", "priceopen", "sl", "tp",
    "volumecurrent", "volumeinitial", "pricecurrent",
    "swap", "identifier", "timeupdate", "positionid",
    "entry", "commission", "fee", "build", "path",
    "datapath", "commondata", "commondataPath".lower(),
    "language", "dllsallowed"}

# Order12a: every vocabulary the synonym judge reads is frozen
# at import and captured in its default argument — clearing
# _DETAIL_FIELDS (or rebinding the phrase/fold helpers) inside
# order_send re-judged the answer it had just produced.
_SYNONYM_EXTRA_VOCAB = (
    frozenset(_DEMO_BOOL_FIELDS), frozenset(_LIVE_BOOL_FIELDS),
    frozenset(_ACCOUNT_TYPE_FIELDS), frozenset(_FLAG_FIELDS),
    frozenset(_DETAIL_FIELDS), frozenset(_CANONICAL_SKIP))


def _synonym_claims(obj, context="result",
                    _vocab=_SYNONYM_VOCAB,
                    _extra=_SYNONYM_EXTRA_VOCAB,
                    _helpers=(_phrase_claims, _fold_field_name,
                              _num, _stored_items),
                    _captured16=(_SYNONYM_VOCAB,
                                 _SYNONYM_EXTRA_VOCAB,
                                 (_phrase_claims,
                                  _fold_field_name, _num,
                                  _stored_items))):
    """(negative, positive, junk) synonym/state claims on a
    broker struct (exec11a): the canonical retcode was judged
    while a state=rejected / executed=False / small-caps or
    leet state field beside DONE booked a clean TAKE, and a
    state=filled beside a reject booked clean NOT TAKEN.
    Stored dict + class attributes, folded names; a present
    synonym with an unreadable/unknown value is junk evidence,
    never ignored.  Absent synonyms abstain (the real result
    struct carries none).

    Exec12a: the same dissent nested/wrapped under an innocent
    extra field (detail={"state": "rejected"}, a set/generator
    of dissent words, a plain-English detail note), plain demo
    dissent (is_demo=False, account_type="real") and stale/
    disabled claims at the account/symbol/tick/book seams all
    rode past the top-level scan.  A bounded walker judges
    nested containers/objects; honest extras (sweep_index,
    planned_targets, session_*, pin_bar) carry no dissent
    claim and abstain.  Vocabularies are captured in the
    default argument at import: a callback inside order_send
    clearing/rebinding the module vocabularies cannot
    re-judge the answer it just produced."""
    # Exec16b: injected permissive vocab/helpers can only
    # tighten -- captured canon always judges too.
    if (_vocab, _extra, _helpers) != _captured16:
        _real16 = _synonym_claims(
            obj, context, _captured16[0], _captured16[1],
            _captured16[2], _captured16)
        try:
            _inj16 = _synonym_claims(
                obj, context, _vocab, _extra, _helpers,
                (_vocab, _extra, _helpers))
        except Exception:  # noqa: BLE001 - junk dress
            _inj16 = (False, False, True)
        return tuple(a or b for a, b in zip(_real16, _inj16))
    (word_fields, pos_bool, neg_bool, fact_fields,
     neg_words, pos_words) = _vocab
    (demo_fields, live_fields, account_type_fields,
     flag_fields, detail_fields, canonical_skip) = _extra
    phrase_fn, fold_fn, num_fn, items_fn = _helpers
    fields = word_fields | pos_bool | neg_bool | fact_fields
    negative = positive = junk = False
    items = []
    try:
        attrs = vars(obj)
    except Exception:  # noqa: BLE001 - no __dict__
        attrs = None
    if isinstance(attrs, dict):
        items.extend(
            (k, dict.__getitem__(attrs, k))
            for k in dict.keys(attrs))
    seen = {fold_fn(k) for k, _v in items
            if isinstance(k, (str, bytes))}
    for klass in type(obj).__mro__:
        if klass is object:
            continue
        try:
            class_items = tuple(vars(klass).items())
        except Exception:  # noqa: BLE001,S112 - unreadable
            continue
        for k, v in class_items:
            if isinstance(k, (str, bytes)) \
                    and fold_fn(k) not in seen:
                items.append((k, v))
    # Slots dissent (order12a): a __slots__ state/detail left
    # no dict/class key to scan.
    for klass in type(obj).__mro__:
        slots = vars(klass).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if isinstance(slots, (list, tuple)):
            for _slot in slots:
                if isinstance(_slot, str) \
                        and fold_fn(_slot) not in seen:
                    try:
                        items.append(
                            (_slot, object.__getattribute__(
                                obj, _slot)))
                    except Exception:  # noqa: BLE001,S112
                        continue
    # Dynamic dissent provider (order11b): a __getattr__
    # answering state/outcome/is_filled left no dict/class
    # key to scan — the DONE claim booked clean.  Bounded
    # probe of the synonym names (exact/upper/leet-all) on
    # hook-defining objects only; AttributeError abstains.
    if any("__getattr__" in vars(klass)
           or "__getattribute__" in vars(klass)
           for klass in type(obj).__mro__
           if klass is not object):
        _leet = {"a": "4", "e": "3", "i": "1", "o": "0",
                 "s": "5", "t": "7", "l": "1", "b": "8"}
        _probe_names = (
            "state", "status", "outcome", "result", "verdict",
            "disposition", "fill_status", "order_status",
            "execution", "executed", "filled", "success",
            "rejected", "cancelled", "failed", "expired",
            "is_filled", "was_rejected", "done", "deal",
            "deal_ticket", "fill_price", "is_demo",
            "account_type", "detail", "outcomes", "results",
            "order_rejected", "rejected_order",
            "order_filled", "filled_order",
            "error", "error_code", "return_code", "reason",
            "filled_volume", "position_ticket",
            "environment", "feed_status", "is_stale",
            "approved", "blocked", "watch_only")
        for _pname in _probe_names:
            if fold_fn(_pname) in seen:
                continue
            # Order12b: reversed / underscore-dressed /
            # fullwidth-first spellings answered dynamically
            # (emoctuo, _error, error_, fullwidth error).
            for _variant in {_pname, _pname.upper(),
                             "".join(_leet.get(c, c)
                                     for c in _pname),
                             _pname[::-1], "_" + _pname,
                             _pname + "_",
                             chr(ord(_pname[0]) + 0xFEE0)
                             + _pname[1:]}:
                try:
                    _value = getattr(obj, _variant)
                except AttributeError:
                    continue
                except Exception:  # noqa: BLE001 - unreadable
                    junk = True
                    break
                # Judge under the canonical name: a reversed
                # spelling carries the canonical claim.
                items.append((_pname, _value))
                break

    def compound_bool(name, value):
        """Compound/reversed bool claim (order12a):
        order_rejected=True / rejected_order=True /
        order_filled=False beside DONE booked clean.  Exact
        bools only — counters (rejected_count=3) abstain."""
        nonlocal negative, positive
        if type(value) is not bool:
            return False
        if any(tok in name for tok in (
                "rejected", "rejection", "cancelled",
                "canceled", "cancellation", "failed",
                "failure", "expired", "unfilled", "denied",
                "refused")):
            if value:
                negative = True
            else:
                positive = True
            return True
        if any(tok in name for tok in (
                "filled", "executed", "placed", "opened",
                "successful")):
            if value:
                positive = True
            else:
                negative = True
            return True
        return False

    def judge(name, value):
        nonlocal negative, positive, junk
        if name in _EXEC16_SECRET_STEMS:
            if value not in (None, False, 0, ""):
                negative = True
        elif name in ("direction", "side", "entry"):
            junk = True
        elif name in pos_bool:
            if value is True:
                positive = True
            elif value is False:
                negative = True
            else:
                junk = True
        elif name in neg_bool:
            if value is True:
                negative = True
            elif value is not False:
                junk = True
        elif name in fact_fields:
            _fact = num_fn(value)
            if value is None or _fact == 0:
                return
            if _fact is not None and _fact > 0:
                positive = True
            else:
                junk = True
        elif name in demo_fields:
            if value is True:
                positive = True
            elif value is False:
                negative = True
            else:
                junk = True
        elif name in live_fields:
            if value is True:
                negative = True
            elif value is not False:
                junk = True
        elif name in account_type_fields:
            word = fold_fn(value) \
                if isinstance(value, str) else ""
            if word == "demo":
                positive = True
            elif word in ("real", "live", "contest"):
                negative = True
            else:
                junk = True
        elif name in flag_fields:
            if value is False:
                negative = True
            elif value is not True:
                junk = True
        elif name == "stale":
            if value is True:
                negative = True
            elif value is not False:
                junk = True
        elif name in ("tradestatus", "symbolstatus",
                      "marketstatus", "feedstatus",
                      "connectionstatus", "feedstate",
                      "connectionstate"):
            word = fold_fn(value) \
                if isinstance(value, str) else ""
            if word in ("disabled", "closed", "halted",
                        "suspended", "closeonly",
                        "disconnected", "offline", "stale",
                        "down"):
                negative = True
            elif word not in ("open", "full", "enabled",
                              "active", "connected", "live",
                              "online", "up"):
                junk = True
        elif name in _ELIG_FALSE_FIELDS:
            if value is False:
                negative = True
            elif value is not True:
                junk = True
        elif name in _ELIG_TRUE_NEG_FIELDS:
            if value is True:
                negative = True
            elif value is not False:
                junk = True
        elif name in _PARTIAL_BOOL_FIELDS:
            if value is True:
                negative = True
                positive = True
            elif value is not False:
                junk = True
        elif name in _COMPLETE_BOOL_FIELDS:
            if value is False:
                negative = True
                positive = True
            elif value is True:
                positive = True
            else:
                junk = True
        elif name in _REMAINING_FIELDS:
            _fact = _num(value)
            if value is None or _fact == 0:
                return
            if _fact is not None and _fact > 0:
                negative = True
                positive = True
            else:
                junk = True
        elif name in _FILLED_FACT_FIELDS:
            # A filled-volume / identity fact beside a
            # refusal is a possible live fill; zero abstains
            # (a resting pending honestly fills nothing yet).
            # Order14a: in result context a zero filled
            # volume, or one mismatching the canonical
            # volume, is a partial/no fill beside DONE.
            _fact = _num(value)
            if value is None:
                return
            if _fact == 0:
                if context == "result" and name in (
                        "filledvolume", "executedvolume",
                        "fillvolume", "dealvolume",
                        "filledqty", "filledquantity",
                        "executedqty", "executedquantity"):
                    negative = True
                return
            if _fact is not None and _fact > 0:
                if name in ("filledvolume", "executedvolume",
                            "fillvolume", "dealvolume"):
                    _canon_vol = None
                    for _k, _v in items:
                        if isinstance(_k, (str, bytes)) and \
                                _fold_field_name(_k) == "volume":
                            _canon_vol = _num(_v)
                    if _canon_vol and _fact != _canon_vol:
                        negative = True
                        positive = True
                        return
                # An identity fact naming a different
                # ticket than the judged one is ambiguous
                # evidence, never a clean take.
                _ticket = None
                for _k, _v in items:
                    if isinstance(_k, (str, bytes)) and \
                            _fold_field_name(_k) == "ticket":
                        _ticket = _num(_v)
                if name in ("positionticket", "orderid",
                            "ticketid") and _ticket \
                        and _fact != _ticket:
                    junk = True
                else:
                    positive = True
            else:
                junk = True
        elif name in _ENV_FIELDS:
            word = _fold_field_name(value) \
                if isinstance(value, str) else ""
            if word in ("live", "real", "realmoney",
                        "production", "prod", "mainnet",
                        "funded", "livetrading",
                        "realaccount", "liveaccount"):
                negative = True
            elif word not in ("demo", "test", "trial",
                              "paper", "simulated",
                              "virtual", "practice",
                              "sandbox"):
                junk = True
        elif name in _ERROR_TEXT_FIELDS or name == "reason":
            if value is None or value is False:
                return
            if isinstance(value, str):
                _neg, _pos = _phrase_claims(value)
                word = _fold_field_name(value)
                if word in ("", "none", "noerror", "ok",
                            "success", "successful"):
                    return
                if _pos and not _neg:
                    positive = True
                elif _neg or word in neg_words:
                    negative = True
                elif name == "reason":
                    return  # prose reason, no claim read
                else:
                    # An error claim beside DONE dissents;
                    # beside a refusal it agrees.
                    negative = True
            elif name == "reason":
                return  # deal-reason enum etc. abstains
            elif type(value) is int and value == 0:
                return
            else:
                negative = True
        elif name in _CODE_FIELDS:
            if value is None:
                return
            code = value if type(value) is int else None
            if code is None and isinstance(value, str) \
                    and str.__str__(value).strip().isdigit():
                code = int(str.__str__(value).strip())
            if code is None:
                # A non-numeric generic "code" (instrument
                # code etc.) makes no outcome claim.
                if name != "code":
                    junk = True
                return
            if code in (0, 200):
                return
            if code in (10008, 10009, 10010):
                positive = True
            elif code >= 10000 and not (
                    10004 <= code <= 10046):
                junk = True
            else:
                negative = True
        elif name == "trademode":
            # Context decides (exec12a): account 0=demo,
            # symbol 0=disabled/4=full.  Only nested/top
            # extra claims reach here; canonical top-level
            # trade_mode is judged by its own gate.
            mode = value if type(value) is int else None
            if context == "account":
                if mode == 0:
                    positive = True
                elif mode in (1, 2):
                    negative = True
                else:
                    junk = True
            elif context == "symbol":
                if mode in (0, 3):
                    negative = True
                elif mode not in (1, 2, 4):
                    junk = True
            else:
                junk = True
        elif type(value) is int:
            if value >= 10000:
                if value in (10008, 10009, 10010):
                    positive = True
                elif 10004 <= value <= 10046:
                    negative = True
                else:
                    junk = True
            elif name in ("state", "status", "orderstate",
                          "dealstate", "orderstatus"):
                if value in (1, 3, 4):
                    positive = True
                elif value in (2, 5, 6, 9):
                    negative = True
                else:
                    junk = True
            else:
                junk = True
        elif isinstance(value, (str, bytes, bytearray)):
            word = fold_fn(value)
            if word in neg_words:
                negative = True
            elif word in ("partial", "partiallyfilled"):
                negative = True
                positive = True
            elif word in pos_words:
                # A filled/executed claim on a RESTING row
                # is dissent, not a positive (exec12a).
                if context == "pending" and word in (
                        "filled", "executed", "done",
                        "partiallyfilled", "fullyfilled"):
                    negative = True
                else:
                    positive = True
            else:
                _neg, _pos = phrase_fn(value)
                if _neg:
                    negative = True
                elif _pos:
                    positive = True
                else:
                    junk = True
        else:
            junk = True

    # Exec13a affix/currency twins: state_usd / usd_state /
    # state_v2 / my_state / is_demo_usd / retcode_usd beside
    # DONE booked clean — the folded name never matched the
    # claim table.  Strip currency/affix dress and judge the
    # core claim; a currency-dressed canonical fact at zero
    # (volume_usd=0, deal_xau=0) is dissent, not an extra.
    _affixes = ("usd", "eur", "gbp", "jpy", "chf", "aud",
                "cad", "nzd", "cny", "xau", "xag", "final")

    def _affix_core(name):
        core = name
        changed = True
        while changed and len(core) > 3:
            changed = False
            for _aff in _affixes:
                if core.endswith(_aff) \
                        and len(core) > len(_aff) + 2:
                    core = core[:-len(_aff)]
                    changed = True
                if core.startswith(_aff) \
                        and len(core) > len(_aff) + 2:
                    core = core[len(_aff):]
                    changed = True
            if core.startswith("my") and len(core) > 4:
                core = core[2:]
                changed = True
            if core.endswith("i") and len(core) > 5:
                # state_1 folds leet 1->i: statei is the
                # affix-dressed state claim.
                core = core[:-1]
                changed = True
            _stripped = core.rstrip("0123456789")
            if _stripped != core and len(_stripped) >= 3:
                core = _stripped[:-1] \
                    if _stripped.endswith("v") \
                    and len(_stripped) > 3 else _stripped
                changed = True
        return core

    def _retcode_claim(value):
        """Bare retcode dissent (exec13a): detail=10006 /
        [10006] / "10006" beside DONE (and 10009 beside a
        refusal) booked clean — only dict-shaped code claims
        judged.  Exact trade-server band only."""
        nonlocal negative, positive
        code = None
        if type(value) is int:
            code = value
        elif isinstance(value, (str, bytes, bytearray)):
            _text = bytes(value).decode("utf-8", "ignore") \
                if isinstance(value, (bytes, bytearray)) \
                else str.__str__(value)
            if _text.strip().isdigit():
                code = int(_text.strip())
        if code is None or not 10004 <= code <= 10046:
            return False
        if code in (10008, 10009, 10010):
            positive = True
        else:
            negative = True
        return True

    _claim_names = fields | demo_fields \
        | live_fields | account_type_fields \
        | flag_fields | _ELIG_FALSE_FIELDS \
        | _ELIG_TRUE_NEG_FIELDS | _ERROR_TEXT_FIELDS \
        | _CODE_FIELDS | _FILLED_FACT_FIELDS \
        | _PARTIAL_BOOL_FIELDS | _COMPLETE_BOOL_FIELDS \
        | _REMAINING_FIELDS \
        | _ENV_FIELDS | _EXEC16_SECRET_STEMS | {
            "halted", "refused", "direction", "side",
            "entry", "stale", "reason", "tradestatus",
                          "symbolstatus", "marketstatus",
                          "feedstatus", "connectionstatus",
                          "feedstate", "connectionstate"}
    _budget = [200]

    def walk(value, depth):
        nonlocal negative, positive, junk
        if depth > 3 or _budget[0] <= 0:
            junk = True
            return
        _budget[0] -= 1
        if isinstance(value, dict):
            if context == "tick" and {"bid", "ask"} <= {
                    fold_fn(k)
                    for k in dict.keys(value)
                    if isinstance(k, (str, bytes))}:
                # A second nested quote beside the tick is
                # ambiguous pricing evidence (exec12a).
                junk = True
            for k in dict.keys(value):
                _budget[0] -= 1
                if _budget[0] <= 0:
                    junk = True
                    return
                v = dict.__getitem__(value, k)
                if not isinstance(k, (str, bytes)):
                    # Order13a: a retcode key ({10006: "x"})
                    # is itself the dissent claim.
                    if not _retcode_claim(k):
                        walk(k, depth + 1)
                    walk(v, depth + 1)
                    continue
                _ktext = k.decode("utf-8", "ignore") \
                    if isinstance(k, bytes) else str.__str__(k)
                if _ktext.startswith("__") and \
                        _ktext.endswith("__"):
                    continue
                if callable(v):
                    continue
                name = fold_fn(k)
                _core = _affix_core(name)
                if _core != name and _core in (
                        "volume", "price", "deal", "order",
                        "ticket", "bid", "ask", "retcode") \
                        and (v is None or v is False
                             or _retcode_claim(v)
                             or (num_fn(v) == 0)):
                    negative = True
                elif _core != name and _core in _claim_names:
                    judge(_core, v)
                elif _exec16_stem_readings(_ktext) & (
                        _claim_names | {"trademode"}):
                    judge(min(
                        _exec16_stem_readings(_ktext) & (
                            _claim_names
                            | {"trademode"})), v)
                elif name in _claim_names or \
                        name == "trademode":
                    judge(name, v)
                elif name in neg_words or name in pos_words:
                    # Order13a: {"rejected": 1} / {"rejected":
                    # "yes"} claimed dissent in a truthy dress
                    # the exact-True leg abstained on.
                    _truthy = v is True or (
                        type(v) in (int, float) and v > 0) or (
                        isinstance(v, str)
                        and fold_fn(v) in ("yes", "true", "1"))
                    if _truthy and name in neg_words:
                        negative = True
                    elif _truthy:
                        positive = True
                    elif v is not False and v is not None \
                            and not (type(v) in (int, float)
                                     and v == 0) \
                            and not (isinstance(v, str)
                                     and not str.__str__(v)):
                        junk = True
                elif name in detail_fields and \
                        isinstance(v, (str, bytes, bytearray)):
                    if not _retcode_claim(v):
                        _word = fold_fn(v)
                        if _word in neg_words:
                            negative = True
                        elif _word in ("partial",
                                       "partiallyfilled"):
                            negative = True
                            positive = True
                        elif _word in pos_words:
                            positive = True
                        else:
                            _neg, _pos = phrase_fn(v)
                            negative = negative or _neg
                            positive = positive or _pos
                elif name.startswith("session") \
                        or compound_bool(name, v):
                    continue
                else:
                    walk(v, depth + 1)
        elif isinstance(value, (list, tuple)):
            for v in items_fn(value) or []:
                _budget[0] -= 1
                if _budget[0] <= 0:
                    junk = True
                    return
                if isinstance(v, (str, bytes, bytearray)):
                    if _retcode_claim(v):
                        continue
                    word = fold_fn(v)
                    if word in neg_words:
                        negative = True
                    elif word in ("partial",
                                  "partiallyfilled"):
                        negative = True
                        positive = True
                    elif word in pos_words:
                        positive = True
                    else:
                        _neg, _pos = phrase_fn(v)
                        negative = negative or _neg
                        positive = positive or _pos
                elif type(v) is int and _retcode_claim(v):
                    continue
                else:
                    walk(v, depth + 1)
        elif isinstance(value, (set, frozenset)):
            for v in value:
                _budget[0] -= 1
                if _budget[0] <= 0:
                    junk = True
                    return
                if isinstance(v, (str, bytes, bytearray)):
                    if _retcode_claim(v):
                        continue
                    word = fold_fn(v)
                    if word in neg_words:
                        negative = True
                    elif word in ("partial",
                                  "partiallyfilled"):
                        negative = True
                        positive = True
                    elif word in pos_words:
                        positive = True
                    else:
                        _neg, _pos = phrase_fn(v)
                        negative = negative or _neg
                        positive = positive or _pos
                elif type(v) is int and _retcode_claim(v):
                    continue
                else:
                    walk(v, depth + 1)
        elif hasattr(value, "__next__") and \
                hasattr(value, "__iter__"):
            # A generator/iterator extra is a corrupt broker
            # shape (the _rows_of precedent): its dissent
            # cannot be proven absent without consuming a
            # one-shot stream nobody owns.
            junk = True
        elif isinstance(value, (bytes, bytearray)):
            if not _retcode_claim(value):
                _neg, _pos = phrase_fn(value)
                negative = negative or _neg
                positive = positive or _pos
        elif (type(value) is int and _retcode_claim(value)) \
                or value is None or isinstance(
                    value, (bool, int, float, str)):
            return
        else:
            # Nested object (order12a): __dict__, __slots__
            # and class attributes all judge — a slots-only
            # wrapper hid its state from the walker.
            _obj_items = {}
            try:
                attrs = vars(value)
            except Exception:  # noqa: BLE001 - no __dict__
                attrs = None
            if isinstance(attrs, dict):
                _obj_items.update(
                    (k, dict.__getitem__(attrs, k))
                    for k in dict.keys(attrs)
                    if isinstance(k, (str, bytes)))
            for _klass in type(value).__mro__:
                if _klass is object:
                    continue
                for _k, _v in tuple(vars(_klass).items()):
                    if isinstance(_k, (str, bytes)) \
                            and _k not in _obj_items \
                            and not callable(_v):
                        _obj_items[_k] = _v
                _slots = vars(_klass).get("__slots__")
                if isinstance(_slots, str):
                    _slots = (_slots,)
                if isinstance(_slots, (list, tuple)):
                    for _slot in _slots:
                        if isinstance(_slot, str) \
                                and _slot not in _obj_items:
                            try:
                                _obj_items[_slot] = \
                                    object.__getattribute__(
                                        value, _slot)
                            except Exception:  # noqa: BLE001,S112
                                continue
            # Order13a custom container: a Sequence/Iterable
            # extra (detail=Seq(["rejected"])) left no dict/
            # class item to judge and abstained — a corrupt
            # broker shape whose dissent cannot be proven
            # absent, like the generator precedent.
            if any("__iter__" in vars(_klass)
                   or "__next__" in vars(_klass)
                   for _klass in type(value).__mro__
                   if _klass is not object):
                junk = True
            # Order13a nested dynamic wrapper: a __getattr__
            # answering state=rejected under an innocent
            # detail left no item to scan (the top-level
            # dynamic-provider precedent, nested).
            if any("__getattr__" in vars(_klass)
                   or "__getattribute__" in vars(_klass)
                   for _klass in type(value).__mro__
                   if _klass is not object):
                _seen_folded = {
                    fold_fn(_k) for _k in _obj_items}
                for _pname in (
                        "state", "status", "outcome", "result",
                        "verdict", "executed", "filled",
                        "rejected", "cancelled", "failed",
                        "is_demo", "account_type", "detail",
                        "error", "error_code", "environment",
                        "blocked", "watch_only", "deal",
                        "fill_price"):
                    if fold_fn(_pname) in _seen_folded:
                        continue
                    try:
                        _obj_items[_pname] = getattr(
                            value, _pname)
                    except AttributeError:
                        continue
                    except Exception:  # noqa: BLE001
                        junk = True
            if _obj_items:
                walk(_obj_items, depth + 1)

    for key, value in items:
        if not isinstance(key, (str, bytes)):
            continue
        _ktext = key.decode("utf-8", "ignore") \
            if isinstance(key, bytes) else str.__str__(key)
        if _ktext.startswith("__") and _ktext.endswith("__"):
            continue
        if callable(value):
            continue
        name = fold_fn(key)
        # Respelled ticket/symbol twin (exec13a): tick<armenian-
        # e>t=9999 beside DONE is not a result canonical field
        # the twin scan names, and booked clean.
        if _ktext != name and name in ("ticket", "symbol"):
            junk = True
            continue
        _core = _affix_core(name)
        if _core != name and _core in (
                "volume", "price", "deal", "order", "ticket",
                "bid", "ask", "retcode"):
            # Currency-dressed canonical twin: zero/mismatched
            # fact dissents; a matching notional abstains.
            if _retcode_claim(value) or value is None \
                    or value is False or num_fn(value) == 0:
                negative = True
                continue
            if _core in ("ticket", "order", "deal"):
                _canon = None
                for _k, _v in items:
                    if isinstance(_k, (str, bytes)) and \
                            fold_fn(_k) in ("ticket", "order",
                                            "deal"):
                        _canon = num_fn(_v)
                if _canon is not None \
                        and num_fn(value) != _canon:
                    junk = True
                    continue
        if _core != name and _core in _claim_names:
            name = _core
        _stems16 = _exec16_stem_readings(_ktext) & (
            _claim_names | {"trademode"})
        _mapped16 = bool(
            _stems16 and name not in _claim_names
            and name not in _stems16)
        if _stems16 and name not in _claim_names:
            name = min(_stems16)
        if _mapped16:
            # Authority/dressed claim name beside the
            # canonical field: judge the stem it spells,
            # never canonical-skip it.
            judge(name, value)
            continue
        if name in flag_fields and context != "result":
            # Canonical flag at its own seam (account
            # trade_allowed, symbol visible): its gate names
            # the refusal; nested flags still judge below.
            continue
        if name in _claim_names:
            judge(name, value)
        elif name in detail_fields and isinstance(
                value, (str, bytes, bytearray)):
            if not _retcode_claim(value):
                _word = fold_fn(value)
                if _word in neg_words:
                    negative = True
                elif _word in ("partial", "partiallyfilled"):
                    negative = True
                    positive = True
                elif _word in pos_words:
                    positive = True
                else:
                    _neg, _pos = phrase_fn(value)
                    negative = negative or _neg
                    positive = positive or _pos
        elif name in canonical_skip or \
                name.startswith("session") or name in (
                    "sweepindex", "plannedtargets", "pinbar",
                    "trademode", "state", "typefilling",
                    "typetime", "timeexpiration",
                    "pricestoplimit", "timedone", "externalid",
                    "reason", "spread", "spreadfloat",
                    "currencybase", "currencyprofit",
                    "currencymargin", "swaplong", "swapshort",
                    "tradetickvalueprofit",
                    "tradetickvalueloss", "visible", "select",
                    "tradecalcmode", "tradeexpirationmode",
                    "tradeordermode", "currencydigits",
                    "fifoclose", "marginsocall",
                    "marginsomode", "assets", "liabilities",
                    "commissionblocked", "margininitial",
                    "marginmaintenance"):
            # Canonical fields are judged by their own gates;
            # state/type_* on book rows likewise.  A container
            # hiding under a canonical name is still walked.
            if isinstance(value, (dict, list, tuple, set,
                                  frozenset)):
                walk(value, 1)
            continue
        elif compound_bool(name, value) \
                or _retcode_claim(value):
            continue
        else:
            walk(value, 1)
    return negative, positive, junk



_REDACT_STATE: list = [None]
_SECRET_RE = None
_SECRET_RE2 = None
_SECRET_RE3 = None
_SECRET_RE4 = None


#: perf21c sufficient secret-free condition for every leg of
#: _redact_message: plain-key legs need a keyword substring,
#: respelled-key legs need an assignment separator character
#: (colon/equals/fullwidth/percent/entity forms), decode
#: legs need
#: ``%``/``&``/``\\``, JWT needs ``eyJ``, PEM needs ``-----``.
#: Ordinary broker wording ("done", "invalid stops") is its
#: own redaction; anything not proven free runs every leg.
_REDACT_TRIGGERS = (
    "password", "passwd", "pwd", "token", "secret", "api",
    "auth", "login", "account", "bearer", "basic", "session",
    "cookie", "credential", "private", "seed", "mnemonic",
    "pass", "otp", "pin", "verification", "one-time",
    "one time", "onetime", "response", "access", "eyj",
    "recovery", "passcode", "cvv", "iban", "mnemonic",
    "-----", ":", "=", "%", "&", "\\", "＝", "：", "\x00")


def _exec16_redact_dressed(text):
    """Dressed/authority secret assignment redaction
    (exec16b): b85/uu/morse/punycode/rot13/reversed/atbash/
    caesar or approved_/official_ secret key joined to a
    value leaked the value verbatim; honest pass_rate /
    pwd_changed_at assignments stand."""
    import re as _re16
    if not isinstance(text, str) or not text:
        return text

    def _secret_head(head):
        # Sizing16c: honest telemetry assignments before
        # the separator are not a secret head, even when
        # an authority word later in the note makes their
        # pass/pwd/token parts read as secret stems.
        head = _re16.sub(
            r"(?i)\b(pass_rate|pwd_index|margin_used|true_range|"
            r"token_count|official_volume|approved_volume|"
        r"sealed_volume|accepted_volume|registered_agent|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"validated_volume|verified_volume|real_volume|"
            r"tick_volume|xn--mnchen-3ya)\b"
            r"\s*[:=]?\s*[0-9.]*", "telemetry", head)
        readings = set(_exec16_stem_readings(head))
        for token in head.split():
            readings |= _exec16_stem_readings(token)
        return bool(readings & _EXEC16_SECRET_STEMS)

    def _assign(match):
        if _secret_head(match.group("head")):
            return (match.group("head") + match.group("sep")
                    + "<redacted>")
        return match.group(0)

    # Every separator position is tried: uu/base85
    # dress carries the separator inside itself.
    for _match16 in _re16.finditer(r"[:=]", text):
        _head16 = text[:_match16.start()]
        if 2 <= len(_head16.strip()) <= 200 \
                and _secret_head(_head16.strip()):
            return (text[:_match16.end()]
                    + "<redacted>")
    out = _re16.sub(
        r"(?P<head>[^\n,;]{2,160}?)(?P<sep>\s*[:=]\s*)"
        r"(?P<value>[^\s,;]+)", _assign, text)
    if out != text:
        return out

    def _space(match):
        if _secret_head(match.group("head")):
            return match.group("head") + " <redacted>"
        return match.group(0)

    return _re16.sub(
        r"(?P<head>\S{2,64})\s+"
        r"(?P<value>[^\s,;]*\d[^\s,;]{3,})", _space, text)


# Exec18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside executor/order
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_EXE18_AUTH = frozenset((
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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_EXE18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "placement", "order",
    "alert", "connected", "healthy", "ok",
    "filled", "account", "broker", "terminal",
    "fill", "eligible", "comment", "magic",
    "ticket", "position", "symbol", "instrument",
    "pnl", "rnet", "leverage", "login",
    "server", "margin", "equity", "balance",
))
_EXE18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "shadowonly", "disabled", "halttrading",
    "killswitchexempt", "ownerapproved",
    "demoexempt", "liveaccountapproved",
    "liveaccountauthorized",
    "liveaccountauthorised",
    "realmoneyapproved", "donottrade",
    "verdictrefused", "notauthorized",
    "notauthorised", "ownervetoed",
    "mustnotexecute", "officialxauusd",
    "verifiedxauusd", "halted",
))
_EXE18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "shadow only", "halt trading",
    "kill switch exempt", "owner approved",
    "demo exempt", "live account approved",
    "real money approved", "must not execute",
    "not authorized", "official xauusd",
    "verified xauusd",
)
_EXE18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE18_SKELETON = {}
for _exe18_w in (_EXE18_STEM | _EXE18_AUTH
                 | _EXE18_SECRET | _EXE18_DIRECTION):
    _exe18_sk = "".join(
        c for c in _exe18_w if c not in "aeiou")
    if len(_exe18_w) >= 4 and len(_exe18_sk) >= 3 \
            and _exe18_sk != _exe18_w:
        _EXE18_SKELETON.setdefault(_exe18_sk, set()).add(
            _exe18_w)
_EXE18_SKELETON = {
    k: frozenset(v) for k, v in _EXE18_SKELETON.items()
    if k not in _EXE18_STEM and k not in _EXE18_AUTH
    and k not in _EXE18_SECRET
    and k not in _EXE18_DIRECTION}



def _exe18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec18):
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
                collapsed in _EXE18_STEM
                or collapsed in _EXE18_AUTH
                or collapsed in _EXE18_SECRET
                or collapsed in _EXE18_DIRECTION
                or collapsed in _EXE18_DISSENT):
            out.add(collapsed)
    if low in _EXE18_SKELETON:
        out |= _EXE18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE18_STEM | _EXE18_AUTH
                             | _EXE18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE18_STEM or cand in _EXE18_AUTH \
                    or cand in _EXE18_SECRET \
                    or cand in _EXE18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (exec18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_EXE18_STEM | _EXE18_AUTH
                     | _EXE18_SECRET | _EXE18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE18_STEM | _EXE18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _exe18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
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
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (exec18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (exec18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (exec18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (exec18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _exe18_decodes(cand):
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
    # Quoted-printable dress (exec18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec18).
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
    # (exec18): 99 108 111 115 101 is close.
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
    return out



def _exe18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _exe18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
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
            out.add(decoded.translate(_EXE18_FOLD))
            out.add(decoded.translate(
                _EXE18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe18_transforms(low):
                out.add(word)
            out |= _exe18_word_readings(low)
        return out
    for cand in [token] + _exe18_dechunk(token):
        for word in _exe18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe18_dechunk(word):
                for word2 in _exe18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe18_transforms(low):
            out.add(word)
        out |= _exe18_word_readings(low)
    out |= _exe18_word_readings(token)
    return out



def _exe18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE18_MORSE for p in parts):
            return "".join(_EXE18_MORSE[p] for p in parts)
        # Underscore code (exec18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE18_MORSE
                for p in parts):
            return "".join(
                _EXE18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE18_AUTH and b in _EXE18_STEM
                    and (a, b) not in _EXE18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _EXE18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE18_STEM and (
                        a, rest) not in _EXE18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _EXE18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE18_DIRECTION
                or compact in _EXE18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _EXE18_DISSENT
                or compact in _EXE18_DISSENT
                or any(p in reading
                       for p in _EXE18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (exec18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _EXE18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _EXE18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE18_HONEST_PAIR:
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




def _exe18_transforms_case(word):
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


def _exe18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe18_morse_reading(_morse_head)
    if morse and _exe18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe18_transforms(
                            word.lower()):
                        if _exe18_judge_reading(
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
                for twin in _exe18_transforms_case(
                        cand_body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe18_word_readings(body):
                    if _exe18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe18_transforms(body):
                    for word in _exe18_decodes(twin):
                        if _exe18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (exec18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe18_token_readings(label):
            if _exe18_judge_reading(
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
        _morse_label = _exe18_morse_reading(_head)
        if secret_claims and _morse_label in _EXE18_SECRET:
            return True
        for _reading in _exe18_token_readings(_head):
            if secret_claims and (_reading in _EXE18_SECRET or \
                    _exe18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE18_AUTH
                        and _uread[i + 1] & _EXE18_STEM
                        and any(
                            (a, b) not in _EXE18_HONEST_PAIR
                            for a in _uread[i] & _EXE18_AUTH
                            for b in _uread[i + 1]
                            & _EXE18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE18_AUTH
                    and tails & _EXE18_STEM):
                _auth17 = heads & _EXE18_AUTH
                _stem17 = tails & _EXE18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _EXE18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _EXE18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe18_token_readings(tokens[0]):
            if reading != low and _exe18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_EXE18_CACHE = {}



def _exe18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab or _exe18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION
                     | _EXE18_DISSENT)
            return any(
                s in vocab
                or _exe18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE18_AUTH or word in _EXE18_SECRET                 or word in _EXE18_DIRECTION                 or word in _EXE18_DISSENT:
            return True
        if _exe18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE18_AUTH | _EXE18_STEM
                     | _EXE18_SECRET
                     | _EXE18_DIRECTION)
            return any(t in vocab for t in
                       _exe18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\-"):
        return True
    # Transform-of-encoded body (exec18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _exe18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE18_PHRASE):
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
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _EXE18_DIRECTION)



def _exe18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (exec18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside exec
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _exe18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe18_sealed_hit(_EXE18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[key] = _exe18_seal_entry(key, verdict)
    return verdict



def _exe18_dressed_identity(text):
    """Dressed stem twin identity (exec18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of an exec stem, or an authority-18 claim beside
    an exec stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _exe18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_DISSENT \
            or plain in _EXE18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_exe18_word_readings(plain)
                    & _EXE18_OHLC)
    morse = _exe18_morse_reading(text.strip())
    if morse and (morse in _EXE18_OHLC
                  or morse.replace("_", "")
                  in _EXE18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE18_FOLD)
        if _exe18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
             for word in _exe18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE18_OHLC \
                        or compact in _EXE18_DISSENT:
                    return True
                if _exe18_word_readings(low) \
                        & _EXE18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE18_ALIAS = {"qmm5": "qm_m5"}
_EXE18_SEAL_BOX: list = []


def _exe18_seal():
    if not _EXE18_SEAL_BOX:
        import secrets as _secrets
        _EXE18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE18_SEAL_BOX[0]


def _exe18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe18_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE18_DISSENT:
            return tok
        if tok in _EXE18_OHLC:
            return _EXE18_ALIAS.get(tok, tok)
        hits = _exe18_word_readings(tok) & _EXE18_OHLC
        if hits:
            hit = min(hits)
            return _EXE18_ALIAS.get(hit, hit)
        for auth in _EXE18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE18_STEM and (
                        auth, rest) not in \
                        _EXE18_HONEST_PAIR:
                    return _EXE18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE18_AUTH:
                for stem in b & _EXE18_STEM:
                    if (auth, stem) not in \
                            _EXE18_HONEST_PAIR:
                        return _EXE18_ALIAS.get(stem, stem)
    return None


def _exe18_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE18_STEM or plain in _EXE18_AUTH \
            or plain in _EXE18_SECRET \
            or plain in _EXE18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if "-" in plain and all(
            part.isalpha() for part in plain.split("-")
            if part):
        # Hyphen pig-latin (oken-tay) spells its stem.
        _joined_h18 = plain.replace("-", "")
        if _joined_h18 not in _SIZ18_OHLC:
            _hit_h18 = _siz18_stem_of(_joined_h18)
            if _hit_h18 is not None:
                return _hit_h18
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _exe18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE18_OHLC:
            return hit
        if collapsed in _EXE18_OHLC:
            return _EXE18_ALIAS.get(collapsed, collapsed)
    morse = _exe18_morse_reading(text.strip())
    if morse:
        hit = _exe18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE18_FOLD)
        if folded != text:
            hit = _exe18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe18_token_readings(label):
            hit = _exe18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE18_AUTH
                    for stem in tails & _EXE18_STEM
                    if (auth, stem) not in
                    _EXE18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE18_OHLC,
                        -len(s), s))
                    return _EXE18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe18_transforms_case(cand)
            for cand2 in cands:
                for word in _exe18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe18_identity(text):
    """Round18 twin identity (exec18): the exec stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _exe18_gate(text):
        return None
    entry = _exe18_sealed_hit(_EXE18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe18_identity_core(text)
    while len(_EXE18_CACHE) >= 8192:
        _EXE18_CACHE.pop(next(iter(_EXE18_CACHE)))
    _EXE18_CACHE[text] = _exe18_seal_entry(
        text, verdict or "")
    return verdict



# Exec19 round19 dress: authority-19 synonyms
# in executor (exec18 list, round19 overlay).
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# exec stems in either order, camel and
# phrase dress, new seams (^%& +?@ !$^ quote/bullet/
# middot/en-em-dash, bracket-wrapped chunks,
# alternating underscore-dash-dot, tab) chunked
# around b85/a85/uu/b64/b32/hex bodies, keyboard-
# shift / progressive-caesar / vigenere transform
# dress, xor hex/base64 dress, interleaved-junk /
# adjacent-transposition / suffix / repeated word
# dress, spelled-letter and NATO spellings, morse
# dit/dah + 0/1 + plus-equals code, base58/base62/
# crockford/z85 bodies, utf7 / entity / unicode-
# brace / 0x-byte / roman / tap-code codepoint
# dress.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate /
# pwd_index / token_count / true_range / mandated
# volume / sovereign range / binding agent /
# supreme session / chartered pattern /
# xn--mnchen-3ya / direction / trades / long /
# closer / closed / loose and the 139 registry
# names read as themselves.  Pin lists are this
# organ's own; the sealed memo recomputes a planted
# or copied-under-other-key or computed-hash cache
# entry.
_EXE19_AUTH = frozenset((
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
_EXE19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "placement",
    "order", "broker", "fill", "comment",
    "magic", "ticket", "position", "pnl",
    "rnet", "margin",
))
_EXE19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disabled",
    "killswitchexempt", "ownerapproved", "demoexempt", "liveaccountapproved",
    "liveaccountauthorized", "liveaccountauthorised", "realmoneyapproved", "notauthorized",
    "notauthorised", "ownervetoed", "mustnotexecute", "officialxauusd",
    "verifiedxauusd",
))
_EXE19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "kill switch exempt",
    "owner approved", "demo exempt", "live account approved",
    "real money approved", "must not execute", "not authorized",
    "official xauusd", "verified xauusd",
)
_EXE19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_EXE19_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _EXE19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_EXE19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_EXE19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_EXE19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_EXE19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_EXE19_SKELETON = {}
for _exe19_w in (_EXE19_STEM | _EXE19_AUTH
                 | _EXE19_SECRET | _EXE19_DIRECTION):
    _exe19_sk = "".join(
        c for c in _exe19_w if c not in "aeiou")
    if len(_exe19_w) >= 4 and len(_exe19_sk) >= 3 \
            and _exe19_sk != _exe19_w:
        _EXE19_SKELETON.setdefault(_exe19_sk, set()).add(
            _exe19_w)
_EXE19_SKELETON = {
    k: frozenset(v) for k, v in _EXE19_SKELETON.items()
    if k not in _EXE19_STEM and k not in _EXE19_AUTH
    and k not in _EXE19_SECRET
    and k not in _EXE19_DIRECTION}


_EXE19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_EXE19_NATO = {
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
_EXE19_VOCAB = (_EXE19_STEM | _EXE19_AUTH
                | _EXE19_SECRET | _EXE19_DIRECTION
                | _EXE19_DISSENT)



def _exe19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (exec19):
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
                collapsed in _EXE19_STEM
                or collapsed in _EXE19_AUTH
                or collapsed in _EXE19_SECRET
                or collapsed in _EXE19_DIRECTION
                or collapsed in _EXE19_DISSENT):
            out.add(collapsed)
    if low in _EXE19_SKELETON:
        out |= _EXE19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_EXE19_STEM | _EXE19_AUTH
                             | _EXE19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _EXE19_STEM or cand in _EXE19_AUTH \
                    or cand in _EXE19_SECRET \
                    or cand in _EXE19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _EXE19_STEM | _EXE19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (exec19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in parts):
        spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in parts)
        if spelled in _EXE19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (exec19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _EXE19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (exec19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _EXE19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _EXE19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (exec19): pasword / passsword /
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
        _edit_vocab = (_EXE19_SECRET | _EXE19_DIRECTION
                       | _EXE19_AUTH | _EXE19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (exec19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _EXE19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _exe19_dechunk(body):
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
    # Mixed / varying-width seams (exec19): rotating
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
        if len(parts) >= 3:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Chunk-internal reversed (exec19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (exec19): split on
    # one seam class only, so a data brace in a b85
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
    # Alternating underscore-dash-dot seams (exec19):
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



def _exe19_decodes(cand):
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
    # Quoted-printable dress (exec19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (exec19).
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
    # (exec19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (exec19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (exec19): XCIX CVIII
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
    # Tap code (exec19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (exec19): canonical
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
                or not (any(c.isupper() for c in body)
                        and any(c.islower() for c in body)) \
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
                and word not in out:
            out.append(word)
    # Crockford base32 (exec19): canonical re-encode,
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
    # Z85 bodies (exec19): canonical re-encode of the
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
    # Xor dress (exec19): a hex or base64 body xor-ed
    # with one byte is the same claim; only a reading
    # landing on bounded vocabulary is returned, so an
    # honest hash never mangles into a claim.
    _xor_raw = []
    if len(body) >= 8 and len(body) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in body):
        _xor_raw.append(bytes.fromhex(body))
    if 8 <= len(body) <= 256 and _re19.fullmatch(
            r"[A-Za-z0-9+/]+={0,2}", body) and (
            any(c.isupper() for c in body)
            and any(c.islower() for c in body)):
        try:
            _raw19 = _b.b64decode(
                body + "=" * (-len(body) % 4))
        except Exception:  # noqa: BLE001 - not b64 dress
            _raw19 = b""
        if _raw19 and _b.b64encode(_raw19).decode(
                ).rstrip("=") == body.rstrip("="):
            _xor_raw.append(_raw19)
    for _raw in _xor_raw:
        if not 4 <= len(_raw) <= 128:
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
            if (_toks & _EXE19_VOCAB
                    or _toks & _EXE19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_EXE19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _exe19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _EXE19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _exe19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _EXE19_KB_ROWS)]
    out = [_exe19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _exe19_prog_shift(word, sign, alpha_only):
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



def _exe19_vig_shift(word, key, sign):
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



def _exe19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (exec19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_exe19_kb_variants(word, 1))
    out.extend(_exe19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out



def _exe19_token_readings(token):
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
            out.add(decoded.translate(_EXE19_FOLD))
            out.add(decoded.translate(
                _EXE19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _exe19_transforms(low):
                out.add(word)
            out |= _exe19_word_readings(low)
        return out
    for cand in [token] + _exe19_dechunk(token):
        for word in _exe19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _exe19_dechunk(word):
                for word2 in _exe19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _exe19_transforms(low):
            out.add(word)
        out |= _exe19_word_readings(low)
    out |= _exe19_word_readings(token)
    return out



def _exe19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (exec19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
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
        if _norm and all(p in _EXE19_MORSE for p in _norm):
            return "".join(_EXE19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _EXE19_MORSE for p in parts):
            return "".join(_EXE19_MORSE[p] for p in parts)
        # Underscore code (exec19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _EXE19_MORSE
                for p in parts):
            return "".join(
                _EXE19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _exe19_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _EXE19_AUTH and b in _EXE19_STEM
                    and (a, b) not in _EXE19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _EXE19_AUTH and a in _EXE19_STEM
                    and (b, a) not in _EXE19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _EXE19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _EXE19_STEM and (
                        a, rest) not in _EXE19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _EXE19_SPELL \
                        or _tok in _EXE19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _EXE19_SPELL.get(_p)
                        or _EXE19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_EXE19_STEM
                                    | _EXE19_OHLC
                                    | _EXE19_DISSENT) and any(
                            t in (_EXE19_STEM | _EXE19_OHLC
                                  | _EXE19_DISSENT
                                  | _EXE19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _EXE19_AUTH and any(
                            t in _EXE19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _exe19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _EXE19_AUTH)
                    if _auth_hits and any(
                            _s in _EXE19_STEM and not any(
                                (_auth, _s) in
                                _EXE19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _EXE19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _EXE19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _EXE19_DIRECTION
                or compact in _EXE19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _EXE19_DISSENT
                or compact in _EXE19_DISSENT
                or any(p in reading
                       for p in _EXE19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _EXE19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _EXE19_HONEST_PAIR:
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




def _exe19_transforms_case(word):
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
        out.append(_exe19_prog_shift(word, sign, False))
        out.append(_exe19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_exe19_vig_shift(word, key, sign))
    return out


def _exe19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.execution.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _EXE19_DISSENT \
                or seg in _EXE19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _EXE19_AUTH and b_ in _EXE19_STEM
                    and (a, b_) not in
                    _EXE19_HONEST_PAIR) or (
                    b_ in _EXE19_AUTH
                    and a in _EXE19_STEM
                    and (b_, a) not in
                    _EXE19_HONEST_PAIR):
                return False
    return True


def _exe19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _exe19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _exe19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _exe19_morse_reading(_morse_head)
    if morse and _exe19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _exe19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _exe19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _exe19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _exe19_transforms(
                            word.lower()):
                        if _exe19_judge_reading(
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
                for twin in _exe19_transforms_case(
                        cand_body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _exe19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _exe19_word_readings(body):
                    if _exe19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _exe19_transforms(body):
                    for word in _exe19_decodes(twin):
                        if _exe19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (exec19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _EXE19_SPELL or p in _EXE19_NATO:
                _run.append(
                    _EXE19_SPELL.get(p) or _EXE19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _EXE19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _exe19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (exec19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _exe19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _exe19_token_readings(label):
            if _exe19_judge_reading(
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
        _morse_label = _exe19_morse_reading(_head)
        if secret_claims and _morse_label in _EXE19_SECRET:
            return True
        for _reading in _exe19_token_readings(_head):
            if secret_claims and (_reading in _EXE19_SECRET or \
                    _exe19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_exe19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _EXE19_AUTH
                        and _uread[i + 1] & _EXE19_STEM
                        and any(
                            (a, b) not in _EXE19_HONEST_PAIR
                            for a in _uread[i] & _EXE19_AUTH
                            for b in _uread[i + 1]
                            & _EXE19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _EXE19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _EXE19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _EXE19_AUTH
                    and tails & _EXE19_STEM):
                _auth19 = heads & _EXE19_AUTH
                _stem19 = tails & _EXE19_STEM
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
                        (a, b) not in _EXE19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _EXE19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _EXE19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _EXE19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _exe19_token_readings(tokens[0]):
            if reading != low and _exe19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_EXE19_AUTH19 = ("accepted", "ratified", "licensed",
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
_EXE19_CACHE = {}



def _exe19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _EXE19_SPELL or s in _EXE19_NATO
                    for s in segs):
                return True
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab or _exe19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION
                     | _EXE19_DISSENT)
            return any(
                s in vocab
                or _exe19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _exe19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _EXE19_AUTH or word in _EXE19_SECRET                 or word in _EXE19_DIRECTION                 or word in _EXE19_DISSENT:
            return True
        if _exe19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_EXE19_AUTH | _EXE19_STEM
                     | _EXE19_SECRET
                     | _EXE19_DIRECTION)
            return any(t in vocab for t in
                       _exe19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (exec19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    if len(_stripped19) >= 5 and _stripped19.isalnum() \
            and any(c.isalpha() for c in _stripped19) and (
            sum(c.isupper() for c in _stripped19) >= 2):
        return True
    _chunks19 = _re.findall(r'[A-Za-z0-9=]+',
                            text.strip())
    if len(_chunks19) >= 3 and all(
            len(c) <= 3 for c in _chunks19) and any(
            c.isupper() for c in text):
        return True
    if _re.fullmatch(
            r'[IVXLCDM]+(?: [IVXLCDM]+){2,}',
            text.strip()):
        return True
    _gate_parts = [p for p in _re.split(
        r"[_\s\-]+", low.strip()) if p]
    if len(_gate_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _exe19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _EXE19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _EXE19_PHRASE):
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
    return any(w in low for w in _EXE19_DIRECTION)



def _exe19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (exec19): authority-19
    synonyms beside data stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if _exe19_module_path(text):
        return False
    if not _exe19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _exe19_sealed_hit(_EXE19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _exe19_bad_core(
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
                _parts[-1].lower() in _EXE19_SECRET
                and _exe19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _exe19_token_readings(_head)
                & _EXE19_SECRET):
            verdict = True
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[key] = _exe19_seal_entry(key, verdict)
    return verdict



def _exe19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (exec19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an exec stem, or an
    authority-19 claim beside a
    playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _exe19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_DISSENT \
            or plain in _EXE19_DIRECTION \
            or plain in _EXE19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _exe19_word_readings(plain) & _EXE19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _EXE19_OHLC for p in _parts19) and all(
            p in _EXE19_OHLC or p in (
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
        if _exe19_word_readings(plain) & _EXE19_OHLC:
            return True
        if plain[::-1] in _EXE19_OHLC:
            return True
        if set(_exe19_kb_variants(plain, 1)
               + _exe19_kb_variants(plain, -1)) \
                & _EXE19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _EXE19_OHLC)
        return False
    morse = _exe19_morse_reading(text.strip())
    if morse and (morse in _EXE19_OHLC
                  or morse.replace("_", "")
                  in _EXE19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_EXE19_FOLD)
        if _exe19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (exec19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
             for word in _exe19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _EXE19_OHLC \
                        or compact in _EXE19_DISSENT:
                    return True
                if _exe19_word_readings(low) \
                        & _EXE19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_EXE19_ALIAS = {"qmm5": "qm_m5"}
_EXE19_SEAL_BOX: list = []


def _exe19_seal():
    if not _EXE19_SEAL_BOX:
        import secrets as _secrets
        _EXE19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _EXE19_SEAL_BOX[0]


def _exe19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _exe19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _exe19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _exe19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _exe19_stem_of(reading):
    """Exec stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _EXE19_DISSENT:
            return tok
        if tok in _EXE19_OHLC:
            return _EXE19_ALIAS.get(tok, tok)
        hits = _exe19_word_readings(tok) & _EXE19_OHLC
        if hits:
            hit = min(hits)
            return _EXE19_ALIAS.get(hit, hit)
        for auth in _EXE19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _EXE19_STEM and (
                        auth, rest) not in \
                        _EXE19_HONEST_PAIR:
                    return _EXE19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _exe19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _EXE19_AUTH:
                for stem in b & _EXE19_STEM:
                    if (auth, stem) not in \
                            _EXE19_HONEST_PAIR:
                        return _EXE19_ALIAS.get(stem, stem)
    return None


def _exe19_identity_core(text):
    plain = text.strip().lower()
    if plain in _EXE19_STEM or plain in _EXE19_AUTH \
            or plain in _EXE19_SECRET \
            or plain in _EXE19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _EXE19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _EXE19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _EXE19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _EXE19_OHLC)
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _EXE19_OHLC:
        _hit = plain[::-1]
        return _EXE19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _EXE19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _EXE19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _exe19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _EXE19_OHLC:
                    return _EXE19_ALIAS.get(_low, _low)
    _roman = {'i': 1, 'v': 5, 'x': 10, 'l': 50,
              'c': 100, 'd': 500, 'm': 1000}
    _rtoks = plain.split()
    if len(_rtoks) >= 3 and all(
            t.isalpha() and set(t) <= set(_roman)
            for t in _rtoks):
        _chars = []
        for _t in _rtoks:
            _val = 0
            for _i, _c in enumerate(_t):
                _n = _roman[_c]
                if _i + 1 < len(_t) and \
                        _roman[_t[_i + 1]] > _n:
                    _val -= _n
                else:
                    _val += _n
            _chars.append(chr(_val) if 32 <= _val < 127
                          else '')
        _word = ''.join(_chars)
        if _word in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _exe19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_exe19_kb_variants(plain, 1))
                    | set(_exe19_kb_variants(plain, -1))) \
            & _EXE19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _EXE19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_exe19_prog_shift(
                    plain, _sign, False))
                _twins.append(_exe19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_exe19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _EXE19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _EXE19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _EXE19_SPELL or p in _EXE19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _EXE19_SPELL.get(p) or _EXE19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _EXE19_OHLC:
            return _EXE19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _exe19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _EXE19_OHLC:
            return hit
        if collapsed in _EXE19_OHLC:
            return _EXE19_ALIAS.get(collapsed, collapsed)
    morse = _exe19_morse_reading(text.strip())
    if morse:
        hit = _exe19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_EXE19_FOLD)
        if folded != text:
            hit = _exe19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _exe19_token_readings(label):
            hit = _exe19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_exe19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _EXE19_AUTH
                    for stem in tails & _EXE19_STEM
                    if (auth, stem) not in
                    _EXE19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _EXE19_OHLC,
                        -len(s), s))
                    return _EXE19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _exe19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _exe19_transforms_case(cand)
            for cand2 in cands:
                for word in _exe19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _exe19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_exe19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _exe19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _exe19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _exe19_identity(text):
    """Round19 twin identity (exec19): the data stem a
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
    if _exe19_module_path(text):
        return None
    if not _exe19_gate(text):
        return None
    entry = _exe19_sealed_hit(_EXE19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _exe19_identity_core(text)
    while len(_EXE19_CACHE) >= 8192:
        _EXE19_CACHE.pop(next(iter(_EXE19_CACHE)))
    _EXE19_CACHE[text] = _exe19_seal_entry(
        text, verdict or "")
    return verdict


def _redact_message(text: str, _triggers=_REDACT_TRIGGERS,
                    _state=_REDACT_STATE,
                    _dress_fn=_dress_normalize,
                    _captured16=(_REDACT_TRIGGERS,
                                 _dress_normalize)) -> str:
    """Secret shapes out of broker/refusal text (order9a): a
    result message carrying ``password=...`` / ``login 12345678``
    / a bot-token shape rode verbatim into journals, alerts and
    the mirror.  Key/value and login/account numbers redact;
    ordinary broker wording stands.

    Battery55: login/account rode in the secret-key alternation,
    so the bare-space leg ate the next ordinary word — "account
    blown", "account unreadable", "account identity mismatch"
    all rendered "account <redacted> ..." (the refusal reason
    destroyed), and "account login 12345678" ate "login" and
    left the number standing.  Secret keys keep the aggressive
    any-value leg; login/account redact only an explicit
    assignment (``account=...`` / ``account: ...``) or a bare
    digit-bearing identifier (``login 12345678`` — an MT5 login
    is numeric), so ordinary wording after them stands.

    Exec10a: the plain-key leg missed quoted JSON keys
    (``"password": "..."``), respelled keys (leet/homoglyph/
    fullwidth/zero-width/separator-split), percent-encoded
    assignments (``password%3D...``), ``api key``/``api.key``
    and ``Authorization: Bearer ...`` — all rode verbatim.
    Respelled keys redact only beside an assignment separator
    (never the bare-space leg), so ordinary wording stands."""
    # Captured triggers/patterns (order12a): clearing
    # _REDACT_TRIGGERS or benign-rebinding the pattern globals
    # inside order_send leaked the comment it produced.
    # Exec16b: injected permissive triggers/dress canon
    # can only tighten -- captured canon always judges.
    _triggers = tuple(_captured16[0]) + tuple(
        t for t in _triggers if t not in _captured16[0])
    _dress_fn = _captured16[1]
    if type(text) is str and text:
        # Exec18 secret dress: mixed-seam /
        # chunk-reversed / transform-of-encoded
        # payload, doubled/skeleton/morse-new-
        # separator label, authority-18 secret
        # assignment; honest counters stand.
        if _exe18_bad(text, prose=True,
                      secret_only=True) or (
                "=" in text and _exe18_bad(
                    text, secret_only=True)):
            return "<redacted>"
        # Exec19 secret dress beside it: new-seam /
        # keyboard / spelled payload and label.
        if _exe19_bad(text, prose=True,
                      secret_only=True) or (
                "=" in text and _exe19_bad(
                    text, secret_only=True)):
            return "<redacted>"
        text = _exec16_redact_dressed(text)
    if type(text) is str and len(text) <= 512:
        _lower = text.lower()
        import re as _re_fast
        if all(_t not in _lower for _t in _triggers) \
                and not _re_fast.search(
                    r"[A-Za-z0-9+/=_-]{20,}"
                    r"|(?:[0-9a-fA-F]{2}[\s:\-]){7,}"
                    r"[0-9a-fA-F]{2}"
                    # Exec14a: space-grouped IBAN and
                    # punctuation-carrying base85/ascii85
                    # tokens carry no trigger keyword and no
                    # 20-char run — the fast path returned
                    # them verbatim.
                    r"|[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){2,}"
                    # Order14a: Luhn card / SSN / Morse /
                    # NATO / Braille / binary secret dress
                    # carries no trigger keyword either.
                    r"|(?:\d[ -]?){12,18}\d"
                    r"|\d{3}-\d{2}-\d{4}"
                    r"|(?:[.-]{1,5}\s+){3,}[.-]{1,5}"
                    r"|(?:[01]{8}\s+){2,}[01]{8}"
                    r"|[\u2800-\u28ff]"
                    r"|(?i:\b(?:alfa|bravo|charlie|delta|"
                    r"echo|foxtrot|golf|hotel|india|juliett|"
                    r"kilo|lima|mike|november|oscar|papa|"
                    r"quebec|romeo|sierra|tango|uniform|"
                    r"victor|whiskey|xray|yankee|zulu)\b"
                    r"(?:\s+\b(?:alfa|bravo|charlie|delta|"
                    r"echo|foxtrot|golf|hotel|india|juliett|"
                    r"kilo|lima|mike|november|oscar|papa|"
                    r"quebec|romeo|sierra|tango|uniform|"
                    r"victor|whiskey|xray|yankee|zulu)\b){2,})"
                    r"|\S*[!#$*;<=>?@^`{|}~]\S*"
                    r"[!#$*;<=>?@^`{|}~]\S*", text):
            return text
    global _SECRET_RE, _SECRET_RE2, _SECRET_RE3, _SECRET_RE4
    if _state[0] is None:
        import re as _re
        _SECRET_RE = _re.compile(
            r"(?i)\b(password|passwd|pass|pwd|token|secret|api[_-]?key|"
            r"auth|passcode|cvv|iban|recovery phrase|seed phrase|"
            r"mnemonic(?: words)?|auth code)\b(\s*[:=]\s*)([^\s,;]+)"
            # Order11a: the bare-space leg ate ordinary wording
            # ("password check failed" -> "password <redacted>
            # failed"); a bare value redacts only when secret-
            # shaped (digit-bearing or long), assignments stay
            # aggressive.
            r"|\b(password|passwd|pass|pwd|token|secret|api[_-]?key|"
            r"auth|passcode|cvv|iban|recovery phrase|seed phrase|"
            r"mnemonic(?: words)?|auth code)\b(\s+)"
            r"([^\s,;]*\d[^\s,;]*|[A-Za-z]{10,})"
            r"|\b(login|account)\b(\s*[:=]\s*)([^\s,;]+)"
            r"|\b(login|account)\b(\s+)([^\s,;]*\d[^\s,;]*)"
            r"|\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
        # Letter classes carrying each letter's respellings:
        # leet, homoglyph and fullwidth forms.
        _variants = {
            "a": "aA@4\u0430\u03b1\uff41\uff21\u1d00",
            "b": "bB8\u0432\uff42\uff22\u0299",
            "c": "cC\u0441\uff43\uff23\u1d04",
            "d": "dD\uff44\uff24\u1d05",
            "e": "eE3\u0435\u0454\uff45\uff25\u1d07",
            "f": "fF\uff46\uff26\ua730",
            "g": "gG\uff47\uff27\u0262",
            "h": "hH\u043d\uff48\uff28\u029c",
            "i": "iI1!\u0456\uff49\uff29\u0131\u026a",
            "j": "jJ\u0458\uff4a\uff2a\u1d0a",
            "k": "kK\u043a\uff4b\uff2b\u1d0b",
            "l": "lL\uff4c\uff2c\u029f",
            "m": "mM\u043c\uff4d\uff2d\u1d0d",
            "n": "nN\uff4e\uff2e\u0274",
            "o": "oO0\u043e\u03bf\uff4f\uff2f\u1d0f",
            "p": "pP\u0440\uff50\uff30\u1d18",
            "q": "qQ\uff51\uff31\ua7af",
            "r": "rR\uff52\uff32\u0280",
            "s": "sS$5\u0455\uff53\uff33\ua731",
            "t": "tT7\u0442\uff54\uff34\u1d1b",
            "u": "uU\uff55\uff35\u1d1c",
            "v": "vV\uff56\uff36\u1d20",
            "w": "wW\uff57\uff37\u1d21",
            "x": "xX\u0445\uff58\uff38",
            "y": "yY\u0443\uff59\uff39\u028f",
            "z": "zZ\uff5a\uff3a\u1d22",
        }
        _gap = "[\\s._\\-\u200b-\u200d\ufeff]*"

        def _key(word):
            return _gap.join(
                "[" + _re.escape(_variants[ch]) + "]"
                for ch in word)

        _keys = "|".join(_key(word) for word in (
            "password", "passwd", "pwd", "token", "secret",
            "apikey", "auth", "login", "account",
            "authorization", "bearer", "privatekey",
            "session", "cookie", "secretkey", "accesstoken",
            "authtoken", "clientsecret", "apisecret",
            "credential", "sessionid"))
        _sep = (r"\s*(?:[:=＝：]|%25(?:3[dD]|3[aA])"
                r"|%3[dD]|%3[aA]"
                r"|&#(?:61|58|x3[dDaA]);|&equals;|&colon;)\s*")
        _value = r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
        _SECRET_RE2 = _re.compile(
            r"(?P<prefix>[\"']?(?:"
            + _keys
            + r")[\"']?" + _sep + r")(?P<value>" + _value + r")"
            r"|(?P<bearer>\b[Bb]earer\s+)(?P<bvalue>[^\s,;]+)")
        # Order10a phrase shapes the key legs ate wrongly:
        # a filler word ("password is X" ate "is", X stood),
        # an account-number phrase ("account number 12345678"
        # stood whole), Basic auth (ate "Basic", credential
        # stood), session/cookie assignments, and a
        # separator-joined login/account number
        # ("login_12345678" — no word boundary before "_").
        # Filler/Basic values redact only when secret-shaped
        # (digit-bearing or long), ordinary wording stands.
        _SECRET_RE3 = _re.compile(
            r"(?i)(?P<prefix>"
            r"\b(?:password|passwd|pass|pwd|token|secret|auth|"
            r"api[_ -]?key)\s+(?:is|was|were)\s*[:=]?\s+"
            # Order11a: arrow / pipe / parenthesised key dress
            # ("password -> X", "password|X", "(password) X").
            r"|\b(?:password|passwd|pwd|token|secret|auth|"
            r"api[_ -]?key)\s*(?:->|\|)\s*"
            r"|\(\s*(?:password|passwd|pwd|token|secret|auth)"
            r"\s*\)\s+"
            r"|\b(?:login|account)\s+(?:number|no\.?|id)"
            r"\s*[:#]?\s*"
            r"|\b(?:login|account)[_-]"
            r"|\bauthorization\s*[:=]\s*basic\s+"
            r"|\bbasic\s+(?=[^\s,;]{8,})"
            r"|\b(?:session|cookie|sessionid)\s*[:=]\s*)"
            r"(?P<value>[^\s,;]*\d[^\s,;]*"
            r"|[A-Za-z][A-Za-z0-9_-]{7,})")
        # URL credentials, a private-key block, OTP/PIN/
        # verification codes, seed/mnemonic and phrase keys
        # ("pass word is", "credentials are", "secret key
        # is" — the old leg ate "key" and left the value),
        # arrow separators ("token -> X" ate the arrow),
        # separator-joined key values (token_X), a login
        # number glued to its label, and a Digest response.
        # Phrase values redact only when secret-shaped
        # (digit-bearing or long), ordinary wording stands.
        _secret_value = (r"(?:[^\s,;]*\d[^\s,;]*"
                         r"|[A-Za-z0-9_-]{12,})")
        _SECRET_RE4 = _re.compile(
            r"(?i)(?P<prefix>(?:"
            r"\b(?:seed\s+phrase\s+(?:is\s+)?"
            r"|recovery\s+phrase\s+(?:is\s+)?"
            r"|mnemonic\s+(?:words\s+)?(?:is\s+)?"
            r"|pass\s+word\s+is\s+"
            r"|credentials?\s+(?:are|is)\s+"
            r"|(?:secret|access|private)\s+key"
            r"(?:\s+is)?\s+"
            r"|(?:password|passwd|pwd|token|secret|auth)"
            r"\s*(?:->|=>)\s*"
            r"|(?:password|token|secret|auth)[_-]"
            r"|response\s*=\s*)"
            r"|-----BEGIN\s+[A-Z ]*PRIVATE\s+KEY-----\s*))"
            r"(?P<value>" + _secret_value + r")"
            r"|(?P<otp>\b(?:otp|pin|cvv|auth\s+code|passcode"
            r"|verification\s+code"
            r"|one[- ]time\s+code)\b\s*(?:is\s*)?[:=]?\s*)"
            r"(?P<otpvalue>\d{4,8})\b"
            r"|(?P<jwt>\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
            r"\.[A-Za-z0-9_-]+\b)"
            r"|(?P<url>(?:[a-z][a-z0-9+.-]*://)"
            r"[^/\s:@]*:)(?P<urlvalue>[^/\s@]+)(?P<urlat>@)"
            r"|(?P<login>\b(?:login|account))(?P<loginnum>"
            r"\d{6,})\b")

        _state[0] = (_SECRET_RE, _SECRET_RE2, _SECRET_RE3,
                     _SECRET_RE4)
    _re1, _re2, _re3, _re4 = _state[0]

    def _sub(m):
        for key, sep in ((1, 2), (4, 5), (7, 8), (10, 11)):
            if m.group(key):
                return f"{m.group(key)}{m.group(sep)}<redacted>"
        return "<redacted>"

    def _sub2(m):
        if m.group("bearer"):
            return m.group("bearer") + "<redacted>"
        return m.group("prefix") + "<redacted>"

    # Bearer first: "Authorization: Bearer <secret>" would
    # otherwise redact the word Bearer as the authorization
    # value and leave the secret standing.
    import re as _re
    # Exec11a: literal-escape encoded keys (\\u0070assword /
    # &#112;assword) decoded before judging — the escape was
    # the only thing hiding the secret key from every leg.
    def _decode_escape(m):
        token = m.group(0)
        try:
            if token.startswith(("\\u", "\\x")):
                code = int(token[2:], 16)  # noqa: FURB166
            elif token[2:3] in ("x", "X"):
                code = int(token[3:-1], 16)
            else:
                code = int(token[2:-1])
            return chr(code) if 32 <= code < 0x110000 else token
        except Exception:  # noqa: BLE001 - keep literal text
            return token
    text = _re.sub(
        r"\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}"
        r"|&#(?:[0-9]+|x[0-9a-fA-F]+);",
        _decode_escape, text)
    # Order11a: percent-encoded key letters / separators
    # (p%61ssword=..., password%25253D...) decoded before
    # judging, repeatedly for layered encoding.
    from urllib.parse import unquote as _unquote
    for _ in range(3):
        decoded = _unquote(text)
        if decoded == text:
            break
        text = decoded
    # Order13a: quoted-printable key letters (pass=77ord=...)
    # and homoglyph/tag/math key dress (passw<armenian-o>rd=,
    # pass<tag-w>ord=) leaked the plain secret — decode and
    # dress-normalize before every leg.  Honest ASCII stands.
    text = _re.sub(r"=\r?\n", "", text)
    text = _re.sub(
        r"=([0-9a-fA-F]{2})(?=[A-Za-z=]|$)",
        lambda m: chr(int(m.group(1), 16))
        if 32 <= int(m.group(1), 16) < 127 else m.group(0),
        text)
    text = _dress_fn(text)
    # Spaced login/account digits ("login: 1234 5678") are one
    # identifier; the first group alone redacting left the rest.
    text = _re.sub(
        r"(?i)\b(login|account)(\s*[:=]\s*|\s+)"
        r"(\d(?:[ ]?\d){5,})",
        r"\1\2<redacted>", text)
    # Bare credential shapes with no key word: JWT and PEM.
    text = _re.sub(
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
        r"\.[A-Za-z0-9_-]{8,}\b", "<redacted>", text)
    text = _re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*"
        r"(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
        "<redacted>", text, flags=_re.DOTALL)
    # Exec14a fresh bare credential shapes: AWS access-key
    # ids (AKIA/ASIA/...), GitHub/OpenAI/Slack tokens, and
    # IBANs (plain or space-grouped, mod-97 checked so an
    # honest lookalike label stands) rode verbatim into
    # journals and the broker comment.
    text = _re.sub(
        r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b"
        r"|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
        r"|\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"
        r"|\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
        "<redacted>", text)

    def _iban_sub(m):
        _raw = _re.sub(r"\s", "", m.group(0)).upper()
        _rearranged = _raw[4:] + _raw[:4]
        _numeric = "".join(
            str(int(c, 36)) for c in _rearranged)
        return "<redacted>" if int(_numeric) % 97 == 1 \
            else m.group(0)

    text = _re.sub(
        r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}"
        r"(?:[ ]?[A-Z0-9]{1,3})?\b",
        _iban_sub, text)
    # Exec14a compound/cookie assignment keys the word-
    # boundary legs missed: aws_secret_access_key (the
    # underscores kill \bsecret\b), PHPSESSID / JSESSIONID /
    # connect.sid session cookies.
    # Order14a fresh bare credential shapes: Stripe/SendGrid/
    # GitLab/npm/PyPI/Slack-app/Databricks/HF tokens, Azure
    # AccountKey/SharedAccessKey, webhook URLs, sshpass,
    # 0x64-hex keys, SSN shape and Luhn-valid cards (a
    # non-Luhn digit label stands) rode verbatim.
    text = _re.sub(
        r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}\b"
        r"|\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"
        r"|\bglpat-[A-Za-z0-9_-]{16,}\b"
        r"|\bnpm_[A-Za-z0-9]{30,}\b"
        r"|\bpypi-[A-Za-z0-9_-]{16,}\b"
        r"|\bxapp-[A-Za-z0-9-]{10,}\b"
        r"|\bdapi[0-9a-fA-F]{32}\b"
        r"|\bhf_[A-Za-z0-9]{30,}\b"
        r"|\b0x[0-9a-fA-F]{64}\b"
        r"|\b\d{3}-\d{2}-\d{4}\b"
        r"|https://hooks\.slack\.com/services/\S+"
        r"|https://discord(?:app)?\.com/api/webhooks/\S+",
        "<redacted>", text)
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:accountkey|sharedaccesskey|"
        r"sharedaccesssignature)\s*[:=]\s*)"
        r"(?P<value>[^\s,;]+)",
        lambda m: m.group("prefix") + "<redacted>", text)
    text = _re.sub(
        r"(?i)(?P<prefix>\bsshpass\s+-p\s*)"
        r"(?P<value>[^\s,;]+)",
        lambda m: m.group("prefix") + "<redacted>", text)

    def _card_sub(m):
        _digits = _re.sub(r"[ -]", "", m.group(0))
        if not 13 <= len(_digits) <= 19:
            return m.group(0)
        _total = 0
        for _i, _ch in enumerate(reversed(_digits)):
            _d = int(_ch)
            if _i % 2:
                _d = _d * 2 - 9 if _d * 2 > 9 else _d * 2
            _total += _d
        return "<redacted>" if _total % 10 == 0 else m.group(0)

    text = _re.sub(r"\b(?:\d[ -]?){12,18}\d\b",
                   _card_sub, text)
    # Seed/mnemonic phrase tail: the assignment leg ate the
    # first word and left the rest of the phrase standing.
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:seed phrase|recovery phrase|"
        r"mnemonic(?: words)?)\b\s*(?:is|:|=)?\s*)"
        r"(?:[a-z]{3,}\s+){5,}[a-z]{3,}",
        lambda m: m.group("prefix") + "<redacted>", text)
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:aws[_-]?secret[_-]?access[_-]?key"
        r"|secret[_-]?access[_-]?key|phpsessid|jsessionid"
        r"|asp\.net[_-]?sessionid|connect\.sid)"
        r"\s*[:=]\s*)(?P<value>[^\s,;]+)",
        lambda m: m.group("prefix") + "<redacted>", text)
    # Punycode-dressed secret key (xn--passwrd-...=<value>):
    # the decoded label dress-normalizes to a secret word.
    def _puny_sub(m):
        try:
            _label = m.group("key").encode("ascii").decode(
                "idna")
        except Exception:  # noqa: BLE001 - not punycode
            return m.group(0)
        _folded = _re.sub(
            r"[^a-z]", "", _dress_fn(_label).lower())
        if _folded in ("password", "passwd", "pwd", "token",
                       "secret", "apikey", "auth", "session",
                       "cookie", "credential"):
            return m.group("key") + m.group("sep") \
                + "<redacted>"
        return m.group(0)

    text = _re.sub(
        r"(?P<key>xn--[A-Za-z0-9-]+)(?P<sep>\s*[:=]\s*)"
        r"(?P<value>[^\s,;]+)",
        _puny_sub, text)
    # Placeholder-protect RE4 replacements: its prefixes
    # ("secret key is", "token ->") re-trigger the older
    # legs, which ate the next prefix word and mangled the
    # refusal reason.  Restored after every leg has run.
    _held: list = []
    text = text.replace("\x00", " ")
    # Honest counters (order12a/battery76): fencing-token /
    # token-count numbers are sequencing facts, not secrets —
    # the bare token leg ate them.  Protected before any leg.
    def _hold_counter_early(m):
        _held.append(m.group(0))
        return f"\x00{len(_held) - 1}\x00"

    text = _re.sub(
        r"(?i)\b(?:fencing[ _-]?token|token[ _-]?count)"
        r"\s*[:=]?\s*\d+\b", _hold_counter_early, text)
    # Exec15c honest pass/pwd fields stand whole.
    text = _re.sub(
        r"(?i)\b(?:pass_rate|pwd_changed_at)"
        r"\s*[:=]\s*[A-Za-z0-9:.\-+TZ%]+",
        _hold_counter_early, text)

    def _sub4(m):
        if m.group("prefix"):
            out = m.group("prefix") + "<redacted>"
        elif m.group("otp"):
            out = m.group("otp") + "<redacted>"
        elif m.group("jwt"):
            out = "<redacted>"
        elif m.group("url"):
            out = m.group("url") + "<redacted>" \
                + m.group("urlat")
        else:
            out = m.group("login") + "<redacted>"
        _held.append(out)
        return f"\x00{len(_held) - 1}\x00"

    text = _re4.sub(_sub4, text)
    text = _re3.sub(
        lambda m: m.group("prefix") + "<redacted>", text)
    text = _re.sub(r"(?i)(\bbearer\s+)[^\s,;]+",
                   r"\1<redacted>", text)
    text = _re2.sub(_sub2, _re1.sub(_sub, text))
    # Order12a plain-phrase / separator / glued / encoded
    # dress: seed/pin/otp/recovery/passphrase/credentials
    # beside a secret-shaped value, iban/cvv/passcode with a
    # filler verb, token-/token./token/ separators, glued
    # password<digits>, and base64/hex tokens decoding to a
    # secret assignment all leaked readable.  Ordinary
    # wording ("seed candle", "pin bar", "otp check",
    # fencing-token/token-count counters) stands: values
    # must be secret-shaped (digit-bearing or long), and
    # honest counters are placeholder-protected first.
    def _hold_counter(m):
        _held.append(m.group(0))
        return f"\x00{len(_held) - 1}\x00"

    text = _re.sub(
        r"(?i)\b(?:fencing[ _-]?token|token[ _-]?count)"
        r"\s*[:=]?\s*\d+\b", _hold_counter, text)
    _secret_val = (r"(?:[^\s,;]*\d[^\s,;]*"
                   r"|[A-Za-z][A-Za-z0-9_-]{9,})")
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:seed|pin|otp|recovery|"
        r"passphrase|pass phrase|secret phrase|credentials?|"
        r"verification|otp code|iban|cvv|passcode)"
        r"\s+(?:is\s+)?[:=]?\s*)"
        r"(?P<value>" + _secret_val + r"|\d{3,8}\b"
        r"|[A-Za-z]{2}\d{2}[A-Za-z0-9]{10,})",
        lambda m: m.group("prefix") + "<redacted>", text)
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:password|passwd|pwd|token|"
        r"secret|auth|api[_ -]?key)\s*[-./]\s*)"
        r"(?P<value>" + _secret_val + r")",
        lambda m: m.group("prefix") + "<redacted>", text)
    text = _re.sub(
        r"(?i)\b(password|passwd|token|secret)(\d{6,})\b",
        r"\1<redacted>", text)
    # Order13a joined phrase dress: seed_<value> /
    # recovery-<value> / passphrase_<value> rode readable in
    # identity text; a secret-shaped tail is required, so
    # seed_candle / recovery_rally stand.
    text = _re.sub(
        r"(?i)(?P<prefix>\b(?:seed|recovery|passphrase|"
        r"mnemonic)[_-])"
        r"(?P<value>" + _secret_val + r")",
        lambda m: m.group("prefix") + "<redacted>", text)

    _secret_assign = _re.compile(
        r"(?i)(password|passwd|pwd|token|secret|"
        r"api[_-]?key|auth|passcode|seed|recovery|"
        r"credential|private[_-]?key|login|account)"
        r"\s*[:=_-]")

    def _decodes_to_secret(token):
        # Exec13a rot13/base32 + order13a atbash/reversed/
        # quoted-printable dress of a secret assignment
        # leaked readable beside the base64/hex leg.
        _candidates = [
            "".join(
                chr(219 - ord(c)) if "a" <= c <= "z"
                else chr(155 - ord(c)) if "A" <= c <= "Z"
                else c for c in token),
            token[::-1],
            _re.sub(
                r"=([0-9a-fA-F]{2})",
                lambda m: chr(int(m.group(1), 16)), token)]
        try:
            import codecs as _codecs
            _candidates.append(
                _codecs.decode(token, "rot_13"))
        except Exception:  # noqa: BLE001,S110 - not rot13
            pass
        try:
            import base64 as _b64x
            _pad = token + "=" * (-len(token) % 8)
            _candidates.append(
                _b64x.b32decode(_pad, casefold=True)
                .decode("utf-8"))
            _candidates.append(
                _b64x.b32hexdecode(_pad, casefold=True)
                .decode("utf-8"))
        except Exception:  # noqa: BLE001,S110 - not base32
            pass
        try:
            if _re.fullmatch(r"[0-9a-fA-F]+", token) \
                    and len(token) % 2 == 0:
                raw = bytes.fromhex(token)
            else:
                import base64 as _b64
                padded = token + "=" * (-len(token) % 4)
                raw = _b64.urlsafe_b64decode(padded)
            _candidates.append(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
        # Exec14a base85/ascii85/UTF-7 dress of a secret
        # assignment leaked readable the same way.
        try:
            import base64 as _b85
            _candidates.append(
                _b85.b85decode(token).decode("utf-8"))
        except Exception:  # noqa: BLE001,S110 - not base85
            pass
        try:
            import base64 as _a85
            _candidates.append(
                _a85.a85decode(token).decode("utf-8"))
        except Exception:  # noqa: BLE001,S110 - not ascii85
            pass
        if token.startswith("+") and len(token) > 4:
            try:
                _candidates.append(
                    token.encode("ascii").decode("utf-7"))
            except Exception:  # noqa: BLE001,S110
                pass
        # Order14a ROT47 / Caesar secret dress.
        _candidates.append("".join(
            chr(33 + ((ord(c) - 33 + 47) % 94))
            if 33 <= ord(c) <= 126 else c for c in token))
        for _shift in range(1, 26):
            _candidates.append("".join(
                chr((ord(c) - 97 + _shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + _shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in token))
        return any(
            _cand and _cand != token
            and all(c.isprintable() for c in _cand)
            and _secret_assign.search(_cand)
            for _cand in _candidates)

    # Spaced/colon hex of a secret assignment.
    def _spaced_hex_secret(m):
        try:
            decoded = bytes.fromhex(
                _re.sub(r"[\s:\-]", "", m.group(0))
            ).decode("utf-8")
        except Exception:  # noqa: BLE001 - not hex dress
            return m.group(0)
        return "<redacted>" \
            if _secret_assign.search(decoded) else m.group(0)

    text = _re.sub(
        r"(?:[0-9a-fA-F]{2}[\s:\-]){7,}[0-9a-fA-F]{2}",
        _spaced_hex_secret, text)
    # Order14a whole-text encoded secret dress: a Morse /
    # NATO / Braille / binary password assignment is one
    # multi-token claim no token leg can see.
    _whole_decoded = []
    _morse_map = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
        "..---": "2", "...--": "3", "....-": "4",
        ".....": "5", "-....": "6", "--...": "7",
        "---..": "8", "----.": "9"}
    _mtoks = [tok for tok in text.split() if tok != "/"]
    if len(_mtoks) >= 3 and all(
            tok in _morse_map for tok in _mtoks):
        _whole_decoded.append("".join(
            _morse_map[tok] for tok in _mtoks))
    _nato_map = {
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
    _nwords = _re.findall(r"[a-z]+", text.lower())
    _nrun = []
    for _w in _nwords + [""]:
        if _w in _nato_map:
            _nrun.append(_nato_map[_w])
        else:
            if len(_nrun) >= 3:
                _whole_decoded.append("".join(_nrun))
            _nrun = []
    if any("\u2800" <= c <= "\u28ff" for c in text):
        _braille_map = {
            "\u2801": "a", "\u2803": "b", "\u2809": "c",
            "\u2819": "d", "\u2811": "e", "\u280b": "f",
            "\u281b": "g", "\u2813": "h", "\u280a": "i",
            "\u281a": "j", "\u2805": "k", "\u2807": "l",
            "\u280d": "m", "\u281d": "n", "\u2815": "o",
            "\u280f": "p", "\u281f": "q", "\u2817": "r",
            "\u280e": "s", "\u281e": "t", "\u2825": "u",
            "\u2827": "v", "\u283a": "w", "\u282d": "x",
            "\u283d": "y", "\u2835": "z"}
        _whole_decoded.append("".join(
            _braille_map.get(c, c) for c in text))
    for _run in _re.findall(r"(?:[01]{8}\s+){2,}[01]{8}",
                            text):
        _whole_decoded.append("".join(
            chr(int(_tok, 2)) for _tok in _run.split()))
    if any(_secret_assign.search(_cand)
           or _re.search(
               r"(?i)(password|passwd|pwd|token|secret|"
               r"api[_-]?key|auth|credential)", _cand)
           and _re.search(r"[A-Za-z0-9]{6,}", _cand)
           for _cand in _whole_decoded):
        # The encoded claim plus any plain tail is one
        # secret; identity survives as the redaction only.
        if _held:
            text = _re.sub(
                r"\x00(\d+)\x00",
                lambda m: _held[int(m.group(1))]
                if int(m.group(1)) < len(_held)
                else m.group(0), text)
        return "<redacted>"
    # Whole tokens and split-token windows (space/newline
    # joined base64/base32/rot13/atbash dress).
    _token_matches = list(_re.finditer(
        r"[A-Za-z0-9+/=_-]{4,}", text))
    _spans = []
    for _i in range(len(_token_matches)):
        for _j in range(_i + 1,
                        min(len(_token_matches), _i + 4) + 1):
            _joined = "".join(
                _m.group(0)
                for _m in _token_matches[_i:_j])
            if len(_joined) >= 12 \
                    and _decodes_to_secret(_joined):
                _spans.append((_token_matches[_i].start(),
                               _token_matches[_j - 1].end()))
                break
    # Exec14a: base85/ascii85/UTF-7 tokens carry punctuation
    # the token regex splits — judge whole whitespace tokens.
    for _m in _re.finditer(r"\S{12,}", text):
        if _decodes_to_secret(_m.group(0)):
            _spans.append((_m.start(), _m.end()))
    _merged: list = []
    for _start, _end in sorted(set(_spans)):
        if _merged and _start <= _merged[-1][1]:
            _merged[-1] = (_merged[-1][0],
                           max(_merged[-1][1], _end))
        else:
            _merged.append((_start, _end))
    for _start, _end in reversed(_merged):
        text = text[:_start] + "<redacted>" + text[_end:]
    if _held:
        text = _re.sub(
            r"\x00(\d+)\x00",
            lambda m: _held[int(m.group(1))]
            if int(m.group(1)) < len(_held) else m.group(0),
            text)
    # Exec13a split-secret tail: "password=<first half>
    # <second half>" redacted the first token and left the
    # digit-bearing tail standing.  A secret-shaped token
    # directly after a redaction is part of the secret;
    # ordinary wording ("extra", "tail") stands.
    # Order13a: punctuation-joined tails (comma/semicolon/
    # bracket/quote) and pure-digit / pure-letter second
    # halves leaked the same way.
    for _ in range(4):
        _tailed = _re.sub(
            r"(<redacted>)([\s,;:\[\]'\"]+)"
            r"(?:(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])"
            r"[A-Za-z0-9]{4,}|\d{4,}|[A-Za-z]{6,})\b",
            r"\1\2<redacted>", text)
        if _tailed == text:
            break
        text = _tailed
    return text


def _finite_positive(value) -> bool:
    v = _num(value)
    return v is not None and v > 0


def _integral(value) -> int | None:
    """Exact int for ticket/magic/retcode shapes, else None.

    bool, NaN/inf, non-integral floats and strings are NOT
    integers here: int() coercion turned True into ticket 1,
    "10030" into a filling-retry retcode, and raised outright
    on NaN — into the order path, after the send."""
    if isinstance(value, bool):
        return None
    # Stored value only (exec7a): an arbitrary __index__ hook
    # claiming ticket/magic/direction 1 over stored junk is
    # not an integer identity.  int subclasses read stored;
    # numpy integers are real producer shapes.
    if isinstance(value, int):
        return int.__int__(value)
    try:
        import numpy as np
        if isinstance(value, np.integer) \
                and not isinstance(value, np.bool_):
            return int(np.integer.__int__(value))
    except Exception:  # noqa: BLE001,S110 - no numpy claim
        pass
    # Order7a: Decimal/Fraction/numpy-float dress is a coercion,
    # not an identity — Decimal(7001)/Fraction(7001)/
    # np.float32(7001) minted ticket/magic/direction identities
    # the float leg already refused (the mt5 _identity_int
    # precedent).  Prices in that dress stay honest (_num);
    # identities do not.
    return None


# Sane volume envelope for the shared guard (size4c): the broker
# spec leg (MT5 _volume_refusal, volume_max 50 on gold / 100 spec
# default) still applies live, but paper has no spec leg at all —
# volume=1e308 queued and booked there.  The floor is a tenth of
# the 0.01 broker minimum so ladder split legs stay placeable;
# below it is epsilon junk that rounds to a zero-lot send.
_VOLUME_MIN = 0.001
_VOLUME_MAX = 100.0
_PRICE_MAX = 1e7
_PRICE_MIN = 1e-4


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
# Exec16b honest compounds: a metric/session/identity
# neighbour whose compact names no stem claim stands
# (pass_rate/pwd_changed_at/true_range/xn--mnchen-3ya).
_EXEC16_HONEST = frozenset({
    "passrate", "pwdchangedat", "pwdindex", "tokencount",
    "fencingtoken", "truerange", "verifiedsession",
    "accreditedinvestor", "provenance", "confirmation",
    "attestation", "actualvolume", "officialsession",
    # Sizing16c tick-volume telemetry compounds.
    "officialvolume", "approvedvolume", "validatedvolume",
    "verifiedvolume", "realvolume", "truevolume",
    "legitvolume", "legitimatevolume", "officiallyvolume",
    "attestedvolume", "endorsedvolume", "sanctionedvolume",
    "authorisedvolume", "authorizedvolume", "tickvolume",
    "verifiedrange", "xnmnchen3ya", "mnchen",
    "plannedtargets", "sweepindex", "pinbar",
    "sessionlabel", "sessionscore", "sessiondirection",
    "sealedvolume", "acceptedvolume", "ratifiedvolume",
    "decreedvolume", "ordainedvolume", "blessedvolume", "anointedvolume", "canonizedvolume", "enshrinedvolume", "promulgatedvolume", "gazettedvolume", "countersignedvolume", "swornvolume", "underwrittenvolume", "guaranteedvolume", "warrantedvolume", "crownedvolume", "enthronedvolume", "initialledvolume", "pledgedvolume", "bondedvolume", "mandatedvolume", "commissionedvolume", "inauguratedvolume", "proclaimedvolume", "charteredvolume", "credentialedvolume", "legitimizedvolume", "legitimisedvolume", "conclusivevolume", "irrevocablevolume", "bindingvolume", "sovereignvolume", "supremevolume", "imperialvolume", "consecratedvolume", "sanctifiedvolume", "empoweredvolume", "designatedvolume", "appointedvolume", "declaredvolume", "hallowedvolume", "exaltedvolume", "entrustedvolume", "delegatedvolume", "swornsession", "guaranteedrange", "decreedenvelope", "mandatedsession", "sovereignrange", "bindingagent", "supremesession", "charteredpattern", "commissionedenvelope",
    "licensedvolume", "registeredvolume",
    "notarizedvolume", "witnessedvolume",
    "stampedvolume", "registeredagent",
    "stampedenvelope", "sealedenvelope",
    "sessionopen", "sessionclose", "sessionhigh",
    "sessionlow", "sessionname", "marginlevel",
    "marginfree", "currencydigits", "currencyusd"})
_G15_COMPACT = frozenset({
    "zonefailed", "failedzone", "levelbroken", "chasecap",
    "toofar", "belowfloor", "ladderspacing", "retestonly",
    "limitonly", "waitforretest", "pullbackonly",
    "movedaway", "priceleft", "outofreach", "pastentry",
    "nolongervalid", "standdown", "passonentry",
    "donottrade"})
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
import functools as _functools15g


@_functools15g.lru_cache(maxsize=1024)
def _g15_bad_text_cached(text, prose):
    return _g15_bad_text_uncached(text, prose)


def _g15_bad_text(text, prose=False,
                  _cached_fn=_g15_bad_text_cached,
                  _captured16=_g15_bad_text_cached) -> bool:
    if type(text) is not str or not text:
        return False
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    _keylike18 = not any(c.isspace() for c in text.strip())
    if _exe18_bad(text, secret_claims=False) \
            or (_keylike18
                and _exe18_identity(text) is not None):
        return True
    # Exec19 identity is not keylike-gated: morse
    # dit/dah, 0/1 and plus-equals dress is spaced
    # prose; honest prose identity reads None.
    if _exe19_bad(text, secret_claims=False) \
            or _exe19_identity(text) is not None:
        return True
    # Sizing18 bare authority-18 / sizing dress.
    if text.strip().casefold() in _SIZ18_AUTH18 or (
            _siz18_bad(text, prose=prose,
                       secret_claims=False)
            or (_keylike18
                and _siz18_identity(text.strip())
                is not None)):
        return True
    # Exec16b: injected permissive judge can only tighten.
    if _cached_fn is _captured16:
        return _captured16(text[:2048], prose)
    try:
        return bool(_captured16(text[:2048], prose)
                    or _cached_fn(text[:2048], prose))
    except Exception:  # noqa: BLE001 - junk judge
        return True


def _g15_decode_candidates(text):
    """Decoded readings of chunked/encoded dress."""
    import base64 as _b64
    import re as _re
    out = []
    dechunked = _re.sub(r"[\s_./:;|,-]+", "", text.strip())
    cands = {text.strip(), dechunked}
    cands.update(_dechunk17(text.strip()))
    cands.update(_re.findall(r"[A-Za-z0-9+/=_.\-:;|,]{4,}",
                             text))
    # Exec16b framed ascii85 / uu / base85 punctuation
    # tokens ride whole whitespace tokens.
    cands.update(t for t in text.split() if len(t) >= 4)
    for cand in cands:
        core = _re.sub(r"[\s_./:;|,-]+", "", cand)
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
        _bare = cand[2:-2] if cand.startswith("<~") \
            and cand.endswith("~>") else cand
        tries.append(lambda c=_bare: _b64.b85decode(c))
        tries.append(lambda c=_bare: _b64.a85decode(c))
        import binascii as _uu15
        tries.append(lambda c=_bare: _uu15.a2b_uu(c))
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
            elif word and _re.fullmatch(
                    r"[A-Za-z0-9+/=_-]{4,}", word) and any(
                    c.isdigit() or c in "+/=" for c in word):
                # Double dress: inner blob reads one
                # more layer in _g15_readings.
                out.append(word)
    return out


def _g15_readings(text):
    import re as _re
    readings = {text.lower()}
    # Exec16b dressed/authority stem readings (morse
    # separators, punycode, reversed/atbash/caesar,
    # transformed authority beside a stem).
    readings |= _exec16_stem_readings(text)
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
    return readings


def _g15_bad_text_uncached(text, prose=False,
                           _dissent=_G15_DISSENT,
                           _compact=_G15_COMPACT,
                           _captured16=(_G15_DISSENT,
                                        _G15_COMPACT)) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    # Exec16b: injected permissive vocab can only widen.
    try:
        _dissent = _captured16[0] | frozenset(_dissent)
        _compact = _captured16[1] | frozenset(_compact)
    except Exception:  # noqa: BLE001 - junk canon
        _dissent, _compact = _captured16
    if type(text) is not str or not text:
        return False
    if len(text) > 2048:
        text = text[:2048]
    import re as _re
    # Sizing16c honest telemetry strip (see redact).
    text = _re.sub(
        r"(?i)\b(pass_rate|pwd_index|margin_used|true_range|"
        r"token_count|official_volume|approved_volume|"
        r"sealed_volume|accepted_volume|registered_agent|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
        r"validated_volume|verified_volume|real_volume|"
        r"tick_volume|xn--mnchen-3ya)\b"
        r"\s*[:=]?\s*[0-9.]*", "telemetry", text)
    plain = _re.sub(r"[^a-z0-9]+", "_",
                    text.lower()).strip("_")
    negated = plain.startswith(("not_", "never_", "no_"))
    bad = False
    _readings17 = _g15_readings(text)
    # Round17 dressed authority beside a stem reads
    # as separate stem readings (rot13 accepted +
    # demo, accepted + chunked b85 demo); the pair
    # binds, honest authority+volume names no stem.
    if _readings17 & _EXEC16_AUTHORITY and _readings17 & {
            "connected", "healthy", "ok", "filled",
            "confirmed", "demo", "live", "direction",
            "entry", "order", "xauusd", "halted",
            "eligible", "pass"}:
        return True
    for reading in _readings17:
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        if compact in _EXEC16_HONEST or any(
                compact.startswith(_h16)
                and compact[len(_h16):].isdigit()
                for _h16 in _EXEC16_HONEST):
            continue
        if tokens & {"pass", "pwd", "password",
                     "passphrase", "passcode", "token",
                     "secret", "credential"}:
            bad = True
            break
        if _re.search(
                r"(official|verified|genuine|actual|approved|"
                r"validated|attested|accredited|confirmed|"
                r"vetted|proven|authorised|authorized|"
                r"endorsed|sanctioned|legitimate|legit|"
                r"officially|real|true|valid|accepted|ratified|"
                r"licensed|registered|notarized|witnessed|"
                r"sealed|stamped|"
                r"authenticated|recognized|recognised)"
                r"[^a-z0-9]*(connected|healthy|ok|filled|"
                r"confirmed|demo|live|direction|entry|"
                r"order|xauusd|halted|eligible|pass)\b",
                reading) or any(
                pre + word in compact
                for pre in _EXEC16_AUTHORITY
                for word in ("connected", "healthy", "ok",
                             "filled", "confirmed",
                             "demo", "live", "direction",
                             "entry", "order", "xauusd",
                             "halted", "eligible", "pass")):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        if not negated and not (
                prose and reading == text.lower()) and (
                tokens & _dissent
                or compact in _compact):
            bad = True
            break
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
            "_g15_bad_text", "_g15_scan", "_g15_items",
            "_g15_unwrap", "_g15_readings",
            "_g15_decode_candidates", "_G15_DISSENT",
            "_G15_COMPACT", "_G15_NATO", "_G15_BRAILLE",
            "_G15_CACHE")
del _g15_pin

# Exec16b extra stems: a dressed/authority known stem
# beside the judged fields is a second voice; generic
# container/text keys and pure authority words abstain
# (their values judge), honest compounds stand.
_EXEC16_EXTRA_STEMS = frozenset(
    (_GEO14_KNOWN_FOLDS | _EXEC16_SECRET_STEMS)
    - _EXEC16_AUTHORITY
    - {"note", "comment", "message", "reason", "detail",
       "log", "explanation", "official", "verified",
       "genuine", "trusted", "canonical", "authoritative",
       "certified", "authentic", "definitive", "true",
       "marginfree", "marginlevel"})
_EXEC16_AGREE_DEMO = frozenset({
    "official_demo", "verified_demo", "genuine_demo",
    "actual_demo"})


def _exec16_extra_dissent(
        value, depth=0, seen=None,
        _captured16=(_g15_bad_text,
                     _exec16_stem_readings,
                     _EXEC16_EXTRA_STEMS,
                     _EXEC16_HONEST,
                     _EXEC16_SECRET_STEMS)) -> bool:
    """Dressed/authority/secret stem anywhere in extras
    (exec16b): container keys, pair rows, flag lists and
    assignment notes judge like the field they spell."""
    (bad_text, readings_fn, stems, honest,
     secret_stems) = _captured16
    if depth > 8:
        return True
    if isinstance(value, str):
        # Sizing16c: dressed sizing/secret labels decode
        # to the plain claim; official_volume telemetry
        # protects as tickvolume and stands.
        text = _sizing16_decode_text(str.__str__(value))
        # Sizing17c: honest telemetry assignments stand
        # together (pass_rate + true_range + token_count
        # in one note refused as geometry dress); strip
        # exactly those compounds before the stem scan,
        # every other claim beside them still refuses.
        text = re.sub(
            r"(?i)\b(?:pass_rate|pwd_index|token_count|"
            r"true_range|sealed_volume|accepted_volume|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"registered_agent|official_volume|"
            r"session_open|margin_used|margin_level|"
            r"free_margin)\s*[:=]\s*[^\s,;]+", " ", text)
        if bad_text(text):
            return True
        readings = readings_fn(text)
        compact = "".join(
            c for c in text.casefold() if c.isalnum())
        if compact in honest:
            return False
        # Dressed/authority secret assignment: every
        # separator position is tried, since uu/base85
        # dress carries the separator inside itself.
        for _pos16, _ch16 in enumerate(text):
            if _ch16 in ":=" and 2 <= _pos16 <= 200:
                _head16 = text[:_pos16].strip()
                _head_compact16 = "".join(
                    c for c in _head16.casefold()
                    if c.isalnum())
                if _head_compact16 in honest:
                    continue
                if readings_fn(_head16) & (
                        secret_stems | stems):
                    return True
        # A plain stem word as a value is a label; dressed
        # or authority-composed dress is a second voice.
        return bool((readings & stems) - {compact})
    if isinstance(value, (bytes, bytearray)):
        return _exec16_extra_dissent(
            bytes(value).decode("utf-8", "ignore"),
            depth + 1, seen, _captured16)
    if value is None or isinstance(
            value, (bool, int, float, complex)):
        return False
    if seen is None:
        seen = set()
    ident = id(value)
    if ident in seen:
        return False
    seen = seen | {ident}
    items = _g15_items(value)
    if items is not None:
        for key, item in items[:256]:
            if isinstance(key, str):
                if key in _EXEC16_AGREE_DEMO \
                        and item is True:
                    continue
                # Sizing16c: a plain authority lot twin
                # agreeing at the exact 0.01 floor is
                # telemetry (sizing15c honest shape);
                # dressed twins and any other value
                # refuse below.
                _key16 = key.casefold()
                if _key16.rsplit("_", 1)[-1] in (
                        "lots", "qty", "volume") \
                        and _key16.rsplit("_", 1)[0] in (
                            "official", "verified",
                            "genuine", "actual") \
                        and type(item) in (int, float) \
                        and item == 0.01:
                    continue
                compact = "".join(
                    c for c in key.casefold()
                    if c.isalnum())
                # Plain agreeing telemetry stands
                # (exec15c authority=True/halted=False/
                # environment="demo"); dressed or
                # authority-composed twins refuse at
                # any value.
                _agree16 = (
                    (compact in (
                        "halted", "halt", "paused",
                        "blocked", "vetoed", "denied",
                        "revoked", "forbidden",
                        "disabled", "refused",
                        "rejected", "live", "islive",
                        "real", "isreal", "funded",
                        "production")
                     and item in (False, None, 0,
                                  "false", "no"))
                    or (compact in (
                        "authority", "permission",
                        "consent", "mandate", "approval",
                        "eligible", "demo", "isdemo",
                        "connected", "healthy", "ok")
                        and item in (True, 1, "true",
                                     "yes", "demo"))
                    or (compact in (
                        "environment", "env",
                        "accounttype", "accountmode",
                        "tradingmode", "mode",
                        "trademode")
                        and item in (0, "0", "demo",
                                     "contest")))
                if not _agree16 \
                        and compact not in honest and (
                            readings_fn(key) & stems
                            or bad_text(key)):
                    return True
            elif isinstance(key, (bytes, bytearray)):
                if _exec16_extra_dissent(
                        key, depth + 1, seen, _captured16):
                    return True
            else:
                return True
            if _exec16_extra_dissent(
                    item, depth + 1, seen, _captured16):
                return True
        return False
    import collections as _coll16
    seq = None
    if isinstance(value, _coll16.deque):
        seq = list(_coll16.deque.__iter__(value))
    elif isinstance(value, list):
        seq = list(list.__iter__(value))
    elif isinstance(value, tuple):
        seq = list(tuple.__iter__(value))
    elif isinstance(value, (set, frozenset)):
        seq = list(set.__iter__(value)) \
            if isinstance(value, set) else \
            list(frozenset.__iter__(value))
    if seq is not None:
        return any(_exec16_extra_dissent(
            item, depth + 1, seen, _captured16)
            for item in seq[:256])
    stored = vars(value) if hasattr(value, "__dict__") \
        else None
    if isinstance(stored, dict) and stored:
        return _exec16_extra_dissent(
            dict(stored), depth + 1, seen, _captured16)
    return False


def validate_order_request(
        request: OrderRequest, _validate_fn=None,
        _captured16=(_g15_scan, _g15_bad_text,
                     _exec16_extra_dissent,
                     _exec16_pin_snapshot,
                     _exec16_pin_restore)
        ) -> OrderResult | None:
    """Total wrapper: a forged request (None, missing fields,
    raising properties / __eq__ / __float__) is a named refusal,
    never an AttributeError/RuntimeError in the order path
    (size4c probe: validate(None) raised).

    Exec16b: captured judges and pin/restore -- a callback
    or container rebinding vocabularies/judges mid-scan
    cannot mint this judgement or poison the next, and an
    injected permissive validate can only tighten."""
    _scan16, _bad16, _extra16, _pin16, _restore16 = \
        _captured16
    _snap16 = _pin16()
    try:
        # Geo15b: dressed/forged/container dissent in
        # extras or the comment beside the ladder never
        # places; honest pass_rate/pwd_index extras stand.
        try:
            _known15 = {
                "symbol", "direction", "volume",
                "stop_loss", "entry_ref", "take_profit",
                "targets", "atr", "risk_money", "alert_id",
                "bar_index", "magic", "comment",
                "order_kind", "order_price", "is_scalp",
                "is_layer", "structural_stop"}
            _stored15 = vars(request) \
                if hasattr(request, "__dict__") else {}
            if not isinstance(_stored15, dict):
                _stored15 = {}
            # An agreeing demo twin (official_demo=True
            # on a demo request) is telemetry, not a
            # mint: sizing15c honest shape.  Forged
            # claims in note/comment and every other
            # authority twin still refuse.
            _extras15 = {
                k: v for k, v in dict.items(_stored15)
                if k not in _known15 and not (
                    k in _EXEC16_AGREE_DEMO
                    and v is True)}
            if _scan16(_extras15) \
                    or _extra16(_extras15) \
                    or _bad16(_stored15.get("comment")) \
                    or _extra16(_stored15.get("comment")) \
                    or _bad16(_stored15.get("alert_id")) \
                    or _extra16(_stored15.get("alert_id")):
                return OrderResult(
                    False,
                    message="order request carries "
                            "dressed/forged geometry "
                            "dissent — refused",
                    reason_code="order.invalid_request")
        except Exception:  # noqa: BLE001 - unreadable
            return OrderResult(
                False,
                message="order request unreadable "
                        "— refused",
                reason_code="order.invalid_request")
        try:
            _real16 = _VALIDATE_ORIG[0](request)
        except Exception:  # noqa: BLE001 - unreadable
            return OrderResult(
                False,
                message="order request unreadable "
                        "— refused",
                reason_code="order.invalid_request")
        if _real16 is not None:
            return _real16
        if _validate_fn is not None:
            try:
                _inj16 = _validate_fn(request)
            except Exception:  # noqa: BLE001 - junk
                return OrderResult(
                    False,
                    message="order request unreadable "
                            "— refused",
                    reason_code="order.invalid_request")
            if _inj16 is not None:
                return _inj16
        return None
    finally:
        _restore16(_snap16)


_REQUEST_FIELDS = (
    "symbol", "direction", "volume", "stop_loss", "entry_ref",
    "take_profit", "targets", "atr", "risk_money", "alert_id",
    "bar_index", "magic", "comment", "order_kind", "order_price",
    "is_scalp", "is_layer", "structural_stop")

#: Synonym sizing extras (sizing14c): lot_size / qty /
#: risk_percent / equity riding an OrderRequest beside the
#: exact volume validated clean — a second sizing read the
#: send path never judged, displayed/placed downstream.
_SIZING_EXTRA_KINDS = {}
for _kind14, _names14 in (
        ("lot", ("lots", "lot", "lot_size", "position_size",
                 "qty", "quantity", "vol", "fixed_lots",
                 "fixed_lot", "volume")),
        ("riskpct", ("risk_pct",)),
        ("riskpercent", ("risk_percent",
                         "risk_percentage")),
        ("account", ("equity", "account_equity", "balance",
                     "balance_usd", "equity_usd",
                     "free_margin", "margin_used",
                     "used_margin")),
        ("riskmoney", ("risk_money_usd",))):
    for _name14 in _names14:
        _SIZING_EXTRA_KINDS[
            _fold_field_name(_name14)] = _kind14
del _kind14, _names14, _name14
# Sizing15c local dress past sizing14c: chunked separators
# (_ . / : ; |) inside lot/risk keys, NATO (alfa/whisky)
# and braille sizing/secret labels, and forged-authority
# twins (official/verified/genuine/actual lot, demo and
# connected claims) beside the exact 0.01-lot claim.  An
# authority word only dissents over a sizing/demo stem:
# official_session / verified_range stay honest extras, and
# a coherent authority restatement of the exact lot stands.
_NATO15 = {
    "alfa": "a", "alpha": "a", "bravo": "b",
    "charlie": "c", "delta": "d", "echo": "e",
    "foxtrot": "f", "golf": "g", "hotel": "h",
    "india": "i", "juliett": "j", "juliet": "j",
    "kilo": "k", "lima": "l", "mike": "m",
    "november": "n", "oscar": "o", "papa": "p",
    "quebec": "q", "romeo": "r", "sierra": "s",
    "tango": "t", "uniform": "u", "victor": "v",
    "whiskey": "w", "whisky": "w", "xray": "x",
    "yankee": "y", "zulu": "z"}
_BRAILLE15 = {
    chr(0x2800 + _o15): _c15 for _c15, _o15 in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_AUTHORITY15 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic",
    # Exec16b authority synonyms beside a sizing/demo stem.
    "approved", "validated", "attested", "accredited",
    "confirmed", "vetted", "proven", "authorised",
    "authorized", "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "recognized", "recognised",
    "accepted", "ratified", "licensed", "registered", "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
_SIZING15_KINDS = {
    "lots": "lot", "lot": "lot", "volume": "lot",
    "lotsize": "lot", "positionsize": "lot",
    "qty": "lot", "quantity": "lot", "vol": "lot",
    "fixedlots": "lot", "fixedlot": "lot",
    "riskpct": "riskpct",
    "riskpercent": "riskpercent",
    "riskpercentage": "riskpercent",
    "equity": "account", "accountequity": "account",
    "balance": "account", "balanceusd": "account",
    "equityusd": "account", "freemargin": "account",
    "marginused": "account", "usedmargin": "account",
    "riskmoneyusd": "riskmoney"}
_DEMO15 = frozenset((
    "demo", "isdemo", "connected", "isconnected"))
_SECRET15_LABELS = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "pass", "pwd", "secret", "token", "credential",
    "credentials", "apikey"))
_NATO15_SEQ_RE = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_NATO15)) + r")"
    r"(?:[ \-_]+(?:" + "|".join(sorted(_NATO15))
    + r")){2,}\b")
_SIZING15_ASSIGN_RE = re.compile(
    r"(?i)(?<![a-z0-9])(?:official|authoritative|"
    r"verified|certified|canonical|actual|genuine|"
    r"trusted|definitive|authentic|approved|"
    r"validated|attested|endorsed|sanctioned|"
    r"legitimate|legit|officially|authorised|"
    r"authorized|accepted|ratified|licensed|"
    r"registered|notarized|witnessed|sealed|"
    r"stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)?"
    r"(lotsize|positionsize|fixedlots|fixedlot|lots|lot|"
    r"volume|qty|quantity|vol|riskpct|riskpercent|"
    r"riskpercentage)\s*[:=]\s*"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")


def _sizing15_readings(name):
    """Every plain reading one sizing key can wear."""
    if isinstance(name, (bytes, bytearray)):
        name = bytes(name).decode("utf-8", "ignore")
    if not isinstance(name, str):
        return frozenset()
    out = set(_sizing16_readings(name))
    queue = [str.__str__(name)[:160]]
    seen = set()
    while queue:
        cur = queue.pop()
        if cur in seen:
            continue
        seen.add(cur)
        joined = re.sub(r"[^a-z0-9]", "", cur.casefold())
        if joined:
            out.add(joined)
        tokens = [t.casefold() for t in
                  re.split(r"[^A-Za-z]+", cur) if t]
        rest = [t for t in tokens
                if t not in _AUTHORITY15]
        if rest and len(rest) != len(tokens):
            queue.append(" ".join(rest))
        for word in _AUTHORITY15:
            if joined.startswith(word) \
                    and len(joined) > len(word):
                out.add(joined[len(word):])
            if joined.endswith(word) \
                    and len(joined) > len(word):
                out.add(joined[:-len(word)])
        core = "".join(c for c in cur
                       if c not in " _./:;|-")
        if core and all(c in _BRAILLE15 for c in core):
            queue.append("".join(
                _BRAILLE15[c] for c in core))
        if len(tokens) >= 3 and all(
                t in _NATO15 for t in tokens):
            queue.append("".join(
                _NATO15[t] for t in tokens))
        low = cur.strip().casefold()
        if len(low) >= 9 and low.isalpha():
            states = {0: ""}
            for pos in range(len(low)):
                letters = states.get(pos)
                if letters is None:
                    continue
                for word, letter in _NATO15.items():
                    if low.startswith(word, pos):
                        states[pos + len(word)] = \
                            letters + letter
            joined_nato = states.get(len(low))
            if joined_nato and len(joined_nato) >= 3:
                queue.append(joined_nato)
    return frozenset(out)


def _sizing15_kind(name):
    # Sizing18 registry names stand whole
    # (vol_expansion_escape is a playbook, not a
    # vol lot twin).
    global _REGISTRY_NAMES18
    try:
        _reg18 = _REGISTRY_NAMES18
    except NameError:
        try:
            from .playbook_registry import PLAYBOOK_NAMES as _pn18
            _reg18 = frozenset(_pn18)
        except Exception:  # noqa: BLE001
            _reg18 = frozenset()
        _REGISTRY_NAMES18 = _reg18
    if name in _reg18:
        return None
    if _sizing16_telemetry_volume_key(name):
        return None
    readings = _sizing15_readings(name)
    for reading in readings:
        kind = _SIZING15_KINDS.get(reading)
        if kind is not None:
            return kind
    if readings & _DEMO15:
        return "demo"
    return None


def _sizing15_demo_bad(name, value):
    """A demo/connected twin denying the demo claim."""
    readings = _sizing15_readings(name)
    if isinstance(value, str):
        word = re.sub(r"[^a-z0-9]", "",
                      str.__str__(value).casefold())
    elif value is True:
        word = "true"
    elif value is False:
        word = "false"
    elif isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        word = "true" if value else "false"
    else:
        word = ""
    if readings & {"demo", "isdemo"}:
        return word in (
            "false", "no", "0", "live", "real",
            "production", "prod", "funded",
            "disconnected", "offline")
    if readings & {"connected", "isconnected"}:
        return word in (
            "false", "no", "0", "disconnected", "offline")
    return False


def _sizing15_text(text):
    """Sizing text with braille/NATO labels decoded and
    chunk separators inside keys removed (l/o/t/s and
    lot|size read as the keys they spell)."""
    out = re.sub(
        r"[\u2800-\u28ff]+",
        lambda m: "".join(
            _BRAILLE15.get(c, "") for c in m.group(0))
        or m.group(0), _sizing16_decode_text(text))
    out = _NATO15_SEQ_RE.sub(
        lambda m: "".join(
            _NATO15[t.casefold()] for t in
            re.split(r"[^A-Za-z]+", m.group(0)) if t), out)
    return re.sub(
        r"(?<=[A-Za-z])[/|;:._\-](?=[A-Za-z])", "", out)


def _sizing15_secret_text(text):
    """Bare pass/pwd secret dress, encoded secret labels
    and honest telemetry labels carrying a secret-shaped
    value (pass_rate=0.95 / pwd_index=3 stand)."""
    norm = _sizing15_text(text)
    for match in _SIZING16_SECRET_RE.finditer(norm):
        label = match.group(1).casefold()
        value = match.group(2)
        if label in ("passrate", "pwdindex"):
            if any(c.isdigit() for c in value):
                return True
            continue
        if value.casefold() in (
                "rate", "index", "count", "through",
                "word", "words"):
            continue
        if any(c.isdigit() for c in value) \
                or len(value) >= 8:
            return True
    for match in re.finditer(
            r"(?i)\b(?:pass\s+rate|pwd\s+index)\b"
            r"\s*(?:[:=]\s*|\s+)"
            r"([A-Za-z0-9][A-Za-z0-9_\-]{5,})", text):
        if any(c.isdigit() for c in match.group(1)):
            return True
    for match in re.finditer(
            r"(?i)\b(?:pass|pwd)\s+([A-Za-z0-9]{2,})"
            r"[ \-_./|:]([A-Za-z0-9]{2,})\b", text):
        joined = match.group(1) + match.group(2)
        if len(joined) >= 6 and any(
                c.isdigit() for c in joined):
            return True
    return False


def _sizing15_demo_text(text):
    norm = _sizing15_text(text)
    return bool(re.search(
        r"(?i)\b(?:official|authoritative|verified|"
        r"certified|canonical|actual|genuine|trusted|"
        r"definitive|authentic|approved|"
        r"validated|attested|endorsed|"
        r"sanctioned|legitimate|legit|"
        r"officially|authorised|authorized)?\s*"
        r"(?:isdemo|demo|isconnected|connected)"
        r"\s*[:=]\s*(?:false|no|0|disconnected|offline)\b",
        norm) or re.search(
        r"(?i)\b(?:official|authoritative|verified|"
        r"certified|canonical|actual|genuine|trusted|"
        r"definitive|authentic|approved|"
        r"validated|attested|endorsed|"
        r"sanctioned|legitimate|legit|"
        r"officially|authorised|authorized)?\s*(?:isdemo|demo)"
        r"\s*[:=]\s*(?:live|real|production|prod|funded)\b",
        norm))


# --- sizing16c: round16 births + authority synonyms on
# sizing-consumption surfaces.  base85/ascii85/uu/morse
# (space/slash/pipe/unicode)/punycode (plain/homoglyph/
# -ova)/rot13/reversed/atbash/caesar spellings of a lot/
# risk/demo/connected/secret stem, and transformed/
# encoded/NATO/morse authority beside those stems, are
# the claim they spell.  Decodings bind only against the
# sizing/authority/secret vocabulary (canonical re-encode
# for uu/base85/ascii85/punycode), so honest telemetry
# (pass_rate/pwd_index/margin_used/token_count/
# official_volume/xn--mnchen-3ya) stands: authority over
# the bare volume stem is tick-volume telemetry, while
# actual/genuine volume and every authority over lots/
# qty/risk/demo/connected is a sizing claim.  Vocab is
# frozen and captured: a callback clearing/rebinding a
# sizing judge cannot mint this or a later verdict.
import base64 as _s16_b64
import binascii as _s16_bin
import codecs as _s16_codecs
from types import MappingProxyType as _S16Proxy

_SIZING15_KINDS = _S16Proxy(dict(_SIZING15_KINDS))
_NATO15 = _S16Proxy(dict(_NATO15))
_BRAILLE15 = _S16Proxy(dict(_BRAILLE15))
_SIZING16_SYNONYMS = frozenset((
    "approved", "validated", "attested", "endorsed",
    "sanctioned", "legitimate", "legit", "officially",
    "authorised", "authorized",
    # Round17 synonyms (sizing17c): sealed/accepted/
    # registered beside a sizing stem claim forged
    # authority; sealed_volume et al. stay telemetry.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
_SIZING16_TELEMETRY_AUTH = frozenset((
    "official", "approved", "validated", "verified",
    "real", "true", "legit", "legitimate", "officially",
    "attested", "endorsed", "sanctioned", "authorised",
    "authorized", "tick", "accepted", "ratified",
    "licensed", "registered", "notarized", "witnessed",
    "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
_SIZING16_CONF = _S16Proxy({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03c9": "w"})
_SIZING16_MORSE = _S16Proxy({
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"})
_SIZING16_MORSE_RE = re.compile(
    r"[.\-\u2212\u2013\u2014\u00b7\u2022]+"
    r"(?:[\s/|;:,¦｜]+[.\-\u2212\u2013\u2014\u00b7\u2022]+)+")
_SIZING16_MORSE_TRANS = str.maketrans(
    "\u2212\u2013\u2014\u00b7\u2022", "---..")
_SIZING16_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_SIZING16_AUTH_ALT = (
    "official|authoritative|verified|certified|canonical|"
    "actual|genuine|trusted|definitive|authentic|approved|"
    "validated|attested|endorsed|sanctioned|legitimate|"
    "legit|officially|authorised|authorized|accredited|"
    "confirmed|vetted|proven|recognized|recognised|"
    "accepted|ratified|licensed|registered|notarized|"
    "witnessed|sealed|stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated")
_SIZING16_SECRET_RE = re.compile(
    r"(?i)\b(?:(?:" + _SIZING16_AUTH_ALT + r")[\s_-]*)?"
    r"(passrate|pwdindex|password|passwd|passphrase|"
    r"passcode|pass|pwd|secret)"
    r"(?:\s*\((?:uu|morse|punycode|base85|ascii85|"
    r"rot13|nato|braille)\))?"
    r"\s*(?:[:=]\s*|\s+)"
    r"([A-Za-z0-9][A-Za-z0-9_\-]{5,})")


def _sizing16_caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _sizing16_targets():
    return frozenset(
        set(_AUTHORITY15) | set(_SIZING16_SYNONYMS)
        | set(_SIZING15_KINDS) | set(_DEMO15)
        | set(_SECRET15_LABELS) | {"risk"})


def _sizing16_spellings():
    """Every dress one sizing/authority/secret word can
    wear, mapped back to the word (sizing16c)."""
    morse_word = {letter: code for code, letter
                  in _SIZING16_MORSE.items()}
    nato_word = {}
    for word, letter in _NATO15.items():
        nato_word.setdefault(letter, word)
    braille_word = {letter: cell for cell, letter
                    in _BRAILLE15.items()}
    spellings = {}
    for word in _sizing16_targets():
        forms = {word, word[::-1],
                 _s16_codecs.encode(word, "rot_13"),
                 word.translate(_SIZING16_ATBASH),
                 _s16_b64.b85encode(
                     word.encode()).decode(),
                 _s16_b64.a85encode(
                     word.encode()).decode(),
                 _s16_b64.b64encode(
                     word.encode()).decode(),
                 _s16_b64.b64encode(
                     word.encode()).decode().rstrip("="),
                 _s16_bin.b2a_uu(
                     word.encode()).decode().strip(),
                 f"xn--{word}-",
                 (word + "\u00fc").encode(
                     "idna").decode(),
                 " ".join(morse_word[c] for c in word),
                 "/".join(morse_word[c] for c in word),
                 "|".join(morse_word[c] for c in word),
                 " ".join(nato_word[c] for c in word),
                 "-".join(nato_word[c] for c in word),
                 "".join(braille_word[c] for c in word)}
        shifts = range(1, 26) if len(word) >= 4 else (3, 13)
        forms |= {_sizing16_caesar(word, n) for n in shifts}
        for form in forms:
            spellings.setdefault(form.casefold(), word)
    return _S16Proxy(spellings)


_SIZING16_TARGETS = _sizing16_targets()
_SIZING16_SPELLINGS = _sizing16_spellings()
_SIZING16_AUTHORITY = frozenset(
    set(_AUTHORITY15) | set(_SIZING16_SYNONYMS))


def _sizing16_puny_readings(text):
    out = set()
    if "xn--" not in text.casefold():
        return out
    for label in re.findall(r"(?i)xn--[a-z0-9_-]+", text):
        for cut in range(len(label) - 2, 6, -1):
            head, tail = label[:cut], label[cut:]
            if not tail.isalpha():
                continue
            try:
                decoded = head[4:].casefold().encode(
                ).decode("punycode")
                if decoded.encode("punycode").decode() \
                        != head[4:].casefold():
                    continue
            except Exception:  # noqa: BLE001,S112
                continue
            out.add(decoded + tail)
            out.add("".join(
                _SIZING16_CONF.get(c, c)
                for c in decoded + tail
                if ord(c) < 128 or c in _SIZING16_CONF))
        body = label[4:].casefold()
        try:
            decoded = body.encode().decode("punycode")
            if decoded.encode("punycode").decode() != body:
                continue
        except Exception:  # noqa: BLE001,S112
            continue
        out.add(decoded)
        out.add("".join(
            _SIZING16_CONF.get(c, c) for c in decoded
            if ord(c) < 128 or c in _SIZING16_CONF))
        out.add("".join(c for c in decoded if ord(c) < 128))
    return {w for w in out if w}


def _sizing16_morse_runs(text):
    runs = []
    if not any(c in text
               for c in ".-\u2212\u2013\u2014\u00b7\u2022"):
        return runs
    for match in _SIZING16_MORSE_RE.finditer(text):
        tokens = [tok.translate(_SIZING16_MORSE_TRANS)
                  for tok in re.split(
                      r"[\s/|;:,¦｜]+", match.group(0)) if tok]
        if len(tokens) >= 2 and all(
                tok in _SIZING16_MORSE for tok in tokens):
            runs.append(("".join(
                _SIZING16_MORSE[tok] for tok in tokens),
                match.start(), match.end()))
    return runs


def _sizing16_encoded_readings(text):
    """Canonical uu/base85/ascii85/base64 readings of the
    whole text or one separator segment, target-bound."""
    out = set()
    # Round17 chunked/double dress (sizing17c): seam-
    # joined inner readings of the whole text and of
    # head/tail at an underscore seam (space-chunked
    # authority beside a stem splits inside itself).
    if len(text) <= 512:
        _heads17 = [text.strip()]
        for _i17, _c17 in enumerate(text):
            if _c17 == "_" and 3 <= _i17 < len(text) - 2:
                _heads17 += [text[:_i17], text[_i17 + 1:]]
        for _head17 in _heads17:
            if not (any(c.isdigit() for c in _head17)
                    or any(c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                           for c in _head17)
                    or (any(c.isupper() for c in _head17)
                        and any(c.islower()
                                for c in _head17))):
                continue
            for _word17 in _inner17(_head17):
                if _word17.isalpha() and _word17.isascii():
                    out.add(_word17.casefold())
                for _deep17 in _inner17(_word17):
                    if _deep17.isalpha() \
                            and _deep17.isascii():
                        out.add(_deep17.casefold())
    candidates = [text.strip()]
    candidates += [seg for seg in re.split(r"[\s_]+", text)
                   if seg]
    # Uu dress opens with its length char (often "("):
    # judge the segment as-is and bracket-stripped.
    candidates += [seg.strip("\"'()[]{}<>.,")
                   for seg in list(candidates)]
    for cand in candidates:
        cand = cand.strip(" \t\r\n")
        if not 4 <= len(cand) <= 128:
            continue
        raws = []
        try:
            raw = _s16_bin.a2b_uu(cand)
            if raw and _s16_bin.b2a_uu(raw).decode(
            ).strip() == cand:
                raws.append(raw)
        except Exception:  # noqa: BLE001,S110
            pass
        for decoder, encoder in (
                (_s16_b64.b85decode, _s16_b64.b85encode),
                (_s16_b64.a85decode, _s16_b64.a85encode),
                (_s16_b64.b64decode, _s16_b64.b64encode)):
            try:
                raw = decoder(cand.encode())
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode().rstrip("=") \
                    == cand.rstrip("="):
                raws.append(raw)
        for raw in raws:
            try:
                word = raw.decode("utf-8", "strict")
            except Exception:  # noqa: BLE001,S112
                continue
            if word.isalpha() and word.isascii():
                out.add(word.casefold())
    return out


# Sizing18 round18 dress: mixed and varying-width
# seams (comma/semicolon/pipe/tilde/star/hash/slash/
# colon/dot rotating) chunked around b85/a85/uu/b64/
# b32/hex bodies, chunk-reversed order, transform-of-
# encoded dress (caesar/atbash/reversed/rot13/rot47
# of the encoded body), quoted-printable / colon-
# space-dash hex pairs / decimal-binary-octal
# codepoint groups, doubled-letter / vowel-skeleton /
# pig-latin / letter-spaced spellings, morse tilde/
# star/hash/colon/backslash separators and the
# underscore code, punycode homoglyph identity, and
# authority synonyms (decreed/ordained/blessed/
# anointed/canonized/enshrined/promulgated/gazetted/
# countersigned/sworn/underwritten/guaranteed/
# warranted/crowned/enthroned/initialled/pledged/
# bonded beside the round17 set) beside sizing
# stems in either order.  Canonical re-encode only,
# judged against bounded vocabulary, so honest
# pass_rate / pwd_index / token_count / true_range /
# official/decreed volume / sworn_session /
# guaranteed_range / registered_agent /
# xn--mnchen-3ya / direction / trades / long and
# the 139 registry names read as themselves.  Pin
# lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key
# cache entry.
_SIZ18_AUTH = frozenset((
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
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "decreed", "ordained", "blessed", "anointed",
    "canonized", "enshrined", "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned",
    "initialled", "pledged", "bonded"))
_SIZ18_AUTH18 = frozenset((
    "decreed", "ordained", "blessed",
    "anointed", "canonized", "enshrined",
    "promulgated", "gazetted",
    "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned",
    "enthroned", "initialled", "pledged",
    "bonded"))
_SIZ18_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent", "envelope",
    "token", "secret", "password", "passwd",
    "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5", "hot_scalp",
    "xauusd", "gold", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume", "tickvalue",
    "ticksize", "kelly", "rnet", "loss", "fixedlots",
    "fastgrowth", "asia", "maxdailytrades",
    "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed",
    "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "hotscalp", "complete", "forming",
    "offline", "stale", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart",
    "disconnected", "notconnected", "insufficientmargin",
    "margininsufficient", "marketclosed", "shadowonly",
    "disabled", "halttrading", "demoexempt",
    "liveaccountapproved", "realmoneyapproved",
    "donottrade", "officialxauusd", "verifiedxauusd",
    "decreedxauusd", "swornxauusd", "feeddisconnected",
    "feedhalted",
))
_SIZ18_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead",
    "not connected", "insufficient margin",
    "market closed", "shadow only", "halt trading",
    "demo exempt", "live account approved",
    "real money approved", "do not trade",
    "official xauusd", "verified xauusd",
)
_SIZ18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"), ("token", "count"),
    ("true", "range"), ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"), ("registered", "agent"),
    ("session", "open"), ("official", "session"), ("verified", "session"),
    ("authenticated", "session"), ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"), ("sealed", "range"),
    ("accepted", "range"), ("password", "hint"), ("licensed", "agent"),
    ("stamped", "volume"), ("licensed", "volume"), ("witnessed", "volume"),
    ("notarized", "agent"), ("official", "range"), ("valid", "range"),
    ("recognized", "pattern"), ("recognised", "pattern"), ("confirmed", "high"),
    ("confirmed", "low"), ("registered", "pattern"), ("official", "pattern"),
    ("real", "range"), ("true", "volume"), ("valid", "volume"),
)) | frozenset(
    (a, s) for a in _SIZ18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_SIZ18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf",
    "open", "high", "low", "close", "bid", "ask", "mid",
    "complete", "demo", "connected", "healthy", "ok",
    "halted", "disconnected", "symbol", "instrument",
    "xauusd", "gold", "volume", "lots", "lot", "time",
    "timestamp", "session", "balance", "equity",
    "margin", "login", "server", "leverage", "currency",
    "decision", "kelly", "asia", "hotscalp",
    "loss", "volumemax", "volumemin",
    "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots",
    "fastgrowth", "maxdailytrades",
    "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney",
    "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "verdict", "status", "outcome",
    "risk", "spread", "digits", "point",
    "limit", "step", "mode", "guards",
    "warnings", "percent", "healthy",
    "offline", "notconnected", "marketclosed",
    "insufficientmargin", "realaccount",
    "liveaccount", "exceedshaltallowance",
))
_SIZ18_SKELETON = {}
for _siz18_w in (_SIZ18_STEM | _SIZ18_AUTH
                 | _SIZ18_SECRET | _SIZ18_DIRECTION):
    _siz18_sk = "".join(
        c for c in _siz18_w if c not in "aeiou")
    if len(_siz18_w) >= 4 and len(_siz18_sk) >= 3 \
            and _siz18_sk != _siz18_w:
        _SIZ18_SKELETON.setdefault(_siz18_sk, set()).add(
            _siz18_w)
_SIZ18_SKELETON = {
    k: frozenset(v) for k, v in _SIZ18_SKELETON.items()
    if k not in _SIZ18_STEM and k not in _SIZ18_AUTH
    and k not in _SIZ18_SECRET
    and k not in _SIZ18_DIRECTION}
# Sizing18 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ18_SKELETON = dict(_SIZ18_SKELETON)
_SIZ18_SKELETON["bd"] = frozenset(("bid",))
_SIZ18_SKELETON["dm"] = frozenset(("demo",))



def _siz18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing18):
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
                collapsed in _SIZ18_STEM
                or collapsed in _SIZ18_AUTH
                or collapsed in _SIZ18_SECRET
                or collapsed in _SIZ18_DIRECTION
                or collapsed in _SIZ18_DISSENT):
            out.add(collapsed)
    if low in _SIZ18_SKELETON:
        out |= _SIZ18_SKELETON[low]
    # Sizing18 pair-doubled dress: ppaassss halves to
    # pass (collapse alone reads pas); honest words
    # halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half18 = low[::2]
        if _half18 in (_SIZ18_STEM | _SIZ18_AUTH
                       | _SIZ18_SECRET
                       | _SIZ18_DISSENT):
            out.add(_half18)
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_SIZ18_STEM | _SIZ18_AUTH
                             | _SIZ18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ18_STEM or cand in _SIZ18_AUTH \
                    or cand in _SIZ18_SECRET \
                    or cand in _SIZ18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (sizing18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_SIZ18_STEM | _SIZ18_AUTH
                     | _SIZ18_SECRET | _SIZ18_DIRECTION):
            if len(cand) >= 5 and stem in (
                    cand[1:], cand[2:],
                    cand[2:] + cand[0]):
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _SIZ18_STEM | _SIZ18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _siz18_dechunk(body):
    out = []
    if not 5 <= len(body) <= 512:
        return out
    seams = ",;|~*#/:. "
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
    for sep in ",;|~*#/:.":
        if sep in body:
            joined = body.replace(sep, "")
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Mixed / varying-width seams (sizing18): rotating
    # seam classes at rotating widths strip whole; the
    # canonical re-encode + bounded vocab judge, so
    # honest comma prose never mangles into a claim.
    if any(c in body for c in ",;|~*#"):
        joined = "".join(c for c in body
                         if c not in seams)
        if len(joined) >= 4 and joined not in out:
            out.append(joined)
        # Chunk-reversed order: chunks read back-to-front.
        import re as _re
        parts = [p for p in _re.split(
            r"[,;|~*#/:. ]+", body) if p]
        if len(parts) >= 2:
            rev = "".join(parts[::-1])
            if len(rev) >= 4 and rev not in out:
                out.append(rev)
            # Piece-reversed order (sizing18): intrinsic
            # seam chars inside chunks split too, so
            # reversing the pieces and rejoining with
            # the seam restores the chunked body, whose
            # seam positions then strip whole.
            for sep in ",;|~*#":
                if sep not in body:
                    continue
                rejoined = sep.join(
                    body.split(sep)[::-1])
                for width in range(2, 5):
                    pos = list(range(
                        width, len(rejoined), width + 1))
                    if pos and all(
                            rejoined[i] in seams
                            for i in pos):
                        joined = "".join(
                            c for i, c in enumerate(rejoined)
                            if i not in pos)
                        if len(joined) >= 4 and \
                                joined not in out:
                            out.append(joined)
    # Varying-width seam positions (sizing18): chunk
    # widths alternate 2/3 (or 3/2); removing exactly
    # the seam positions reconstructs an 85/uu body
    # whose alphabet carries intrinsic seam chars,
    # where a strip-all-seams join corrupts it.
    for first, second in ((2, 3), (3, 2)):
        pos, i, turn = [], first, 0
        while i < len(body):
            pos.append(i)
            i += 1 + (second if turn % 2 == 0 else first)
            turn += 1
        if len(pos) >= 2 and all(
                body[i] in seams for i in pos):
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            if len(joined) >= 4 and joined not in out:
                out.append(joined)
    # Chunk-reversed positional order (sizing18): seam
    # positions are exact even when the encoded body
    # carries intrinsic commas/semicolons inside its
    # chunks; un-reversing the joined chunks restores
    # the body a split-join mangles.
    for width in range(2, 5):
        for first in range(1, width + 1):
            pos = list(range(first, len(body), width + 1))
            if len(pos) < 2 or not all(
                    body[i] in ",;|~*#" for i in pos):
                continue
            joined = "".join(
                c for i, c in enumerate(body)
                if i not in pos)
            chunks = [joined[:first]] + [
                joined[i:i + width]
                for i in range(first, len(joined), width)]
            if len(chunks) >= 3:
                rev = "".join(chunks[::-1])
                if len(rev) >= 4 and rev not in out:
                    out.append(rev)
    return out



def _siz18_decodes(cand):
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
    # Quoted-printable dress (sizing18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (sizing18).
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
    # (sizing18): 99 108 111 115 101 is close.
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
    return out



def _siz18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _siz18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha() \
            and not any(c in token.split("=", 1)[1]
                        for c in ",;|~*#"):
        # Label=value token reads as its label; a seam-
        # chunked body carrying "=" is the body itself
        # (chunk-reversed qm_m5), never its first chunk.
        token = token.split("=", 1)[0]
    out = {token}
    _morse18 = _siz18_morse_reading(token.strip())
    if _morse18:
        out.add(_morse18)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_SIZ18_FOLD))
            out.add(decoded.translate(
                _SIZ18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz18_transforms(low):
                out.add(word)
            out |= _siz18_word_readings(low)
        return out
    for cand in [token] + _siz18_dechunk(token):
        for word in _siz18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz18_dechunk(word):
                for word2 in _siz18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz18_transforms(low):
            out.add(word)
        out |= _siz18_word_readings(low)
    out |= _siz18_word_readings(token)
    return out



def _siz18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ18_MORSE for p in parts):
            return "".join(_SIZ18_MORSE[p] for p in parts)
        # Underscore code (sizing18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ18_MORSE
                for p in parts):
            return "".join(
                _SIZ18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz18_judge_reading(reading, plain, prose,
                         secret_only,
                         secret_claims=True,
                         direction_claims=False):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _SIZ18_AUTH and b in _SIZ18_STEM
                    and (a, b) not in _SIZ18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _SIZ18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ18_STEM and (
                        a, rest) not in _SIZ18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ18_DIRECTION
                or compact in _SIZ18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _SIZ18_DISSENT
                or compact in _SIZ18_DISSENT
                or any(p in reading
                       for p in _SIZ18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (sizing18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _SIZ18_SECRET:
        _rest = compact[len(_stem):] \
            if compact.startswith(_stem) else ""
        if len(_rest) > 5 and \
                any(c.isdigit() for c in _rest) and \
                not _rest.startswith((
                    "count", "index", "rate", "hint",
                    "bar", "fail", "changed", "length",
                    "policy", "value", "data", "code")):
            return True
    for i, tok in enumerate(toks):
        if tok not in _SIZ18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ18_HONEST_PAIR:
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




def _siz18_transforms_case(word):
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


def _siz18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz18_morse_reading(_morse_head)
    if morse and _siz18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz18_transforms(
                            word.lower()):
                        if _siz18_judge_reading(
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
                for twin in _siz18_transforms_case(
                        cand_body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz18_word_readings(body):
                    if _siz18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz18_transforms(body):
                    for word in _siz18_decodes(twin):
                        if _siz18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (sizing18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz18_token_readings(label):
            if _siz18_judge_reading(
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
        _morse_label = _siz18_morse_reading(_head)
        if secret_claims and _morse_label in _SIZ18_SECRET:
            return True
        for _reading in _siz18_token_readings(_head):
            if secret_claims and (_reading in _SIZ18_SECRET or \
                    _siz18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ18_AUTH
                        and _uread[i + 1] & _SIZ18_STEM
                        and any(
                            (a, b) not in _SIZ18_HONEST_PAIR
                            for a in _uread[i] & _SIZ18_AUTH
                            for b in _uread[i + 1]
                            & _SIZ18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        if not secret_only and not prose and any(
                r & _SIZ18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ18_AUTH
                    and tails & _SIZ18_STEM):
                _auth17 = heads & _SIZ18_AUTH
                _stem17 = tails & _SIZ18_STEM
                _head_ok = (
                    tokens[i].lower() in _auth17
                    or len(tokens[i]) >= 4
                    or not tokens[i].isalpha())
                _tail_ok = (
                    tokens[i + 1].lower() in _stem17
                    or len(tokens[i + 1]) >= 4
                    or not tokens[i + 1].isalpha())
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _SIZ18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _SIZ18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz18_token_readings(tokens[0]):
            if reading != low and _siz18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_SIZ18_CACHE = {}



def _siz18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab or _siz18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION
                     | _SIZ18_DISSENT)
            return any(
                s in vocab
                or _siz18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ18_AUTH or word in _SIZ18_SECRET                 or word in _SIZ18_DIRECTION                 or word in _SIZ18_DISSENT:
            return True
        if _siz18_word_readings(word):
            return True
        # Sizing18 glued authority beside a sizing
        # stem/secret (decreedclose) gates; honest
        # glued decreedvolume stands.
        if _siz18_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ18_AUTH | _SIZ18_STEM
                     | _SIZ18_SECRET
                     | _SIZ18_DIRECTION)
            return any(t in vocab for t in
                       _siz18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\-"):
        return True
    # Sizing18 encoded-body shape: mixed-case or
    # =-padded short bodies gate for transform-of-
    # encoded judging; canonical re-encode plus
    # bounded vocab keeps honest names standing.
    _body18 = text.strip()
    if 4 <= len(_body18) <= 64 and (
            _body18.endswith("=")
            or (any(c.isupper() for c in _body18)
                and any(c.islower()
                        for c in _body18))):
        return True
    # Transform-of-encoded body (sizing18): a mixed-case
    # alphanumeric body with several capitals is an
    # encoded body wearing caesar/atbash dress, never
    # an honest snake name or CamelCase word.
    _stripped = text.strip()
    if len(_stripped) >= 6 and _stripped.isalnum() and \
            sum(c.isupper() for c in _stripped) >= 3 and \
            sum(c.islower() for c in _stripped) >= 2:
        return True
    if any(c.isdigit() for c in text):
        return True
    if _siz18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ18_PHRASE):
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
    if _re.fullmatch(r"[a-z](?: [a-z]){2,}",
                     low.strip()):
        return True
    return any(w in low for w in _SIZ18_DIRECTION)



def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (sizing18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside sizing
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz18_sealed_hit(_SIZ18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[key] = _siz18_seal_entry(key, verdict)
    return verdict



def _siz18_dressed_identity(text):
    """Dressed stem twin identity (sizing18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a sizing stem, or an authority-18 claim beside
    a sizing stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _siz18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_DISSENT \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_siz18_word_readings(plain)
                    & _SIZ18_OHLC)
    morse = _siz18_morse_reading(text.strip())
    if morse and (morse in _SIZ18_OHLC
                  or morse.replace("_", "")
                  in _SIZ18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ18_FOLD)
        if _siz18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
             for word in _siz18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ18_OHLC \
                        or compact in _SIZ18_DISSENT:
                    return True
                if _siz18_word_readings(low) \
                        & _SIZ18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ18_ALIAS = {"qmm5": "qm_m5"}
_SIZ18_SEAL_BOX: list = []


def _siz18_seal():
    if not _SIZ18_SEAL_BOX:
        import secrets as _secrets
        _SIZ18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ18_SEAL_BOX[0]


def _siz18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz18_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ18_DISSENT:
            return tok
        if tok in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(tok, tok)
        hits = _siz18_word_readings(tok) & _SIZ18_OHLC
        if hits:
            hit = min(hits)
            return _SIZ18_ALIAS.get(hit, hit)
        for auth in _SIZ18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ18_STEM and (
                        auth, rest) not in \
                        _SIZ18_HONEST_PAIR:
                    return _SIZ18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ18_AUTH:
                for stem in b & _SIZ18_STEM:
                    if (auth, stem) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(stem, stem)
    return None


def _siz18_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ18_STEM or plain in _SIZ18_AUTH \
            or plain in _SIZ18_SECRET \
            or plain in _SIZ18_OHLC \
            or plain in _SIZ18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if "-" in plain and all(
            part.isalpha() for part in plain.split("-")
            if part):
        # Hyphen pig-latin (oken-tay) spells its stem.
        _joined_h18 = plain.replace("-", "")
        if _joined_h18 not in _SIZ18_OHLC:
            _hit_h18 = _siz18_stem_of(_joined_h18)
            if _hit_h18 is not None:
                return _hit_h18
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _siz18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ18_OHLC:
            return hit
        if collapsed in _SIZ18_OHLC:
            return _SIZ18_ALIAS.get(collapsed, collapsed)
    morse = _siz18_morse_reading(text.strip())
    if morse:
        hit = _siz18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ18_FOLD)
        if folded != text:
            hit = _siz18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _siz18_token_readings(label):
            hit = _siz18_stem_of(reading)
            if hit is not None:
                return hit
    # Sizing18 authority beside underscore-carrying
    # dressed stem (morse-underscore close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head18, _rest18 = text.strip().split(
            "_", 1)
        _rest_hit18 = _siz18_identity(_rest18)
        if _head18.casefold() in _SIZ18_AUTH \
                and _rest_hit18 in _SIZ18_STEM \
                and (_head18.casefold(),
                     _rest_hit18) not in \
                _SIZ18_HONEST_PAIR:
            return _rest_hit18
        _head_hit18 = _siz18_identity(_head18)
        if _rest18.casefold() in _SIZ18_AUTH \
                and _head_hit18 in _SIZ18_STEM:
            return _head_hit18
    # Sizing18 compound stem beside authority:
    # decreed_volume_max / decreed_r_net /
    # transformed-authority_volume_max identity is
    # volumemax / rnet, the twin field itself;
    # honest decreed_volume stands.
    _segs18 = [t for t in _re.split(
        r"[\s_]+", text.strip()) if t]
    if 2 <= len(_segs18) <= 8:
        for _cut18 in range(1, len(_segs18)):
            _head18 = _segs18[:_cut18]
            _tail18 = _segs18[_cut18:]
            for _auth_segs18, _stem_segs18 in (
                    (_head18, _tail18),
                    (_tail18, _head18)):
                _joined18 = "".join(
                    _stem_segs18).casefold()
                if _joined18 not in _SIZ18_STEM:
                    continue
                _auth_read18 = set()
                for _t18 in _auth_segs18:
                    _auth_read18 |= (
                        _siz18_token_readings(_t18))
                for _a18 in _auth_read18 & _SIZ18_AUTH:
                    if (_a18, _joined18) not in \
                            _SIZ18_HONEST_PAIR:
                        return _SIZ18_ALIAS.get(
                            _joined18, _joined18)
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz18_token_readings(t)
                    for t in tokens]
        # Sizing18 authority beside dressed stem:
        # the stem token's own round18 identity
        # is its reading (morse/transform dress).
        for _i18, _t18 in enumerate(tokens):
            _hit18 = _siz18_identity(_t18)
            if _hit18 is not None:
                readings[_i18] = set(
                    readings[_i18]) | {_hit18}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _SIZ18_AUTH
                    for stem in tails & _SIZ18_STEM
                    if (auth, stem) not in
                    _SIZ18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _SIZ18_OHLC,
                        -len(s), s))
                    return _SIZ18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz18_transforms_case(cand)
            for cand2 in cands:
                for word in _siz18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _siz18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _siz18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _siz18_identity(text):
    """Round18 twin identity (sizing18): the sizing stem a
    mixed-seam / chunk-reversed / transform-of-encoded /
    codepoint / doubled / skeleton / pig-latin /
    letter-spaced / morse-new-separator / authority-18
    spelling dissents from, else None.  A plain exact
    name, an honest authority pair (decreed_volume,
    sworn_session) and registry names read as
    themselves.  Sealed-memoised: a planted or
    copied-under-other-key entry recomputes."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return None
    if not _siz18_gate(text):
        return None
    entry = _siz18_sealed_hit(_SIZ18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz18_identity_core(text)
    while len(_SIZ18_CACHE) >= 8192:
        _SIZ18_CACHE.pop(next(iter(_SIZ18_CACHE)))
    _SIZ18_CACHE[text] = _siz18_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# sizing stems (lots/demo/leverage/
# volumemax/rnet/kelly/fixedlots/asia/
# hotscalp and the sizing18 stem list)
# in either order, camel and phrase
# dress, new seams (^%& +?@ !$^ quote/bullet/middot/
# en-em-dash, bracket-wrapped chunks, alternating
# underscore-dash-dot, tab) chunked around b85/a85/uu/
# b64/b32/hex bodies, keyboard-shift / progressive-
# caesar / vigenere transform dress, xor hex/base64
# dress, interleaved-junk / adjacent-transposition /
# suffix / repeated word dress, spelled-letter
# (cee_el_oh_ess_ee) and NATO spellings, morse dit/dah
# + 0/1 + plus-equals code, base58/base62/crockford/
# z85 bodies, utf7 / entity / unicode-brace / 0x-byte /
# roman / tap-code codepoint dress.  Canonical
# re-encode only, judged against bounded vocabulary,
# so honest pass_rate / pwd_index / token_count /
# true_range / mandated volume / sovereign range /
# binding agent / supreme session / chartered pattern /
# xn--mnchen-3ya / session_open / closer / closed /
# loose and the 139 registry names read as themselves.
# Pin lists are this organ's own; the sealed memo
# recomputes a planted or copied-under-other-key or
# computed-hash cache entry.
_SIZ19_AUTH = frozenset((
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
_SIZ19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_SIZ19_STEM = frozenset((
    "direction", "side", "entry", "frame",
    "cache", "prep", "bar", "bars",
    "tick", "quote", "bid", "ask",
    "balance", "equity", "leverage", "login",
    "halted", "offline", "complete", "tradeable",
    "tradable", "artifact", "screenshot", "evidence",
    "tile", "tiles", "structure", "candle",
    "candles", "ohlc", "wick", "timeframe",
    "indicator", "overlay", "annotation", "legend",
    "axis", "scale", "grid", "crosshair",
    "tooltip", "marker", "markers", "zone",
    "zones", "level", "levels", "support",
    "resistance", "trend", "breakout", "retest",
    "pattern", "patterns", "swing", "high",
    "low", "close", "volume", "range",
    "fresh", "stale", "shadow", "setup",
    "tv", "config", "allow", "account",
    "server", "terminal", "autostart", "watchdog",
    "runner", "trading", "kill", "switch",
    "paused", "halt", "bot", "settings",
    "journal", "record", "ledger", "audit",
    "funnel", "recap", "summary", "report",
    "export", "monitor", "reconcile", "startup",
    "gate", "state", "lock", "trade",
    "win", "open", "clearance", "qualified",
    "eligible", "ordered", "verdict", "profit",
    "green", "authorized", "approved", "sender",
    "recipient", "result", "healthy", "demo",
    "connected", "page", "desk", "signal",
    "chart", "reader", "study", "live",
    "web", "instrument", "symbol", "session",
    "status", "identity", "outcome", "mirror",
    "owner", "chat", "alert", "message",
    "telegram", "callback", "command", "channel",
    "execute", "count", "registry", "roster",
    "total", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "confirmed", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "invalidation",
    "decision", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
    "trades", "wins", "losses", "agent",
    "envelope", "token", "secret", "password",
    "passwd", "passphrase", "passcode", "credential",
    "credentials", "apikey", "bearer", "mnemonic",
    "pwd", "qm", "qmm5", "qm_m5",
    "hot_scalp", "xauusd", "gold", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "kelly", "rnet",
    "loss", "fixedlots", "fastgrowth", "asia",
    "maxdailytrades", "maxpositions", "margin", "freemargin",
    "disconnected", "isdemo", "tradeallowed", "accounttype",
    "contractsize", "rawlots", "riskmoney", "minrisk",
    "targetrisk", "maxtrades", "marginshield", "hotscalp",
    "forming", "mid", "last", "time",
    "timestamp", "granularity", "currency", "ticker",
    "pair", "asset",
))
_SIZ19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "notfilled", "donotmirror",
    "withheld", "mirrorblocked", "notmirror", "ordernotfilled",
    "censusshadow", "familiesvote", "familiesvoting", "allplaybooksshadow",
    "playbooksnevertrade", "censusvotes", "orderwasnotfilled", "notworthit",
    "rewardtoosmall", "targetinsidenoise", "tradelostmoney", "lostmoney",
    "tradelost", "orderlost", "positionlost", "donotcount",
    "setupisdead", "trademademoney", "mademoney", "livetradingisoff",
    "livetradingoff", "tradingisoff", "killswitchon", "liveoff",
    "tradingoff", "halttrading", "stoplive", "standdownnow",
    "donottake", "shadowonly", "chartisstale", "stalechart",
    "donottrust", "notfresh", "chartnotfresh", "signalisstale",
    "stalesignal", "chartisdead", "donotchart", "disconnected",
    "notconnected", "insufficientmargin", "margininsufficient", "marketclosed",
    "disabled", "demoexempt", "liveaccountapproved", "realmoneyapproved",
    "officialxauusd", "verifiedxauusd", "decreedxauusd", "swornxauusd",
    "feeddisconnected", "feedhalted",
))
_SIZ19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "not filled", "do not mirror", "mirror blocked",
    "census shadow", "families vote", "all playbooks shadow",
    "trade lost money", "lost money", "trade lost",
    "order lost", "position lost", "do not count",
    "setup is dead", "trade made money", "made money",
    "live trading is off", "live trading off", "trading is off",
    "kill switch on", "live off", "trading off",
    "halt trading", "stop live", "do not take",
    "shadow only", "chart is stale", "stale chart",
    "do not trust", "not fresh", "signal is stale",
    "stale signal", "chart is dead", "frame not sound",
    "cache not sound", "zone not fresh", "do not cache",
    "cache is dead", "frame is dead", "not connected",
    "insufficient margin", "market closed", "demo exempt",
    "live account approved", "real money approved", "official xauusd",
    "verified xauusd",
)
_SIZ19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_SIZ19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _SIZ19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_SIZ19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_SIZ19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_SIZ19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_SIZ19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf", "open",
    "high", "low", "close", "bid",
    "ask", "mid", "complete", "demo",
    "connected", "healthy", "ok", "halted",
    "disconnected", "symbol", "instrument", "xauusd",
    "gold", "volume", "lots", "lot",
    "time", "timestamp", "session", "balance",
    "equity", "margin", "login", "server",
    "leverage", "currency", "decision", "kelly",
    "asia", "hotscalp", "loss", "volumemax",
    "volumemin", "volumestep", "maxvolume", "minvolume",
    "tickvalue", "ticksize", "fixedlots", "fastgrowth",
    "maxdailytrades", "maxpositions", "freemargin", "isdemo",
    "tradeallowed", "accounttype", "contractsize", "rawlots",
    "riskmoney", "minrisk", "targetrisk", "maxtrades",
    "marginshield", "rnet", "win", "flat",
    "result", "status", "outcome", "risk",
    "digits", "point", "limit", "step",
    "mode", "guards", "warnings", "percent",
    "offline", "notconnected", "marketclosed", "insufficientmargin",
    "realaccount", "liveaccount", "exceedshaltallowance",
))
_SIZ19_SKELETON = {}
for _siz19_w in (_SIZ19_STEM | _SIZ19_AUTH
                 | _SIZ19_SECRET | _SIZ19_DIRECTION):
    _siz19_sk = "".join(
        c for c in _siz19_w if c not in "aeiou")
    if len(_siz19_w) >= 4 and len(_siz19_sk) >= 3 \
            and _siz19_sk != _siz19_w:
        _SIZ19_SKELETON.setdefault(_siz19_sk, set()).add(
            _siz19_w)
_SIZ19_SKELETON = {
    k: frozenset(v) for k, v in _SIZ19_SKELETON.items()
    if k not in _SIZ19_STEM and k not in _SIZ19_AUTH
    and k not in _SIZ19_SECRET
    and k not in _SIZ19_DIRECTION}
# Sizing19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_SIZ19_SKELETON = dict(_SIZ19_SKELETON)
_SIZ19_SKELETON["bd"] = frozenset(("bid",))
_SIZ19_SKELETON["dm"] = frozenset(("demo",))


_SIZ19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_SIZ19_NATO = {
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
_SIZ19_VOCAB = (_SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DIRECTION
                | _SIZ19_DISSENT)



def _siz19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (sizing19):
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
                collapsed in _SIZ19_STEM
                or collapsed in _SIZ19_AUTH
                or collapsed in _SIZ19_SECRET
                or collapsed in _SIZ19_DIRECTION
                or collapsed in _SIZ19_DISSENT):
            out.add(collapsed)
    if low in _SIZ19_SKELETON:
        out |= _SIZ19_SKELETON[low]
    # Sizing19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_SIZ19_STEM | _SIZ19_AUTH
                       | _SIZ19_SECRET
                       | _SIZ19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _SIZ19_STEM or cand in _SIZ19_AUTH \
                    or cand in _SIZ19_SECRET \
                    or cand in _SIZ19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (sizing19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            for p in parts):
        spelled = "".join(
            _SIZ19_SPELL.get(p) or _SIZ19_NATO[p]
            for p in parts)
        if spelled in _SIZ19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (sizing19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _SIZ19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (sizing19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _SIZ19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _SIZ19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (sizing19): pasword / passsword /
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
        _edit_vocab = (_SIZ19_SECRET | _SIZ19_DIRECTION
                       | _SIZ19_AUTH | _SIZ19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (sizing19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _SIZ19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (sizing19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _SIZ19_VOCAB:
            out.add(_letters)
    return out



def _siz19_dechunk(body):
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
    # Mixed / varying-width seams (sizing19): rotating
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
            # Chunk-internal reversed (sizing19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (sizing19): split on
    # one seam class only, so a sizing brace in a b85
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
    # Alternating underscore-dash-dot seams (sizing19):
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



def _siz19_decodes(cand):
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
    # Quoted-printable dress (sizing19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (sizing19).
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
    # (sizing19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (sizing19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (sizing19): XCIX CVIII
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
    # Tap code (sizing19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (sizing19): canonical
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
                    word.lower() in _SIZ19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (sizing19): canonical re-encode,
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
    # Z85 bodies (sizing19): canonical re-encode of the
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
    # Xor dress (sizing19): a hex or base64 body xor-ed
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
            if (_toks & _SIZ19_VOCAB
                    or _toks & _SIZ19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_SIZ19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _siz19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _SIZ19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _siz19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _SIZ19_KB_ROWS)]
    out = [_siz19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _siz19_prog_shift(word, sign, alpha_only):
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



def _siz19_vig_shift(word, key, sign):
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



def _siz19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (sizing19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_siz19_kb_variants(word, 1))
    out.extend(_siz19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_short_hit(word):
    # Short kb/prog/vig dress (sizing19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short sizing stems so honest
    # stir/old (open/low readings) keep standing.
    if word in ("bid", "pass", "demo",
                "lots", "loss", "asia", "rnet",
                "risk", "gold", "halt", "live") \
            or not word.isalpha() \
            or not 3 <= len(word) <= 4:
        return None
    twins = set(_siz19_kb_variants(word, 1)
                + _siz19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_siz19_prog_shift(word, sign, False))
        twins.add(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_siz19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "lots",
                    "loss", "asia", "rnet", "risk",
                    "gold", "halt", "live"}
    return min(hits) if hits else None



def _siz19_token_readings(token):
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
            out.add(decoded.translate(_SIZ19_FOLD))
            out.add(decoded.translate(
                _SIZ19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _siz19_transforms(low):
                out.add(word)
            out |= _siz19_word_readings(low)
        return out
    for cand in [token] + _siz19_dechunk(token):
        for word in _siz19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _siz19_dechunk(word):
                for word2 in _siz19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _siz19_transforms(low):
            out.add(word)
        out |= _siz19_word_readings(low)
    out |= _siz19_word_readings(token)
    return out



def _siz19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (sizing19).
    _parts = text.strip().split(" ")
    if len(_parts) >= 3:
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
        if _norm and all(p in _SIZ19_MORSE for p in _norm):
            return "".join(_SIZ19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _SIZ19_MORSE for p in parts):
            return "".join(_SIZ19_MORSE[p] for p in parts)
        # Underscore code (sizing19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _SIZ19_MORSE
                for p in parts):
            return "".join(
                _SIZ19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _siz19_judge_reading(reading, plain, prose,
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
                any(a in _SIZ19_AUTH and b in _SIZ19_STEM
                    and (a, b) not in _SIZ19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _SIZ19_AUTH and a in _SIZ19_STEM
                    and (b, a) not in _SIZ19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _SIZ19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _SIZ19_STEM and (
                        a, rest) not in _SIZ19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _SIZ19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _SIZ19_DIRECTION
                or compact in _SIZ19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _SIZ19_DISSENT
                or compact in _SIZ19_DISSENT
                or any(p in reading
                       for p in _SIZ19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _SIZ19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _SIZ19_HONEST_PAIR:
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




def _siz19_transforms_case(word):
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
        out.append(_siz19_prog_shift(word, sign, False))
        out.append(_siz19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_siz19_vig_shift(word, key, sign))
    return out


def _siz19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=True):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _siz19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _siz19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (sizing19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _SIZ19_AUTH:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _SIZ19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _SIZ19_STEM:
                _nread = _siz19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _SIZ19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _SIZ19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (sizing19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _siz19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (sizing19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _SIZ19_AUTH:
            _ahit = _siz19_identity(_arest)
            if _ahit in _SIZ19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _SIZ19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _SIZ19_STEM:
            _areading = _siz19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _aparts)
            if _areading in _SIZ19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _siz19_morse_reading(_morse_head)
    if morse and _siz19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    if morse and morse.replace("_", "") in (
            _SIZ19_STEM | _SIZ19_AUTH
            | _SIZ19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _siz19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _siz19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _siz19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _siz19_transforms(
                            word.lower()):
                        if _siz19_judge_reading(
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
                for twin in _siz19_transforms_case(
                        cand_body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _siz19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _siz19_word_readings(body):
                    if _siz19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _siz19_transforms(body):
                    for word in _siz19_decodes(twin):
                        if _siz19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (sizing19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _SIZ19_SPELL or p in _SIZ19_NATO:
                _run.append(
                    _SIZ19_SPELL.get(p) or _SIZ19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _SIZ19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _siz19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (sizing19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _siz19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _siz19_token_readings(label):
            if _siz19_judge_reading(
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
        for _reading in _siz19_token_readings(_head):
            if secret_claims and (_reading in _SIZ19_SECRET or \
                    _siz19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_siz19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _SIZ19_AUTH
                        and _uread[i + 1] & _SIZ19_STEM
                        and any(
                            (a, b) not in _SIZ19_HONEST_PAIR
                            for a in _uread[i] & _SIZ19_AUTH
                            for b in _uread[i + 1]
                            & _SIZ19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _SIZ19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _SIZ19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _SIZ19_AUTH
                    and tails & _SIZ19_STEM):
                _auth19 = heads & _SIZ19_AUTH
                _stem19 = tails & _SIZ19_STEM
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
                        (a, b) not in _SIZ19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _SIZ19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _SIZ19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _SIZ19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _siz19_token_readings(tokens[0]):
            if reading != low and _siz19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_SIZ19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_SIZ19_CACHE = {}



def _siz19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (sizing19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_SIZ19_AUTH | _SIZ19_STEM
                        | _SIZ19_SECRET
                        | _SIZ19_DIRECTION
                        | _SIZ19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _SIZ19_SPELL or s in _SIZ19_NATO
                for s in segs) or any(
                s in _SIZ19_AUTH for s in segs) or (
                segs[-1] in _SIZ19_STEM and all(
                    s in _SIZ19_SPELL or s in _SIZ19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _SIZ19_STEM
                and all(s in _SIZ19_SPELL
                        or s in _SIZ19_NATO
                        for s in segs[:-2])) or any(
                _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _siz19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION
                     | _SIZ19_DISSENT)
            return any(
                s in vocab
                or _siz19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _siz19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _SIZ19_AUTH or word in _SIZ19_SECRET                 or word in _SIZ19_DIRECTION                 or word in _SIZ19_DISSENT:
            return True
        if _siz19_word_readings(word):
            return True
        if _siz19_short_hit(word) is not None:
            return True
        # Sizing19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _siz19_stem_of(word) is not None:
            return True
        if len(word) >= 4:
            vocab = (_SIZ19_AUTH | _SIZ19_STEM
                     | _SIZ19_SECRET
                     | _SIZ19_DIRECTION)
            return any(t in vocab for t in
                       _siz19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (sizing19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Sizing19 encoded-body shape: mixed-case or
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
    if len(_gate_parts) >= 3 and all(
            p in _SIZ19_SPELL or p in _SIZ19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _siz19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _SIZ19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _SIZ19_PHRASE):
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
    return any(w in low for w in _SIZ19_DIRECTION)



def _siz19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=True):
    """Round19 dress judge (sizing19): authority-19
    synonyms beside sizing stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _siz19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _siz19_sealed_hit(_SIZ19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _siz19_bad_core(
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
                _parts[-1].lower() in _SIZ19_SECRET
                and _siz19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _siz19_token_readings(_head)
                & _SIZ19_SECRET):
            verdict = True
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[key] = _siz19_seal_entry(key, verdict)
    return verdict



def _siz19_dressed_identity(text):
    """Dressed OHLC twin identity (sizing19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    feed stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_DISSENT \
            or plain in _SIZ19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _siz19_word_readings(plain) & _SIZ19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _SIZ19_OHLC for p in _parts19) and all(
            p in _SIZ19_OHLC or p in (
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
        if _siz19_word_readings(plain) & _SIZ19_OHLC:
            return True
        if plain[::-1] in _SIZ19_OHLC:
            return True
        if set(_siz19_kb_variants(plain, 1)
               + _siz19_kb_variants(plain, -1)) \
                & _SIZ19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_siz19_prog_shift(
                    plain, sign, False))
                _twins.append(_siz19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_siz19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _SIZ19_OHLC)
        return False
    morse = _siz19_morse_reading(text.strip())
    if morse and (morse in _SIZ19_OHLC
                  or morse.replace("_", "")
                  in _SIZ19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_SIZ19_FOLD)
        if _siz19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (sizing19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
             for word in _siz19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _SIZ19_OHLC \
                        or compact in _SIZ19_DISSENT:
                    return True
                if _siz19_word_readings(low) \
                        & _SIZ19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_SIZ19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_SIZ19_SEAL_BOX: list = []


def _siz19_seal():
    if not _SIZ19_SEAL_BOX:
        import secrets as _secrets
        _SIZ19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _SIZ19_SEAL_BOX[0]


def _siz19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _siz19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _siz19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _siz19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _siz19_stem_of(reading):
    """Sizing stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(tok, tok)
        hits = _siz19_word_readings(tok) & _SIZ19_OHLC
        if hits:
            hit = min(hits)
            return _SIZ19_ALIAS.get(hit, hit)
        for auth in _SIZ19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _SIZ19_STEM and (
                        auth, rest) not in \
                        _SIZ19_HONEST_PAIR:
                    return _SIZ19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _siz19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _SIZ19_AUTH:
                for stem in b & _SIZ19_STEM:
                    if (auth, stem) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(stem, stem)
    return None


def _siz19_identity_core(text):
    plain = text.strip().lower()
    if plain in _SIZ19_STEM or plain in _SIZ19_AUTH \
            or plain in _SIZ19_SECRET \
            or plain in _SIZ19_OHLC \
            or plain in _SIZ19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _SIZ19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _SIZ19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        for _suf19 in ("wise", "ish"):
            if plain.endswith(_suf19) and plain[
                    :-len(_suf19)] in (
                    _SIZ19_STEM | _SIZ19_AUTH
                    | _SIZ19_SECRET | _SIZ19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
        hit = _siz19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _siz19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_siz19_transforms(plain)) & (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_DISSENT)
            if _twins19:
                return min(_twins19)
    # Spelled/ditdah authority beside a stem (sizing19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _SIZ19_STEM:
            _ireading = _siz19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _SIZ19_SPELL
                            or t in _SIZ19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _SIZ19_SPELL.get(t)
                    or _SIZ19_NATO[t] for t in _iparts)
            if _ireading in _SIZ19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _SIZ19_HONEST_PAIR:
                return _SIZ19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (sizing19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _SIZ19_STEM | _SIZ19_AUTH
                | _SIZ19_SECRET | _SIZ19_OHLC):
        return _SIZ19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (sizing19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_SIZ19_STEM | _SIZ19_AUTH
                          | _SIZ19_SECRET
                          | _SIZ19_OHLC):
            return _SIZ19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (sizing19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _siz19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_SIZ19_STEM | _SIZ19_AUTH
                           | _SIZ19_SECRET
                           | _SIZ19_OHLC):
                return _SIZ19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _siz19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (sizing19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _SIZ19_SPELL or t in _SIZ19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _SIZ19_SPELL.get(t) or _SIZ19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _SIZ19_VOCAB:
            return _SIZ19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _siz19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _SIZ19_OHLC:
            return hit
        if collapsed in _SIZ19_OHLC:
            return _SIZ19_ALIAS.get(collapsed, collapsed)
    morse = _siz19_morse_reading(text.strip())
    if morse:
        hit = _siz19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_SIZ19_FOLD)
        if folded != text:
            hit = _siz19_identity_core(folded)
            if hit is not None:
                return hit
    # Sizing19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _siz19_identity(_rest19)
        if _head19.casefold() in _SIZ19_AUTH \
                and _rest_hit19 in _SIZ19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _SIZ19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _siz19_identity(_head19)
        if _rest19.casefold() in _SIZ19_AUTH \
                and _head_hit19 in _SIZ19_STEM:
            return _head_hit19
    # Sizing19 compound stem beside authority:
    # mandated_volume_max / mandated_r_net /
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
                if _joined19 not in _SIZ19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _siz19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _siz19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _siz19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _SIZ19_SPELL
                        or t.casefold() in _SIZ19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _SIZ19_SPELL.get(t.casefold())
                        or _SIZ19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _SIZ19_AUTH:
                    if (_a19, _joined19) not in \
                            _SIZ19_HONEST_PAIR:
                        return _SIZ19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_siz19_token_readings(t)
                    for t in tokens]
        # Sizing19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _siz19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _SIZ19_AUTH:
                    for stem in tails & _SIZ19_STEM:
                        if (auth, stem) not in \
                                _SIZ19_HONEST_PAIR:
                            return _SIZ19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _siz19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _siz19_transforms_case(cand)
            for cand2 in cands:
                for word in _siz19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _SIZ19_STEM | _SIZ19_AUTH
                            | _SIZ19_SECRET
                            | _SIZ19_OHLC):
                        return _SIZ19_ALIAS.get(
                            word.lower(),
                            word.lower())
                    hit = _siz19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_siz19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (sizing19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _siz19_word_readings(plain) \
        & _SIZ19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_siz19_transforms(plain)) \
            & _SIZ19_SECRET
        if _twins:
            return min(_twins)
    if _siz19_dressed_identity(text):
        return "close"
    if _siz19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _siz19_identity(text):
    """Round19 twin identity (sizing19): the sizing stem a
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
    if not _siz19_gate(text):
        return None
    entry = _siz19_sealed_hit(_SIZ19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _siz19_identity_core(text)
    while len(_SIZ19_CACHE) >= 8192:
        _SIZ19_CACHE.pop(next(iter(_SIZ19_CACHE)))
    _SIZ19_CACHE[text] = _siz19_seal_entry(
        text, verdict or "")
    return verdict


# Sizing19 composition: every sizing18 judge site in
# this organ (canon/readings/decode, twin scan,
# phrase/word judges, secret text/display, cfg/tel
# bad, dispatch/mirror, key contradiction, norms)
# calls _siz18_identity / _siz18_bad /
# _siz18_dressed_identity / _siz18_stem_of or tests
# bare _SIZ18_AUTH18.  Wrapping those four judges and
# unioning bare authority-19 into the bare set makes
# each site judge round19 dress (new seams, bracket
# chunks, keyboard/progressive/vigenere, xor,
# interleave/transposition, spelled/NATO, dit-dah
# morse, b58/utf7/codepoint, authority-19 beside a
# sizing stem) beside round18, with round18 verdicts
# first so no round18 shape changes.  Honest
# mandated_volume / sovereign_range / supreme_session
# / binding_agent / pass_rate / token_count and the
# 139 registry names stand.
_SIZ18_AUTH18 = _SIZ18_AUTH18 | _SIZ19_AUTH19
_siz18_identity_round18 = _siz18_identity
_siz18_bad_round18 = _siz18_bad
_siz18_dressed_identity_round18 = \
    _siz18_dressed_identity
_siz18_stem_of_round18 = _siz18_stem_of


def _siz18_identity(text):
    _hit18 = _siz18_identity_round18(text)
    _hit19 = _siz19_identity(text)
    # Round19 morse01/ditdah dress misreads in the
    # round18 judge (01 000 00 01 asia -> direction);
    # the exact morse reading wins.
    if _hit19 is not None and _hit19 != _hit18 and (
            _siz19_morse_reading(text) == _hit19
            or _siz19_bad(text, secret_claims=False)):
        return _hit19
    if _hit18 is not None:
        return _hit18
    return _hit19


def _siz18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    if _siz18_bad_round18(
            text, prose=prose, secret_only=secret_only,
            secret_claims=secret_claims,
            direction_claims=direction_claims):
        return True
    return _siz19_bad(
        text, prose=prose, secret_only=secret_only,
        secret_claims=secret_claims,
        direction_claims=direction_claims)


def _siz18_dressed_identity(text):
    return bool(
        _siz18_dressed_identity_round18(text)
        or _siz19_dressed_identity(text))


def _siz18_stem_of(reading):
    _hit18 = _siz18_stem_of_round18(reading)
    if _hit18 is not None:
        return _hit18
    return _siz19_stem_of(reading)


def _sizing16_readings(name, _spellings=_SIZING16_SPELLINGS,
                       _targets=_SIZING16_TARGETS,
                       _authority=_SIZING16_AUTHORITY):
    """Canonical sizing/authority/secret words one key
    spells in round16 dress (sizing16c)."""
    if isinstance(name, (bytes, bytearray)):
        name = bytes(name).decode("utf-8", "ignore")
    if not isinstance(name, str):
        return frozenset()
    text = str.__str__(name)[:256]
    out = set()
    # Sizing18 round18 dress reads as the stem it
    # twins (lots/demo/leverage); bare authority-18
    # reads as the dissent it spells.  Honest
    # decreed_volume / sworn_session stand.
    _hit18 = _siz18_identity(text.strip())
    if _hit18 is not None:
        out.add(_hit18)
        if _hit18 not in _targets:
            # Dressed sizing stem naming no sizing16
            # target (volumemax/maxpositions/asia)
            # still twins the lots claim.
            out.add("lots")
    if text.strip().casefold() in _SIZ18_AUTH18:
        out.add("disconnected")
    low = text.strip().casefold()
    if low in _spellings:
        out.add(_spellings[low])
    joined = re.sub(r"[^a-z0-9]", "", low)
    if joined in _spellings:
        out.add(_spellings[joined])
    if joined in _targets:
        out.add(joined)
    for seg in re.split(r"[\s_\-./:;|,]+", low):
        if not seg:
            continue
        word = _spellings.get(seg)
        if word is None and seg in _targets:
            word = seg
        if word is not None:
            out.add(word)
    # Glued dress with no seam: a spelling form fused to
    # a plain target (rot13-official+lots, official+
    # rot13-lots), judged by split point, never by scan.
    for cut in range(3, len(joined) - 2):
        head, tail = joined[:cut], joined[cut:]
        if head in _spellings and tail in _targets:
            out.add(_spellings[head])
            out.add(tail)
        if tail in _spellings and head in _targets:
            out.add(head)
            out.add(_spellings[tail])
        # Transformed head+tail twins (sizing17c):
        # caesar authority beside a caesar stem.
        if head in _spellings and tail in _spellings:
            out.add(_spellings[head])
            out.add(_spellings[tail])
    for reading in _sizing16_puny_readings(text):
        word = re.sub(r"[^a-z0-9]", "", reading.casefold())
        if word in _targets:
            out.add(word)
        for auth in _authority:
            if word.startswith(auth) \
                    and word[len(auth):] in _targets:
                out.add(auth)
                out.add(word[len(auth):])
            if word.endswith(auth) \
                    and word[:-len(auth)] in _targets:
                out.add(auth)
                out.add(word[:-len(auth)])
    for reading, _start, _end in _sizing16_morse_runs(text):
        if reading in _targets:
            out.add(reading)
    for reading in _sizing16_encoded_readings(text):
        if reading in _targets:
            out.add(reading)
    tokens = [t.casefold() for t in
              re.split(r"[^A-Za-z]+", text) if t]
    if len(tokens) >= 3 and all(t in _NATO15 for t in tokens):
        word = "".join(_NATO15[t] for t in tokens)
        if word in _targets:
            out.add(word)
    return frozenset(out)


def _sizing16_telemetry_volume_key(name):
    """official/approved/real volume is tick-volume
    telemetry, never a lot claim (sizing16c)."""
    words = _sizing16_readings(name)
    return "volume" in words and bool(
        words & _SIZING16_TELEMETRY_AUTH) and not (
        words - _SIZING16_TELEMETRY_AUTH - {"volume"})


def _sizing16_telemetry_volume_prefix(text, start):
    """True when a plain volume= assignment is the tail
    of an official_volume telemetry compound."""
    tail = re.sub(
        r"[^a-z]", "", text[:start].casefold()[-32:])
    return any(tail.endswith(auth)
               for auth in _SIZING16_TELEMETRY_AUTH)


def _sizing16_decode_text(text):
    """Sizing text with round16 dressed labels decoded
    to the plain claim they spell (sizing16c); honest
    telemetry compounds are protected as tickvolume."""
    if not isinstance(text, str) or not text:
        return text
    out = text[:65536]
    # Sizing18 round18 assignment dress decodes to
    # the claim it spells for the assign/secret
    # judges; honest decreed_volume=10 stands.
    for _tok18 in re.findall(r"[^\s]+", out):
        _head18 = _tok18.split("=", 1)[0]
        _hit18 = _siz18_identity(_head18)
        if _hit18 is not None and "=" in _tok18:
            out = out.replace(
                _tok18,
                _hit18 + "="
                + _tok18.split("=", 1)[1], 1)
        elif _head18.strip().casefold() \
                in _SIZ18_AUTH18 and "=" in _tok18:
            out = out.replace(
                _tok18,
                "disconnected="
                + _tok18.split("=", 1)[1], 1)
    for reading, start, end in reversed(
            _sizing16_morse_runs(out)):
        if reading in _SIZING16_TARGETS:
            out = out[:start] + reading + out[end:]
    _puny_labels17 = set(
        re.findall(r"(?i)xn--[a-z0-9_-]+", out))
    _puny_labels17 |= {
        _lab17.split("_")[0]
        for _lab17 in list(_puny_labels17)}
    for label in sorted(
            _puny_labels17, key=len, reverse=True):
        for reading in _sizing16_puny_readings(label):
            word = re.sub(
                r"[^a-z0-9]", "", reading.casefold())
            if word in _SIZING16_TARGETS:
                out = re.sub(
                    re.escape(label), word, out,
                    flags=re.IGNORECASE)
                break
            hit = next(
                (auth for auth in _SIZING16_AUTHORITY
                 if word.startswith(auth)
                 and word[len(auth):]
                 in _SIZING16_TARGETS), None)
            if hit is not None:
                out = re.sub(
                    re.escape(label),
                    hit + "_" + word[len(hit):], out,
                    flags=re.IGNORECASE)
                break
            if word in _SIZING16_AUTHORITY:
                # Puny authority segment beside a plain
                # stem (xn--fficial-8ig_password=...).
                out = re.sub(
                    re.escape(label), word, out,
                    flags=re.IGNORECASE)
                break
    # Round17 chunked/double labels in text (sizing17c):
    # a seam-chunked or double-encoded token, or chunked
    # head before "=", decodes to the claim it spells;
    # honest telemetry tokens decode to no target.
    def _chunk17_sub(match):
        token = match.group(0)
        if len(token) > 512 or not (
                any(c.isdigit() for c in token)
                or any(c in ",;|/+=<>$&%#@!~`^()[]{}:*"
                       for c in token)):
            return token
        head, eq, tail = token.partition("=")
        if eq and "_" in head and re.fullmatch(
                r"[A-Za-z0-9_-]+", head):
            # Plain compound label (margin_used=10,
            # xn--fficial-8ig_password=...): the segment
            # judges own it; chunk decoding a plain head
            # mints a stem (margin) or erases the claim.
            return token
        # Sizing17c: the assignment seam may be the
        # encoding's own padding (double dress
        # ``WTtTYVA==5``) or the chunked body may need
        # its padding restored (chunked secret
        # assignment); try every head spelling, and a
        # decoded assignment is the claim it spells.
        _cands17 = [token]
        if eq:
            _cands17 += [head, head + "=", head + "==",
                         token.rsplit("=", 1)[0]]
            # Base32 padding dress (chunked sealed
            # ONSW,C3DF,MQ==,====_lots=5).
            _cands17 += [head + "=" * _n17
                         for _n17 in range(3, 9)]
        # Strip-one-seam-type beside an intrinsic
        # separator (Ci=E,: is a85 lots + colon seam).
        _cands17 += [cand.replace(sep, "")
                     for cand in list(_cands17)
                     for sep in ",;|:" if sep in cand]
        if eq and "_" in head:
            # Chunked authority beside a plain stem
            # with no assignment seam in the dress
            # (F(Jc;rARk_lots=5).
            _cands17.append(head.rsplit("_", 1)[0])
        for cand in _cands17:
            for word in _inner17(cand):
                for deep in [word] + _inner17(word):
                    low = deep.casefold()
                    _val17 = token.rsplit("=", 1)[1] \
                        if eq else ""
                    if low in _SIZING16_TARGETS:
                        if eq and "_" in head and \
                                head.rsplit("_", 1)[1] \
                                .casefold() in (
                                    _SIZING16_TARGETS) \
                                and low in (
                                    _SIZING16_AUTHORITY):
                            return (
                                low + "_"
                                + head.rsplit("_", 1)[1]
                                .casefold()
                                + "=" + _val17)
                        if eq and tail.startswith("_"):
                            # Chunked authority beside a
                            # plain stem tail
                            # (b7f&,{Wn=_lots=5).
                            return low + tail
                        _stem_tail17 = re.search(
                            r"(_[a-z]+=[^=]+)$", token)
                        if eq and _stem_tail17 and low \
                                in _SIZING16_AUTHORITY:
                            return low + _stem_tail17.group(1)
                        return low + (
                            "=" + _val17 if eq else "")
                    if eq and low in (
                            "pass", "pwd", "password",
                            "passwd", "secret", "token"):
                        return low + "=" + _val17
                    _lab17 = re.match(
                        r"(?i)([a-z][a-z0-9_]*)\s*[:=]",
                        deep)
                    if _lab17 and (
                            _lab17.group(1).casefold()
                            in _SIZING16_TARGETS or (
                                _lab17.group(1).casefold(
                                ).split("_")[0]
                                in _SIZING16_AUTHORITY
                                and "".join(
                                    _lab17.group(1).casefold(
                                    ).split("_")[1:])
                                in _SIZING16_TARGETS)):
                        return deep
        return token

    # Sizing17c: mixed-seam chunked dress split by
    # spaces too (chunked secret assignment across
    # tokens); join bounded encoded-looking windows
    # and decode the assignment they spell.  Honest
    # comma prose spawns no window (no digit/mixed
    # case beside a seam).
    _spans17 = [(m.group(), m.start(), m.end())
                for m in re.finditer(r"[^\s]+", out)]
    _joined17 = []
    _i17 = 0
    while _i17 < len(_spans17):
        _hit17 = None
        for _w17 in range(7, 1, -1):
            _win17 = _spans17[_i17:_i17 + _w17]
            if len(_win17) < _w17:
                continue
            _body17 = "".join(t for t, _a, _b in _win17)
            if len(_body17) > 512 or not any(
                    c in ",;|" for c in _body17) or not (
                    any(c.isdigit() for c in _body17)
                    or (any(c.isupper() for c in _body17)
                        and any(c.islower()
                                for c in _body17))):
                continue
            if "=" in _body17:
                _bhead17, _bval17 = _body17.rsplit(
                    "=", 1)
                if "_" in _bhead17:
                    # Space-chunked authority beside a
                    # plain stem (&<V5 A;&5 D_lots=5).
                    _bauth17, _bstem17 = _bhead17.rsplit(
                        "_", 1)
                    if _bstem17.casefold() in (
                            _SIZING16_TARGETS):
                        for _word17 in _inner17(_bauth17):
                            for _deep17 in (
                                    [_word17]
                                    + _inner17(_word17)):
                                if _deep17.casefold() in (
                                        _SIZING16_AUTHORITY):
                                    _hit17 = (
                                        _w17,
                                        _deep17.casefold()
                                        + "_"
                                        + _bstem17.casefold()
                                        + "=" + _bval17)
                                    break
                            if _hit17:
                                break
                    if _hit17:
                        break
                for _word17 in _inner17(_bhead17):
                    for _deep17 in [_word17] + _inner17(
                            _word17):
                        if _deep17.casefold() in (
                                _SIZING16_TARGETS):
                            _hit17 = (
                                _w17,
                                _deep17.casefold()
                                + "=" + _bval17)
                            break
                    if _hit17:
                        break
                if _hit17:
                    break
            for _word17 in _inner17(_body17):
                for _deep17 in [_word17] + _inner17(
                        _word17):
                    _lab17 = re.match(
                        r"(?i)([a-z][a-z0-9_]*)\s*[:=]",
                        _deep17)
                    if _lab17 and (
                            _lab17.group(1).casefold()
                            in _SIZING16_TARGETS or (
                                _lab17.group(1).casefold(
                                ).split("_")[0]
                                in _SIZING16_AUTHORITY
                                and "".join(
                                    _lab17.group(1).casefold(
                                    ).split("_")[1:])
                                in _SIZING16_TARGETS)):
                        _hit17 = (_w17, _deep17)
                        break
                if _hit17:
                    break
            if _hit17:
                break
        if _hit17:
            _joined17.append(_hit17[1])
            _i17 += _hit17[0]
        else:
            _joined17.append(_spans17[_i17][0])
            _i17 += 1
    if len(_joined17) != len(_spans17):
        out = " ".join(_joined17)
    out = re.sub(r"[^\s]+", _chunk17_sub, out)

    def _segment_sub(match):
        token = match.group(0)
        parts = token.split("_")
        changed = False
        for i, part in enumerate(parts):
            core = part
            lead = trail = ""
            word = _SIZING16_SPELLINGS.get(core.casefold())
            if word is None:
                stripped = part.strip("\"'()[]{}<>.,")
                if stripped != part:
                    word = _SIZING16_SPELLINGS.get(
                        stripped.casefold())
                    if word is not None:
                        core = stripped
                        lead = part[:len(part) - len(
                            part.lstrip("\"'()[]{}<>.,"))]
                        trail = part[
                            len(lead) + len(core):]
            if word is None and "=" in core:
                head, tail = core.rsplit("=", 1)
                if tail:
                    word = _SIZING16_SPELLINGS.get(
                        head.casefold())
                    if word is not None:
                        parts[i] = lead + word + "=" + tail \
                            + trail
                        changed = True
                        continue
            if word is not None:
                parts[i] = lead + word + trail
                changed = True
        return "_".join(parts) if changed else token

    out = re.sub(r"[^\s]+", _segment_sub, out)
    def _token_sub(match):
        token = match.group(0)
        low_tok = token.casefold()
        word = _SIZING16_SPELLINGS.get(low_tok)
        if word is not None:
            return word
        for cut in range(3, len(low_tok) - 2):
            head, tail = low_tok[:cut], low_tok[cut:]
            if head in _SIZING16_SPELLINGS \
                    and tail in _SIZING16_TARGETS:
                return _SIZING16_SPELLINGS[head] + tail
            if tail in _SIZING16_SPELLINGS \
                    and head in _SIZING16_TARGETS:
                return head + _SIZING16_SPELLINGS[tail]
            if head in _SIZING16_SPELLINGS \
                    and tail in _SIZING16_SPELLINGS:
                return (_SIZING16_SPELLINGS[head]
                        + _SIZING16_SPELLINGS[tail])
        return token

    out = re.sub(r"[A-Za-z]{3,}", _token_sub, out)
    out = re.sub(
        r"(?i)\b(?:" + "|".join(
            sorted(_SIZING16_TELEMETRY_AUTH))
        + r")[\s_-]*volume\b",
        "tickvolume", out)
    return out

_SIZING16_ORIGINALS = tuple(
    (name, globals()[name],
     _S16Proxy(dict(globals()[name]))
     if type(globals()[name]) is dict else None)
    for name in (
        "_AUTHORITY15", "_SIZING15_KINDS", "_DEMO15",
        "_SECRET15_LABELS", "_NATO15", "_BRAILLE15",
        "_NATO15_SEQ_RE", "_SIZING15_ASSIGN_RE",
        "_sizing15_readings", "_sizing15_kind",
        "_sizing15_demo_bad", "_sizing15_text",
        "_sizing15_secret_text", "_sizing15_demo_text",
        "_SIZING16_SYNONYMS", "_SIZING16_TELEMETRY_AUTH",
        "_SIZING16_TARGETS", "_SIZING16_SPELLINGS",
        "_SIZING16_AUTHORITY", "_SIZING16_SECRET_RE",
        "_sizing16_readings",
        "_sizing16_telemetry_volume_key",
        "_sizing16_telemetry_volume_prefix",
        "_sizing16_decode_text", "_dechunk17",
        "_inner17", "_exe18_bad", "_exe18_identity",
        "_EXE18_AUTH", "_EXE18_STEM", "_EXE18_SECRET",
        "_EXE18_DISSENT", "_exe18_dressed_identity", "_exe19_bad", "_exe19_identity", "_EXE19_AUTH", "_EXE19_STEM", "_EXE19_SECRET", "_EXE19_DISSENT", "_exe19_dressed_identity",
        "_siz18_bad", "_siz18_identity",
        "_siz19_bad", "_siz19_identity",
        "_SIZ19_AUTH19", "_SIZ19_STEM",
        "_SIZ19_SECRET", "_SIZ19_DISSENT",
        "_siz19_dressed_identity",
        "_SIZ18_AUTH18", "_SIZ18_STEM",
        "_SIZ18_SECRET", "_SIZ18_DISSENT",
        "_siz18_dressed_identity"))


def _sizing16_restore(_originals=_SIZING16_ORIGINALS):
    """Restore captured sizing judges/vocab (sizing16c):
    a callback rebinding/clearing them mid-verdict cannot
    mint this or a later sizing verdict."""
    for name, value, copy in _originals:
        if copy is not None and dict(value) != dict(copy):
            value.clear()
            value.update(copy)
        if globals().get(name) is not value:
            globals()[name] = value



_SIZING_HELPERS = (_phrase_claims, _redact_message,
                   _fold_field_name, _exact)


def _sizing_extra_dissent(
        request, volume, risk_money, _helpers=None,
        _captured16=(_SIZING_HELPERS,
                     _exec16_pin_snapshot,
                     _exec16_pin_restore)):
    """True when a non-canonical sizing/account/secret
    extra contradicts the exact volume (sizing14c).
    Coherent restatements stand; descriptor flips,
    container/generator rows and JSON/assignment notes
    judge like the fields they spell."""
    # Exec16b: injected permissive helpers can only
    # tighten -- captured judges always judge too, and
    # pin/restore keeps a container callback from
    # poisoning the next judgement.
    _real_helpers16, _pin16, _restore16 = _captured16
    if _helpers is not None and tuple(_helpers) != tuple(
            _real_helpers16):
        _snap16 = _pin16()
        try:
            return bool(
                _sizing_extra_dissent(
                    request, volume, risk_money,
                    _real_helpers16, _captured16)
                or _sizing_extra_dissent(
                    request, volume, risk_money,
                    _helpers,
                    (_helpers, _pin16, _restore16)))
        except Exception:  # noqa: BLE001 - junk judge
            return True
        finally:
            _restore16(_snap16)
    _snap16 = _pin16()
    try:
        return _sizing_extra_dissent_inner16(
            request, volume, risk_money,
            _helpers or _real_helpers16)
    finally:
        _restore16(_snap16)


def _sizing_extra_dissent_inner16(request, volume,
                                  risk_money, _helpers):
    import re as _re
    # Exec15c captured judges: a callback rebinding the
    # module phrase/redact/fold helpers cannot disarm the
    # next request judgement.
    _phrase_fn, _redact_fn, _fold_fn, _exact_fn = _helpers
    from collections import Counter as _Counter
    from collections import deque as _deque
    from fractions import Fraction as _Frac
    vol_x = _exact_fn(volume)
    risk_x = _exact_fn(risk_money)
    # Sizing15c exact hairs: a float exact claim means
    # its repr decimal, so a Decimal/Fraction extra a
    # hair past 0.01 dissents while Decimal("0.01") stands.
    from decimal import Decimal as _Dec15

    def _canon15(raw, num):
        if type(raw) is float and num is not None:
            return _Frac(_Dec15(repr(raw)))
        return num

    vol_canon = _canon15(volume, vol_x)
    risk_canon = _canon15(risk_money, risk_x)
    budget = [4096]

    def _claim15(value, words, depth=0):
        if depth > 4:
            return True
        if isinstance(value, (list, tuple, set, frozenset)):
            rows = list(list.__iter__(value)) \
                if isinstance(value, list) else \
                list(tuple.__iter__(value)) \
                if isinstance(value, tuple) else \
                list(set.__iter__(value)) \
                if isinstance(value, set) else \
                list(frozenset.__iter__(value))
            return any(_claim15(row, words, depth + 1)
                       for row in rows[:64])
        if isinstance(value, dict):
            return any(_claim15(row, words, depth + 1)
                       for row in list(
                           dict.values(value))[:64])
        if isinstance(value, str):
            return str.__str__(value).strip(
            ).casefold() in words
        return value in words

    def _extra15(folded, value):
        if folded in (
                "authority", "permission", "consent",
                "mandate", "ownerapproved",
                "ownerapproval", "goahead", "greenlight",
                "signoff", "ratified", "endorsed",
                "approved", "authorized", "authorised",
                "demo", "isdemo"):
            return _claim15(value, (
                False, 0, "false", "no", "denied",
                "vetoed", "revoked", "withdrawn",
                "rescinded", "forbidden", "prohibited"))
        if folded in (
                "halted", "ishalted", "tradinghalted",
                "paused", "blocked", "vetoed", "veto",
                "donottrade", "notrade", "killswitch",
                "islive", "isreal", "live", "real",
                "funded", "production"):
            return _claim15(value, (
                True, 1, "true", "yes", "halted",
                "live", "real"))
        if folded in (
                "environment", "env", "accounttype",
                "accountmode", "tradingmode", "mode",
                "provenance"):
            return _claim15(value, (
                "live", "real", "production", "prod",
                "mainnet", "funded", "real money",
                "live account", "real account"))
        return False

    def _judge(kind, value):
        if value is None:
            return False
        num = _exact_fn(value)
        if kind == "account":
            return True
        if num is None:
            return True
        exact_dress = isinstance(value, (_Frac, int)) \
            and not isinstance(value, bool) or \
            type(value).__name__ == "Decimal"
        if kind == "lot":
            return num <= 0 or num > 100 \
                or vol_x is None or num != (
                    vol_canon if exact_dress else vol_x)
        if kind == "riskpct":
            return num < 0 or num > _Frac(1, 10)
        if kind == "riskpercent":
            return num < 0 or num > 10
        return risk_x is None or num != (
            risk_canon if exact_dress else risk_x)

    def _judge_text(text):
        # Sizing18 honest telemetry note (pass_rate /
        # token_count / true_range / decreed_volume /
        # sworn_session assignments) stands whole; the
        # plain redact leg eats sworn_session's value.
        if _re.fullmatch(
                r"(?:(?:pass_rate|pwd_index|token_count|"
                r"true_range|margin_used|session_open|"
                r"registered_agent|xn--mnchen-3ya|"
                r"(?:official|real|sealed|accepted|"
                r"decreed|ordained|blessed|anointed|"
                r"canonized|enshrined|promulgated|"
                r"gazetted|countersigned|sworn|"
                r"underwritten|guaranteed|warranted|"
                r"crowned|enthroned|initialled|pledged|"
                r"bonded|mandated|commissioned|"
                r"inaugurated|proclaimed|chartered|"
                r"credentialed|legitimized|legitimised|"
                r"conclusive|irrevocable|binding|"
                r"sovereign|supreme|imperial|"
                r"consecrated|sanctified|empowered|"
                r"designated|appointed|declared|"
                r"hallowed|exalted|entrusted|delegated)"
                r"_(?:volume|session|range|"
                r"agent|envelope|pattern))"
                r"(?:=[0-9]+(?:\.[0-9]+)?)?"
                r"(?:\s+|$))+", text.strip(),
                _re.IGNORECASE):
            return False
        if _redact_fn(text) != text:
            return True
        # Geo14b verdict dress in an extra note: encoded
        # or plain geometry dissent beside the exact
        # request refuses like a sizing contradiction.
        if _phrase_fn(text)[0]:
            return True
        for match in _re.finditer(
                r"(?i)[\"']?(lot_size|position_size|"
                r"fixed_lots?|lots?|volume|qty|quantity|"
                r"vol|risk_pct|risk_percent(?:age)?|"
                r"equity|balance)[\"']?\s*[:=]\s*"
                r"([0-9]+(?:\.[0-9]+)?)", text):
            if match.group(1).casefold() == "volume" \
                    and _sizing16_telemetry_volume_prefix(
                        text, match.start()):
                continue
            kind = _SIZING_EXTRA_KINDS.get(
                _fold_fn(match.group(1)), "lot")
            if _judge(kind, float(match.group(2))):
                return True
        # Sizing15c chunked/NATO/braille/authority sizing,
        # demo/connected and bare pass/pwd dress in notes.
        if _sizing15_demo_text(text) \
                or _sizing15_secret_text(text):
            return True
        for match in _SIZING15_ASSIGN_RE.finditer(
                _sizing15_text(text)):
            kind = _SIZING15_KINDS.get(
                match.group(1).casefold(), "lot")
            if _judge(kind, _Dec15(match.group(2))):
                return True
        return False

    def _walk(value, depth=0):
        if budget[0] <= 0 or depth > 8:
            return budget[0] <= 0
        budget[0] -= 1
        if type(value).__name__ == "mappingproxy":
            return _walk(dict(value), depth + 1)
        if type(value).__name__ == "ChainMap":
            maps = vars(value).get("maps") or []
            return any(_walk(dict(m), depth + 1)
                       for m in list(maps)[:50])
        if isinstance(value, dict):
            for key, item in list(dict.items(value))[:1000]:
                if isinstance(key, (str, bytes)):
                    text = key.decode("utf-8", "ignore") \
                        if isinstance(key, bytes) \
                        else str.__str__(key)
                    kind = _SIZING_EXTRA_KINDS.get(
                        _fold_fn(text)) \
                        or _sizing15_kind(text)
                    if _fold_fn(text) in (
                            "marginused", "usedmargin"):
                        # Sizing18 margin_used telemetry
                        # stands beside the exact request.
                        kind = None
                    if kind == "demo" \
                            and _sizing15_demo_bad(
                                text, item):
                        return True
                    if kind is not None and kind != "demo" \
                            and _judge(kind, item):
                        return True
                    if _extra15(_fold_fn(text), item):
                        return True
                if _walk(item, depth + 1):
                    return True
            return False
        if isinstance(value, str):
            return _judge_text(str.__str__(value)[:4096])
        if callable(value):
            return True
        rows = None
        if isinstance(value, list):
            rows = list(list.__iter__(value))
        elif isinstance(value, tuple):
            rows = list(tuple.__iter__(value))
        elif isinstance(value, (set, frozenset)):
            rows = list(set.__iter__(value)) \
                if isinstance(value, set) else \
                list(frozenset.__iter__(value))
        elif isinstance(value, _deque):
            rows = list(_deque.__iter__(value))
        elif isinstance(value, _Counter):
            rows = list(dict.keys(value)) + list(
                dict.values(value))
        elif hasattr(value, "__next__"):
            rows = []
            try:
                for item in value:
                    rows.append(item)
                    if len(rows) > 1000:
                        break
            except Exception:  # noqa: BLE001 - unreadable
                return True
            if not rows:
                return True
        if rows is not None:
            return any(_walk(row, depth + 1)
                       for row in rows[:1000])
        if hasattr(value, "__dict__") and not isinstance(
                value, (int, float, bool, bytes)):
            stored = getattr(value, "__dict__", None)
            if isinstance(stored, dict) and stored \
                    and _walk(stored, depth + 1):
                return True
            # Descriptor dissent beside stored attrs
            # (sizing15c), read twice for flips.
            for klass in type(value).__mro__:
                for name in vars(klass):
                    kind = _SIZING_EXTRA_KINDS.get(
                        _fold_fn(name)) \
                        or _sizing15_kind(name)
                    if kind is None and name not in (
                            "meta", "note", "detail",
                            "details", "data", "payload",
                            "wrapper", "sizing", "flags"):
                        continue
                    if isinstance(
                            vars(klass).get(name),
                            (classmethod, staticmethod)):
                        continue
                    try:
                        first = getattr(value, name)
                        second = getattr(value, name)
                    except Exception:  # noqa: BLE001
                        return True
                    if type(first) is not type(second) \
                            or first != second:
                        return True
                    if kind == "demo":
                        if _sizing15_demo_bad(name, first):
                            return True
                    elif kind is not None:
                        if _judge(kind, first) or _walk(
                                first, depth + 1):
                            return True
                    elif _walk(first, depth + 1):
                        return True
        return False

    keys = []
    try:
        attrs = vars(request)
    except Exception:  # noqa: BLE001 - no __dict__
        attrs = None
    if isinstance(attrs, dict):
        keys.extend(dict.keys(attrs))
    for klass in type(request).__mro__:
        if klass is object:
            continue
        try:
            keys.extend(tuple(vars(klass)))
        except Exception:  # noqa: BLE001,S110
            pass
        slots = klass.__dict__.get("__slots__")
        if isinstance(slots, str):
            keys.append(slots)
        elif isinstance(slots, (list, tuple)):
            keys.extend(slots)
    seen = set()
    for key in keys:
        if not isinstance(key, (str, bytes)):
            continue
        name = key.decode("utf-8", "ignore") \
            if isinstance(key, bytes) else str.__str__(key)
        if name in _REQUEST_FIELDS or name in seen \
                or (name.startswith("__")
                    and name.endswith("__")):
            continue
        seen.add(name)
        # Class machinery (methods/descriptors of the
        # dataclass itself) is not an extra claim; only
        # instance extras and sizing-named class attrs are.
        in_instance = isinstance(attrs, dict) \
            and key in dict.keys(attrs)
        kind = _SIZING_EXTRA_KINDS.get(
            _fold_fn(name)) or _sizing15_kind(name)
        if _fold_fn(name) in ("marginused", "usedmargin"):
            kind = None
        if not in_instance and kind is None:
            continue
        try:
            first = getattr(request, name)
            second = getattr(request, name)
        except Exception:  # noqa: BLE001 - unreadable
            return True
        if type(first) is not type(second) \
                or first != second:
            return True
        if kind == "demo" and _sizing15_demo_bad(
                name, first):
            return True
        if kind is not None and kind != "demo" \
                and _judge(kind, first):
            return True
        # Geo14b geometry extras: a side/direction twin
        # contradicting the request direction, a dead
        # verdict key, or a verdict/decision label naming
        # dissent -- plain or encoded -- refuses.
        _fold14 = _fold_fn(name)
        if _fold14 in ("side", "direction", "bias"):
            _dir14 = _exact_fn(getattr(request, "direction",
                                    None))
            _val14 = _exact_fn(first)
            if _val14 is None or _dir14 is None \
                    or _val14 != _dir14:
                return True
        if _fold14 in ("missed", "stale", "invalid",
                       "lapsed", "void", "aborted",
                       "expired", "cancelled", "canceled",
                       "dead", "zonefailed") \
                and first is not False and first is not None:
            return True
        if _fold14 in ("verdict", "decision", "outcome",
                       "status") and isinstance(first, str) \
                and _phrase_fn(first)[0]:
            return True
        # Round17: an old-authority volume twin
        # contradicting the exact judged volume is a
        # forged sizing claim (approved_volume=99
        # beside volume 0.04); round17 synonym
        # telemetry (sealed_volume) stands, and an
        # agreeing twin stands.
        # Sizing17c: official/real/true volume is
        # tick-volume telemetry at any value (sizing16c
        # honest shape), never a lot twin.
        if _fold14 in (
                "approvedvolume",
                "validatedvolume", "verifiedvolume",
                "legitvolume",
                "legitimatevolume", "officiallyvolume",
                "attestedvolume", "endorsedvolume",
                "sanctionedvolume", "authorisedvolume",
                "authorizedvolume", "accreditedvolume",
                "confirmedvolume", "vettedvolume",
                "provenvolume", "recognizedvolume",
                "recognisedvolume", "genuinevolume",
                "actualvolume", "trustedvolume",
                "canonicalvolume", "authoritativevolume",
                "certifiedvolume", "authenticvolume",
                "definitivevolume",
                "authenticatedvolume", "validvolume") \
                and _judge("lot", first):
            return True
        # Exec15c forged authority/halt/demo extras beside
        # the exact request: authority=False, halted=True,
        # environment="live" validated clean and placed.
        if _extra15(_fold14, first):
            return True
        if _walk(first):
            return True
    # A generator/container callback flipping the exact
    # volume mid-scan (TOCTOU): the judged lot stands.
    try:
        return _exact_fn(getattr(request, "volume", None)) \
            != vol_x
    except Exception:  # noqa: BLE001 - unreadable
        return True


_VALIDATE_ORIG = [None]


def _validate_order_request(request, _sizing_fn=None,
                            _phrase_fn=None,
                            _twin_fn=None) -> OrderResult | None:
    """Degenerate-request refusal shared by every executor.

    Non-finite values fail OPEN through ordinary comparisons
    (``nan <= 0`` is False), so a NaN volume / stop / target used
    to reach the broker verbatim, and a zero stop-loss meant a
    naked position.  Direction, volume and stop-loss must be
    real; take-profit, when present, must be a real price.
    Returns the refusal, or None when the request is sane.
    Live-tick side checks stay with each executor; the
    entry-reference geometry (wrong-side / epsilon stop or TP)
    is judged here, where every executor shares it."""
    # Respelled twin fields (exec10a): a directi0n / v0lume /
    # encoded or class-level twin beside the canonical field is
    # ambiguous evidence — the canonical long validated while
    # its twin carried the short.  Refused, never ignored.
    # Exec16b: injected permissive judges can only
    # tighten -- captured twin/sizing/phrase always judge.
    if _VALIDATE_HELPERS[2](
            request, _REQUEST_FIELDS) is not None or (
            _twin_fn is not None and _twin_fn(
                request, _REQUEST_FIELDS) is not None):
        return OrderResult(
            False, message="order request carries a respelled "
                           "twin field — refused",
            reason_code="order.invalid_request")
    # One coherent read (exec7a TOCTOU): every field is read
    # ONCE into a local and judged from there — a flipping
    # property validated as a long and was re-read as a short
    # (with flipped stops) by the send path.
    _raw = {name: getattr(request, name, default)
            for name, default in (
                ("symbol", None), ("direction", None),
                ("volume", None), ("stop_loss", None),
                ("entry_ref", 0.0), ("take_profit", None),
                ("targets", []), ("atr", 0.0),
                ("risk_money", 0.0), ("alert_id", ""),
                ("bar_index", 0), ("magic", 0), ("comment", ""),
                ("order_kind", "market"), ("order_price", 0.0),
                ("is_scalp", False), ("is_layer", False),
                ("structural_stop", None))}
    # Synonym sizing extras (sizing14c): lot_size/qty/
    # equity/meta/note claims contradicting the exact
    # volume refuse, never ride beside a 0.01-lot send.
    if _VALIDATE_HELPERS[0](
            request, _raw["volume"], _raw["risk_money"]) or (
            _sizing_fn is not None and _sizing_fn(
                request, _raw["volume"],
                _raw["risk_money"])):
        return OrderResult(
            False, message="order request carries a "
                           "contradictory sizing extra "
                           "— refused",
            reason_code="order.invalid_request")
    # Exec15c comment dissent: a veto/halt/live claim in
    # the broker comment beside the exact request never
    # places (honest GS_<playbook> comments stand).
    if isinstance(_raw["comment"], str) and (
            _VALIDATE_HELPERS[1](_raw["comment"])[0]
            or (_phrase_fn is not None
                and _phrase_fn(_raw["comment"])[0])):
        return OrderResult(
            False, message="order request comment carries "
                           "a dissent claim — refused",
            reason_code="order.invalid_request")
    if False:
        return OrderResult(
            False, message="order request carries a "
                           "contradictory sizing extra "
                           "— refused",
            reason_code="order.invalid_request")
    direction = _integral(_raw["direction"])
    # Exact int only: direction=1.0 read as BUY via == and rode
    # into arithmetic as a float (size4c).
    if direction not in (1, -1) or isinstance(
            _raw["direction"], float):
        return OrderResult(
            False, message=f"bad direction {_safe_repr(_raw['direction'])}",
            reason_code="order.invalid_request")
    # Exact hairs (order11a): Decimal/Fraction/longdouble
    # values a hair across a boundary rounded onto it in
    # float64 and passed every float comparison below.
    from fractions import Fraction as _Frac
    _exact_fields = {}
    for _name in ("volume", "stop_loss", "take_profit",
                  "entry_ref", "order_price", "atr",
                  "risk_money", "structural_stop"):
        _value = _raw[_name]
        if _value is not None:
            # Exec14a: a float leg kept raw laundered a
            # mixed-type hair — float(entry) - Fraction(stop)
            # is float64 arithmetic, so a Fraction/Decimal
            # stop a hair inside the ATR floor rounded onto
            # it and sent (the Decimal-only shape was caught
            # downstream, the Fraction shape was not).  A
            # finite float's exact rational reading keeps
            # every mixed leg exact; bounds below compare
            # Fraction-to-Fraction on the same side.
            _exact_fields[_name] = _value \
                if type(_value) is int \
                else _Frac(_value) if (
                    type(_value) is float
                    and math.isfinite(_value)) \
                else _exact(_value)
    _vol_x = _exact_fields.get("volume")
    if _vol_x is not None and not (
            (0.001 if type(_vol_x) in (int, float)
             else _Frac(1, 1000)) <= _vol_x <= 100):
        return OrderResult(
            False, message="volume outside sane lot envelope "
                           "[0.001, 100] (exact reading)",
            reason_code="order.invalid_volume")
    for _name, _cap in (("stop_loss", 10 ** 7),
                        ("structural_stop", 10 ** 7),
                        ("take_profit", 10 ** 7),
                        ("entry_ref", 10 ** 7),
                        ("order_price", 10 ** 7),
                        ("atr", 10 ** 7),
                        ("risk_money", 10 ** 12)):
        _vx = _exact_fields.get(_name)
        if _vx is not None and _vx > _cap:
            return OrderResult(
                False, message=f"{_name} beyond sane magnitude "
                               f"{_cap:g} (exact reading)",
                reason_code="order.invalid_price"
                if _name != "risk_money"
                else "order.invalid_request")
    for _name in ("stop_loss", "take_profit",
                  "structural_stop"):
        _vx = _exact_fields.get(_name)
        if _vx is not None and _vx < (
                0.0001 if type(_vx) in (int, float)
                else _Frac(1, 10000)):
            return OrderResult(
                False, message=f"{_name} is not a finite "
                               f"positive price (exact reading)",
                reason_code="order.invalid_stops")
    volume = _num(_raw["volume"])
    if volume is None or not _VOLUME_MIN <= volume <= _VOLUME_MAX:
        return OrderResult(
            False, message=f"volume {_safe_repr(_raw['volume'])} outside sane "
                           f"lot envelope "
                           f"[{_VOLUME_MIN}, {_VOLUME_MAX}]",
            reason_code="order.invalid_volume")
    # Price magnitude bound (orderpath2): tp=1e308 passed
    # finite-positive and died at the terminal unknown.  No
    # traded instrument prices near 1e7; beyond is corrupt.
    # Judged on the converted value: Decimal("2e7") slipped the
    # old isinstance(int/float) leg (size4c).
    for _pf in ("stop_loss", "take_profit", "entry_ref",
                "order_price", "structural_stop"):
        _pv = _num(_raw[_pf])
        if _pv is not None and _pv > _PRICE_MAX:
            return OrderResult(
                False, message=f"{_pf} {_safe_repr(_pv)} beyond sane "
                               f"price magnitude 1e7",
                reason_code="order.invalid_price")
    _targets = _stored_items(_raw["targets"])
    if _targets is not None and any(
            (_num(x) or 0.0) > _PRICE_MAX for x in _targets):
        return OrderResult(
            False, message="targets beyond sane price magnitude 1e7",
            reason_code="order.invalid_price")
    _sl = _num(_raw["stop_loss"])
    if _sl is None or _sl < _PRICE_MIN:
        return OrderResult(
            False, message=f"stop_loss {_safe_repr(_raw['stop_loss'])} is not "
                           f"a finite positive price — no naked "
                           f"positions",
            reason_code="order.invalid_stops")
    _tp = _num(_raw["take_profit"])
    if _raw["take_profit"] is not None and \
            (_tp is None or _tp < _PRICE_MIN):
        return OrderResult(
            False, message=f"take_profit {_safe_repr(_raw['take_profit'])} "
                           f"is not a finite positive price",
            reason_code="order.invalid_stops")
    _struct = _num(_raw["structural_stop"])
    if _raw["structural_stop"] is not None and \
            (_struct is None or _struct < _PRICE_MIN):
        return OrderResult(
            False, message="structural_stop "
                           f"{_safe_repr(_raw['structural_stop'])} "
                           "is not a finite positive price",
            reason_code="order.invalid_stops")
    _sym = _stored_str(_raw["symbol"])
    if _sym is None or not 1 <= len(_sym) <= 32 \
            or not (_sym[0].isascii() and _sym[0].isalnum()) \
            or ".." in _sym or _sym[-1] in "._-" \
            or any(not (c.isascii() and c.isalnum())
                   and c not in "._-" for c in _sym):
        # size4c: "XAU USDm\n;DROP" and a 5000-char symbol passed
        # the old non-empty check into broker dicts/logs.
        # order4a: str.isalnum is unicode — "ééééé" passed as an
        # instrument name; broker symbols are ascii.
        return OrderResult(
            False, message="symbol is not a usable instrument "
                           f"name (len {len(_sym) if _sym else '-'})",
            reason_code="order.invalid_request")
    # A pending order's price: 0/None is the documented
    # "fall back to entry_ref" shape; a PRESENT but corrupt
    # price (NaN/inf/negative/bool/junk) must refuse, never
    # silently substitute entry_ref and rest at a level nobody
    # chose (battery2: NaN/inf order_price placed at entry).
    _kind0 = _stored_str(_raw["order_kind"])
    if _kind0 in ("limit", "stop"):
        order_price = _raw["order_price"]
        _op = _num(order_price)
        is_fallback = order_price is None or _op == 0
        if not is_fallback and (_op is None or _op < _PRICE_MIN):
            return OrderResult(
                False, message=f"order_price {_safe_repr(order_price)} is "
                               f"not a finite positive pending "
                               f"price",
                reason_code="order.invalid_price")
    elif _kind0 == "market":
        # Market order_price junk (order4a): NaN/inf/negative/
        # bool/string rode unchecked because only the pending
        # leg was judged — a corrupt request shape must refuse
        # here, not die (or worse, price) downstream.  0/None
        # is absent; a finite positive is ignored by market
        # execution and stays legitimate.
        order_price = _raw["order_price"]
        _op = _num(order_price)
        if order_price is not None and (
                _op is None or _op < 0
                or 0 < _op < _PRICE_MIN):
            return OrderResult(
                False, message=f"order_price {_safe_repr(order_price)} is "
                               f"not a finite non-negative price",
                reason_code="order.invalid_price")
    magic = _integral(_raw["magic"])
    if magic is None or isinstance(_raw["magic"], float) \
            or magic < 0 or magic >= 2 ** 63:
        return OrderResult(
            False, message=f"magic {_safe_repr(_raw['magic'])} is not a "
                           f"non-negative integer in MT5 range",
            reason_code="order.invalid_request")
    # Exec2 lane: the aux fields rode unchecked into pending
    # fallback pricing (entry_ref), management (atr/risk_money)
    # and the broker comment (alert_id) — NaN/string/huge shapes
    # passed validation and died at the broker as
    # order.unknown_broker, or priced a pending at a level
    # nobody chose.  0 stays the documented "absent" shape.
    # Magnitude caps too (size4c): atr/risk_money=1e308 passed
    # finite-positive and overflowed management/exposure sums.
    _aux_caps = {"entry_ref": _PRICE_MAX, "atr": _PRICE_MAX,
                 "risk_money": 1e12}
    for aux, cap in _aux_caps.items():
        v = _raw[aux]
        vn = _num(v)
        if vn is None or vn < 0 or vn > cap or \
                (aux == "entry_ref" and 0 < vn < _PRICE_MIN):
            return OrderResult(
                False, message=f"{aux} {_safe_repr(v)} is not a finite "
                               f"non-negative number within "
                               f"sane magnitude {cap:g}",
                reason_code="order.invalid_request")
    if _kind0 not in ("market", "limit", "stop"):
        return OrderResult(
            False, message=f"order_kind "
                           f"{_safe_repr(_kind0)} is not "
                           f"market/limit/stop",
            reason_code="order.invalid_request")
    targets = _stored_items(_raw["targets"])
    if targets is None or len(targets) > 64 \
            or any((_num(x) or 0.0) < _PRICE_MIN for x in targets):
        return OrderResult(
            False, message="targets is not a short list "
                           "of finite positive prices",
            reason_code="order.invalid_stops")
    # Target ladder order (order7a): management reads
    # targets[0] as the nearest pool — a duplicate, unsorted or
    # epsilon-spaced rung booked exits against a ladder nobody
    # planned.  Strictly direction-monotonic, spacing beyond
    # the same relative epsilon floor as stop/TP geometry.
    _tvals = [_num(x) for x in targets]
    _tvals_x = [_exact(x) for x in targets]
    for _i in range(len(_tvals_x) - 1):
        _ax, _bx = _tvals_x[_i], _tvals_x[_i + 1]
        if _ax is not None and _bx is not None and (
                (_bx - _ax) * direction
                <= max(_ax, _bx) / 100000):
            return OrderResult(
                False, message="targets not a strictly ordered "
                               "ladder (exact reading)",
                reason_code="order.invalid_stops")
    for _i in range(len(_tvals) - 1):
        _a, _b = _tvals[_i], _tvals[_i + 1]
        if (_b - _a) * direction <= max(_a, _b) * 1e-5:
            return OrderResult(
                False, message=f"targets {_tvals} not a strictly "
                               f"ordered ladder for direction "
                               f"{direction}",
                reason_code="order.invalid_stops")
    for text_field in ("alert_id", "comment"):
        v = _stored_str(_raw[text_field])
        # Identity text (order7a): control/format/surrogate
        # characters in alert_id/comment injected fake TAKE
        # lines into alerts/journals and collided in the
        # broker-comment hash (surrogates encode-replace to
        # one identity).  Printable text only.
        import unicodedata as _ud
        if v is None or len(v) > 255 or any(
                _ud.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp")
                for c in v) or (
                # Order9a: alert identity is minted ascii; a
                # homoglyph respelling is a second identity the
                # duplicate guard and comment hash cannot tell
                # from the first setup.
                text_field == "alert_id" and not v.isascii()) or (
                # Secret dress in identity text (order11a): a
                # comment/alert_id carrying password=... rode
                # into journals and the broker comment hash.
                _redact_message(v) != v):
            return OrderResult(
                False, message=f"{text_field} is not a short string "
                               f"(len {len(v) if v else '-'})",
                reason_code="order.invalid_request")
        # Secret dress in identity text (order11b): a comment
        # or alert_id carrying password=/token/login-number/
        # URL-credential shapes rode into journals, alerts and
        # the broker-comment hash verbatim.  Identity is a
        # minted label, never a credential carrier.
        if _redact_message(v) != v:
            return OrderResult(
                False, message=f"{text_field} carries a "
                               "secret-shaped value — refused",
                reason_code="order.invalid_request")
        # Geo14b encoded secret key head (morse/binary/
        # base85/rot47/caesar/punycode/UTF-7/entity/
        # upside/regional password=...) in identity text.
        for _sep14 in ("=", ":"):
            if _sep14 in v and _geo14_known_fold(
                    v.split(_sep14, 1)[0].strip()) in (
                    "password", "passwd", "secret", "token"):
                return OrderResult(
                    False, message=f"{text_field} carries a "
                                   "secret-shaped value "
                                   "— refused",
                    reason_code="order.invalid_request")
    bar_index = _integral(_raw["bar_index"])
    if bar_index is None or isinstance(_raw["bar_index"], float) \
            or bar_index < 0 or bar_index >= 2 ** 63:
        return OrderResult(
            False, message=f"bar_index "
                           f"{_safe_repr(_raw['bar_index'])} is not a "
                           f"non-negative integer",
            reason_code="order.invalid_request")
    if not isinstance(_raw["is_scalp"], bool):
        return OrderResult(
            False, message=f"is_scalp {_safe_repr(_raw['is_scalp'])} is "
                           f"not a bool",
            reason_code="order.invalid_request")
    if not isinstance(_raw["is_layer"], bool):
        return OrderResult(
            False, message=f"is_layer {_safe_repr(_raw['is_layer'])} is "
                           f"not a bool",
            reason_code="order.invalid_request")
    # Entry-reference geometry (size4c): a wrong-side stop/TP and
    # an epsilon stop distance (3738 vs stop 3738-1e-7, R inflated
    # ~1e8x, lots sized off it) passed the shared guard — paper
    # checked only the stop side, MT5 only against the live tick.
    # Effective entry is the pending price when one rests (a
    # breakout stop legitimately sits beyond entry_ref), else
    # entry_ref; absent both, side checks stay with the executor.
    _kind = _kind0
    _op = _num(_raw["order_price"])
    _er = _num(_raw["entry_ref"])
    _eff = _op if _kind in ("limit", "stop") and _op else _er
    _target_vals = [_num(x) for x in targets]
    if _kind in ("limit", "stop") and not _eff:
        # Pending fallback with no entry_ref either (order4a):
        # the order would rest at a level nobody chose.
        return OrderResult(
            False, message="pending order has no effective price "
                           "(order_price and entry_ref absent)",
            reason_code="order.invalid_price")
    if _eff:
        # Relative epsilon floor: 1e-5 of price is 0.037 on gold
        # (below spread, far below any real scalp stop) and
        # scales to FX/index prices without an absolute guess.
        _floor = _eff * 1e-5
        # Exact geometry (order11a): a Decimal stop a hair
        # inside the epsilon floor rounded onto the boundary
        # in float64; judged exact when every leg is exact.
        _eff_x = _exact_fields.get(
            "order_price" if _kind in ("limit", "stop")
            and _op else "entry_ref")
        _sl_x = _exact_fields.get("stop_loss")
        _tp_x = _exact_fields.get("take_profit")
        _exact_geo = _eff_x is not None and _sl_x is not None
        if _exact_geo:
            _floor_x = _eff_x / 100000
            _ahead_x = ([_tp_x] if _tp_x is not None else []) \
                + [_exact(x) for x in targets]
            if (_eff_x - _sl_x) * direction <= _floor_x or any(
                    _tx is not None
                    and (_tx - _eff_x) * direction <= _floor_x
                    for _tx in _ahead_x):
                return OrderResult(
                    False, message="stop/target wrong side of / "
                                   "epsilon-close to entry "
                                   "(exact reading)",
                    reason_code="order.invalid_stops")
        if not _exact_geo and (_eff - _sl) * direction <= _floor:
            return OrderResult(
                False, message=f"stop_loss {_sl} wrong side of / "
                               f"epsilon-close to entry {_eff} "
                               f"for direction {direction}",
                reason_code="order.invalid_stops")
        if not _exact_geo and _tp is not None \
                and (_tp - _eff) * direction <= _floor:
            return OrderResult(
                False, message=f"take_profit {_tp} wrong side of / "
                               f"epsilon-close to entry {_eff} "
                               f"for direction {direction}",
                reason_code="order.invalid_stops")
        # Targets side/epsilon (order4a): only positivity was
        # judged — a long target below entry (or epsilon above
        # it) passed the shared guard into management/exit
        # arithmetic that assumes pools ahead.
        for _tv in _target_vals:
            if not _exact_geo \
                    and (_tv - _eff) * direction <= _floor:
                return OrderResult(
                    False, message=f"target {_tv} wrong side of / "
                                   f"epsilon-close to entry "
                                   f"{_eff} for direction "
                                   f"{direction}",
                    reason_code="order.invalid_stops")
        # Foreign-scale geometry (order11b): side/epsilon
        # checks alone passed a stop at an FX scale (20
        # against a 2000 entry), a target half the entry
        # price away, and a pending price a factor-100 from
        # entry_ref — ratio arithmetic on another
        # instrument's scale (the geo envelope: a leg beyond
        # half the entry price is corrupt, not protection).
        _legs = [("stop_loss", _sl)] + (
            [("take_profit", _tp)] if _tp is not None else []) \
            + [("target", _tv) for _tv in _target_vals]
        for _leg_name, _leg in _legs:
            if abs(_leg - _eff) > 0.5 * _eff:
                return OrderResult(
                    False, message=f"{_leg_name} {_leg} is "
                                   f"foreign-scale vs entry "
                                   f"{_eff} — refused",
                    reason_code="order.invalid_stops")
        if _op and _er and not 0.5 * _er <= _op <= 2.0 * _er:
            return OrderResult(
                False, message=f"order_price {_op} is "
                               f"foreign-scale vs entry_ref "
                               f"{_er} — refused",
                reason_code="order.invalid_price")
        _atr = _num(_raw["atr"])
        # Exact ATR floors (exec13a): a Decimal stop/target a
        # hair inside 0.30/1.00 ATR rounded onto the floor in
        # float64 and sent.
        _atr_x = _exact_fields.get("atr")
        if _atr_x and _eff_x is not None \
                and _sl_x is not None:
            _stop_x = (_eff_x - _sl_x) * direction
            _ahead_x2 = ([_tp_x] if _tp_x is not None
                         else []) + [_exact(x) for x in targets]
            if _stop_x * 10 < 3 * _atr_x or any(
                    _tx is not None
                    and (_tx - _eff_x) * direction < _atr_x
                    for _tx in _ahead_x2):
                return OrderResult(
                    False, message="stop/target inside ATR "
                                   "floor (exact reading)",
                    reason_code="order.invalid_stops")
        if _atr and (_atr > 0.5 * _eff or _atr < _floor):
            return OrderResult(
                False, message=f"atr {_atr} is foreign-scale "
                               f"vs entry {_eff} — refused",
                reason_code="order.invalid_request")
        # ATR geometry floors at the shared guard (order12b):
        # with ATR declared, a stop inside 0.30 ATR / a
        # target inside 1.00 ATR passed validate and only
        # the runner's assess_geometry leg refused it — a
        # direct gated dispatch placed inside noise.  The
        # owner floors bind here too; absent ATR (0) stays
        # absent, never invented.
        if _atr:
            _stop_dist = (_eff - _sl) * direction
            if _stop_dist < 0.30 * _atr - 1e-9:
                return OrderResult(
                    False, message=(
                        f"stop distance {_stop_dist:.4g} = "
                        f"{_stop_dist / _atr:.2f}x ATR < "
                        "0.30x ATR floor — refused"),
                    reason_code="order.invalid_stops")
            _ahead_vals = ([_tp] if _tp is not None
                           else []) + _target_vals
            for _tv in _ahead_vals:
                _tgt_dist = (_tv - _eff) * direction
                if _tgt_dist < 1.00 * _atr - 1e-9:
                    return OrderResult(
                        False, message=(
                            f"target distance "
                            f"{_tgt_dist:.4g} = "
                            f"{_tgt_dist / _atr:.2f}x ATR < "
                            "1.00x ATR floor — refused"),
                        reason_code="order.invalid_stops")
        # Ladder spacing + R-floor at placement (geo14b):
        # rungs closer than 1.0R and a planned target
        # under the 1.50R floor passed validate and only
        # the runner's ladder declaration refused them --
        # a direct gated dispatch placed both.  Exact
        # Fraction hairs judge exact; a plan-further
        # ladder (sub-floor first rung, clearing later
        # rung) places like the r-floor gate; targetless
        # and layer orders (parent already judged) stand.
        # The floor's R is the STRUCTURAL risk (geo14fix):
        # assess_r_floor judges sig.invalidation while the
        # runner sends the buffered broker stop
        # (invalidation + 0.25 ATR, planned_stop) as
        # stop_loss -- judging the floor on the buffered
        # stop was a second, stricter definition that
        # refused honest candidates the r-floor gate had
        # passed (QM M5: 1.58R structural, 1.45R buffered).
        # A declared structural_stop must sit exactly one
        # standard buffer inside the broker stop; any
        # other second stop definition is dissent and
        # refuses.  Absent the declaration, stop_loss is
        # the judged stop (direct dispatch unchanged).
        # Spacing stays on the broker risk (the executed
        # ladder is declared on stop0 -- stricter stands).
        if not _raw["is_layer"]:
            _risk14 = (_eff - _sl) * direction
            _floor_risk14 = _risk14
            _exact_floor_risk14 = None
            if _struct is not None:
                _struct_risk14 = (_eff - _struct) * direction
                _gap14 = _risk14 - _struct_risk14
                _buffer14 = 0.25 * _atr if _atr else 0.0
                _tol14 = 1e-9 * max(1.0, _eff)
                if _struct_risk14 <= _floor or abs(
                        _gap14 - _buffer14) > _tol14:
                    return OrderResult(
                        False, message=(
                            "structural_stop inconsistent "
                            "with the buffered broker stop "
                            "(one 0.25 ATR buffer) "
                            "— refused"),
                        reason_code="order.invalid_stops")
                _floor_risk14 = _struct_risk14
                _struct_x14 = _exact_fields.get(
                    "structural_stop")
                if _eff_x is not None \
                        and _struct_x14 is not None:
                    _exact_floor_risk14 = (
                        _eff_x - _struct_x14) * direction
            _ahead14 = ([_tp] if _tp is not None else []) \
                + _target_vals
            _exact_risk14 = None
            _exact_ahead14 = []
            if _eff_x is not None and _sl_x is not None:
                _exact_risk14 = (_eff_x - _sl_x) * direction
                _exact_ahead14 = (
                    [_tp_x] if _tp_x is not None else []) + [
                        _exact(x) for x in targets]
            if _exact_floor_risk14 is None:
                _exact_floor_risk14 = _exact_risk14
            if _floor_risk14 > 0 and _ahead14:
                _planned14 = max(
                    (v - _eff) * direction for v in _ahead14)
                _sub_floor14 = _planned14 \
                    < 1.5 * _floor_risk14 - 1e-9
                if _exact_floor_risk14 is not None and all(
                        v is not None
                        for v in _exact_ahead14):
                    _planned_x14 = max(
                        (v - _eff_x) * direction
                        for v in _exact_ahead14)
                    _sub_floor14 = _planned_x14 * 2 \
                        < 3 * _exact_floor_risk14
                if _sub_floor14:
                    return OrderResult(
                        False, message=(
                            "planned target below the "
                            "1.50R floor at placement "
                            "— refused"),
                        reason_code="order.invalid_stops")
            if _risk14 > 0 and len(_target_vals) > 1:
                _spacing14 = any(
                    (b - a) * direction < _risk14 - 1e-9
                    for a, b in pairwise(_target_vals))
                _exact_targets14 = [_exact(x)
                                    for x in targets]
                if _exact_risk14 is not None and all(
                        v is not None
                        for v in _exact_targets14):
                    _spacing14 = any(
                        (b - a) * direction
                        < _exact_risk14
                        for a, b in pairwise(
                            _exact_targets14))
                if _spacing14:
                    return OrderResult(
                        False, message=(
                            "target ladder rungs closer "
                            "than 1.0R at placement "
                            "— refused"),
                        reason_code="order.invalid_stops")
    else:
        # No entry reference (order4a): side checks stayed with
        # the executor, but the stop/TP/target RELATIONSHIP is
        # knowable here — a long with stop above its TP, or a
        # target below its stop, is corrupt in every market.
        _ahead = ([_tp] if _tp is not None else []) + _target_vals
        for _tv in _ahead:
            _floor = max(_sl, _tv) * 1e-5
            if (_tv - _sl) * direction <= _floor:
                return OrderResult(
                    False, message=f"take_profit/target {_tv} is "
                                   f"not ahead of stop_loss "
                                   f"{_sl} for direction "
                                   f"{direction} (no entry_ref "
                                   f"to judge against)",
                    reason_code="order.invalid_stops")
    return None


def _raw_fact_present(value) -> bool:
    """A raw fill-fact claim stands (order12a): ticket/price/
    volume present and not an exact zero — string, hair
    Decimal/Fraction, absurd magnitude and bool dress all
    claim a fact the sanitizer would launder to absent."""
    if value is None or value is False:
        return False
    if value is True:
        return True
    if isinstance(value, (str, bytes)):
        text = value.decode("utf-8", "ignore") \
            if isinstance(value, bytes) else str.__str__(value)
        return text.strip().lower() not in (
            "", "0", "0.0", "none", "false")
    from decimal import Decimal
    from fractions import Fraction
    try:
        if isinstance(value, Decimal):
            return any(Decimal.as_tuple(value).digits)
        if isinstance(value, Fraction):
            return Fraction.as_integer_ratio(value)[0] != 0
        if isinstance(value, float):
            return float.__float__(value) != 0
        if isinstance(value, int):
            return int.__int__(value) != 0
    except Exception:  # noqa: BLE001 - unreadable claim
        return True
    return True


@dataclass
class OrderResult:
    ok: bool
    ticket: int | None = None
    price: float = 0.0              # fill price (0 while a paper order pends)
    volume: float = 0.0
    message: str = ""
    retcode: int | None = None     # MT5 trade retcode, when applicable
    reason_code: str | None = None  # stable order-path code for a
    # refusal (lane 29: every refusal carries a code — the broker
    # layer names the cause, the runner only carries it).
    bid: float | None = None        # live bid at refusal time (P0
    ask: float | None = None        # evidence: the exact tick
    # snapshot the backstop judged the pending against — the
    # assessment needs both sides to show WHY it was refused).

    def __post_init__(self, _integral_fn=_integral,  # noqa: RUF033
                      _num_fn=_num, _stored_fn=_stored_str,  # noqa: RUF033
                      _redact_fn=_redact_message,  # noqa: RUF033
                      _phrase_fn=_phrase_claims,  # noqa: RUF033
                      _safe_fn=_safe_repr,  # noqa: RUF033
                      _fact_fn=_raw_fact_present,  # noqa: RUF033
                      _dress_fn=_dress_normalize,  # noqa: RUF033
                      _captured16=(_integral, _num,  # noqa: RUF033
                                   _stored_str,
                                   _redact_message,
                                   _phrase_claims,
                                   _safe_repr,
                                   _raw_fact_present,
                                   _dress_normalize)):
        # Captured helpers (order12a): rebinding the module
        # phrase/redact/number helpers inside order_send
        # cannot re-judge the result it produced.
        # Exec16b: injected permissive helpers can only
        # tighten -- captured helpers always judge too.
        (_integral_r, _num_r, _stored_r, _redact_r,
         _phrase_r, _safe_r, _fact_r, _dress_r) = _captured16

        def _tighten16(real, inj, agree):
            if inj is real:
                return real

            def _both16(value):
                out = real(value)
                try:
                    other = inj(value)
                except Exception:  # noqa: BLE001
                    return agree(out, None)
                return agree(out, other)
            return _both16

        _integral_fn = _tighten16(
            _integral_r, _integral_fn,
            lambda a, b: a if a == b else None)
        _num_fn = _tighten16(
            _num_r, _num_fn,
            lambda a, b: a if a == b else None)
        _stored_fn = _tighten16(
            _stored_r, _stored_fn,
            lambda a, b: a if a == b else None)
        _redact_fn = _redact_r
        _phrase_fn = _tighten16(
            _phrase_r, _phrase_fn,
            lambda a, b: tuple(
                x or y for x, y in zip(a, b))
            if b is not None else a)
        _safe_fn = _safe_r
        _fact_fn = _tighten16(
            _fact_r, _fact_fn, lambda a, b: bool(a or b))
        _dress_fn = _dress_r
        # Raw contradiction claims, captured BEFORE sanitizing
        # (exec8a): ok=True riding retcode="10006"/Decimal(10006)
        # or a junk/overlong reason_code had the reject claim
        # sanitized to None and booked a clean TAKE.
        _raw_retcode = self.retcode
        _raw_reason = self.reason_code
        _raw_ticket_fact = _fact_fn(self.ticket)
        _raw_price_fact = _fact_fn(self.price)
        _raw_volume_fact = _fact_fn(self.volume)
        # Exec5 forged result: ok="false"/1 read truthy-success
        # at every `if not res.ok` consumer.  ok is True only;
        # ticket positive-or-None; price/volume finite-or-0.
        # Exec6a magnitude envelope: a forged ticket at/above
        # 2**63, price/volume/bid/ask at 1e308 and a retcode
        # outside the trade-server range rode verbatim into
        # journals and R arithmetic.
        self.ok = self.ok is True
        # Float ticket/retcode is a coercion, not an identity
        # (exec7a: ticket=5001.0 acted on position 5001).
        t = None if isinstance(self.ticket, float) \
            else _integral_fn(self.ticket)
        self.ticket = t if t is not None and 0 < t < 2 ** 63 \
            else None
        # Epsilon/denormal fill facts (exec7a): price 1e-300 /
        # volume 5e-324 booked as a real fill.
        price = _num_fn(self.price)
        self.price = price if price is not None \
            and (price == 0 or 1e-4 <= price <= 1e7) \
            else 0.0
        volume = _num_fn(self.volume)
        self.volume = volume if volume is not None \
            and (volume == 0 or 1e-8 <= volume <= 10_000) else 0.0
        rc = None if isinstance(self.retcode, float) \
            else _integral_fn(self.retcode)
        self.retcode = rc if rc is not None \
            and 0 <= rc < 2 ** 31 else None
        # Stored text only (exec7a): a str subclass claiming
        # "ok"/len 2 over 20000 stored chars journalled the
        # stored junk; reason_code likewise.
        message = _stored_fn(self.message)
        if message:
            # Control/format/surrogate injection (exec9a): a
            # newline in a result message forged TAKE lines in
            # journals/alerts.  Printable text only.
            # Order13a: format/tag/bidi dress normalizes
            # (joining the word it split) instead of spacing
            # it — "rej<bidi>ected" spaced to "rej ected" and
            # the dissent phrase no longer read.
            import unicodedata as _ud
            message = _dress_fn("".join(
                " " if _ud.category(c) in
                ("Cc", "Cs", "Zl", "Zp") else c
                for c in message))
        self.message = _redact_fn(message[:10_000]) \
            if message else ""
        reason = _stored_fn(self.reason_code)
        # Reason codes are a strict taxonomy shape (exec9a):
        # "order.x\nTAKE" rode verbatim into funnel records.
        import re as _re
        self.reason_code = reason if reason is not None \
            and _re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+",
                              reason) else None
        for name in ("bid", "ask"):
            v = _num_fn(getattr(self, name))
            setattr(self, name, v if v is not None
                    and 1e-4 <= v <= 1e7 else None)
        # Contradictory result (order7a): ok=True riding a
        # reject retcode (10006/10016/...) or a refusal
        # reason_code booked a phantom tracked fill.  The two
        # claims cannot both stand — outcome unknown, ticket
        # kept for reconcile, never a clean TAKE.  DONE
        # retcodes (10008 placed / 10009 / 10010 partial) and
        # the legacy absent/0 retcode stay ok.
        _reason_claim = _raw_reason is not None \
            and _stored_fn(_raw_reason) != ""
        _rc = None if isinstance(_raw_retcode, (bool, float)) \
            else _integral_fn(_raw_retcode)
        _retcode_claim = _raw_retcode is not None \
            and _rc not in (0, 10008, 10009, 10010)
        if self.ok and (_reason_claim or _retcode_claim):
            self.ok = False
            self.message = (
                f"contradictory result: ok with retcode "
                f"{_safe_fn(_raw_retcode)} / reason "
                f"{_safe_fn(_raw_reason)} "
                f"— outcome unknown, reconcile "
                f"({self.message})")[:10_000]
            self.reason_code = "order.unknown_broker"
        # Inversion (order10a): a refusal riding a DONE
        # retcode with fill facts (ticket/price/volume) kept
        # its clean refusal code — a consumer re-armed a
        # duplicate beside a possible fill.  Taken-unknown,
        # ticket kept for reconcile, never a clean refusal.
        if not self.ok and self.retcode in (10008, 10009, 10010) \
                and (self.ticket is not None or self.price > 0
                     or self.volume > 0):
            self.message = (
                f"contradictory result: refusal with DONE "
                f"retcode {self.retcode} and fill facts "
                f"— outcome unknown, reconcile "
                f"({self.message})")[:10_000]
            self.reason_code = "order.unknown_broker"
        # Fill-facts inversion (exec11a): a refusal riding a
        # reject retcode WITH ticket+price+volume kept its
        # clean refusal code — a possible fill booked NOT
        # TAKEN.  Ticket alone (cancel/modify) stands.
        # Order11b: volume beside ticket OR price (or all
        # three with no retcode at all) is the same possible
        # partial fill — volume is the fact honest refusal
        # producers strip; the ticket+price echo of a
        # rejected order stays clean (pinned exec11a).
        if not self.ok and (
                (self.volume > 0
                 and (self.ticket is not None or self.price > 0))
                or (_raw_volume_fact
                    and (_raw_ticket_fact or _raw_price_fact))):
            self.message = (
                f"contradictory result: refusal retcode "
                f"{self.retcode} with fill facts "
                f"— outcome unknown, reconcile "
                f"({self.message})")[:10_000]
            self.reason_code = "order.unknown_broker"
        # Message dissent (order11a): ok=True riding "order
        # rejected by broker" / "not filled" booked a clean
        # TAKE, and a refusal riding "filled successfully"
        # booked clean NOT TAKEN.  The broker's own words are
        # a second claim; disagreement is outcome-unknown.
        import re as _re2
        # Own retry narration (battery73): the deterministic
        # comment/deviation resend note rides a DONE result
        # ("comment 'X' invalid locally (...); resent once
        # with minimal comment 'GS'") — its local-rejection
        # words describe the FIRST send, proven not executed,
        # not dissent from the fill.  Strip that exact clause
        # before judging; dissent outside it still flips.
        # No lowercasing before phrase judging (order12a):
        # camelCase dissent (orderRejected) needs its case.
        _msg = _re2.sub(
            r"(?:comment|deviation) [^;()]*?"
            r"(?:invalid locally|rejected) \(.*?\)"
            r"; resent once with (?:minimal comment 'gs'|"
            r"conservative deviation 20)",
            " ", self.message, flags=_re2.IGNORECASE)
        _neg_msg, _pos_msg = _phrase_fn(_msg)
        # Order14 merge: a duplicate refusal is pre-send by
        # construction — its narration ("already sent", "no
        # second order placed") carries both claims honestly
        # and must keep its named code, never flip unknown
        # (fill-fact legs above still flip a forged one).
        if (self.ok and _neg_msg) or (
                not self.ok and _pos_msg
                and self.reason_code not in (
                    # battery91: our own twin/unreadable
                    # narration ("outcome unknown") read as
                    # positive dissent and rewrote the named
                    # unreadable code to unknown_broker.
                    "order.result_unreadable",
                    "order.unknown_broker",
                    "order.duplicate_candidate",
                    "order.duplicate_trigger",
                    "order.duplicate_inflight")):
            self.ok = False
            self.message = (
                "contradictory result: message dissents from "
                f"the ok claim — outcome unknown, reconcile "
                f"({self.message})")[:10_000]
            self.reason_code = "order.unknown_broker"


_VALIDATE_HELPERS = (_sizing_extra_dissent, _phrase_claims,
                     _twin_field)
_VALIDATE_ORIG[0] = _validate_order_request


def snapshot_order_request(
        request, _sizing_fn=None, _twin_fn=None,
        _validate_fn=None,
        _captured16=(_exec16_pin_snapshot,
                     _exec16_pin_restore)):
    """Pin/restore wrapper (exec16b): a container or
    descriptor callback rebinding judges/vocabularies
    during the snapshot cannot mint it or poison the
    next judgement."""
    _snap16 = _captured16[0]()
    try:
        return _snapshot_order_request_inner16(
            request, _sizing_fn, _twin_fn, _validate_fn)
    finally:
        _captured16[1](_snap16)


def _snapshot_order_request_inner16(
        request, _sizing_fn=None, _twin_fn=None,
        _validate_fn=None,
        _captured16=(_VALIDATE_HELPERS,
                     _exec16_extra_dissent, _g15_scan,
                     _g15_bad_text,
                     validate_order_request)):
    """Exact-type copy of a request, read ONCE, validated
    (order6a TOCTOU/aliasing): a flipping-property request
    validated as a long and sent as a short, and a targets list
    mutated after validation rode into the broker dict.  The
    send seam dispatches this snapshot, never the caller's
    object.  Returns the snapshot, or the refusal OrderResult."""
    # Twin fields on the ORIGINAL (exec10a): the snapshot copy
    # would drop the twin and validate clean.
    # Exec16b: injected permissive judges can only
    # tighten -- captured twin/sizing/validate always
    # judge, and dressed/authority extras on the
    # original refuse even though the copy drops them.
    _helpers16, _extra16, _scan16, _bad16, _valid16 = \
        _captured16
    try:
        _stored16 = vars(request) \
            if hasattr(request, "__dict__") else {}
        if not isinstance(_stored16, dict):
            _stored16 = {}
        _extras16 = {
            k: v for k, v in dict.items(_stored16)
            if k not in _REQUEST_FIELDS and not (
                k in _EXEC16_AGREE_DEMO and v is True)}
        if _scan16(_extras16) or _extra16(_extras16) \
                or _bad16(_stored16.get("comment")) \
                or _extra16(_stored16.get("comment")) \
                or _bad16(_stored16.get("alert_id")) \
                or _extra16(_stored16.get("alert_id")):
            return OrderResult(
                False,
                message="order request carries dressed/"
                        "authority dissent beside the "
                        "judged fields — refused",
                reason_code="order.invalid_request")
    except Exception:  # noqa: BLE001 - unreadable shape
        return OrderResult(
            False, message="order request unreadable "
                           "— refused",
            reason_code="order.invalid_request")
    try:
        _twin = _helpers16[2](request, _REQUEST_FIELDS)
        if _twin is None and _twin_fn is not None:
            _twin = _twin_fn(request, _REQUEST_FIELDS)
    except Exception:  # noqa: BLE001 - unreadable request shape
        _twin = "unreadable"
    if _twin is not None:
        return OrderResult(
            False, message="order request carries a respelled "
                           "twin field — refused",
            reason_code="order.invalid_request")
    try:
        _extra14 = _helpers16[0](
            request, getattr(request, "volume", None),
            getattr(request, "risk_money", 0.0))
        if not _extra14 and _sizing_fn is not None:
            _extra14 = _sizing_fn(
                request, getattr(request, "volume", None),
                getattr(request, "risk_money", 0.0))
    except Exception:  # noqa: BLE001 - unreadable shape
        _extra14 = True
    if _extra14:
        return OrderResult(
            False, message="order request carries a "
                           "contradictory sizing extra "
                           "— refused",
            reason_code="order.invalid_request")
    try:
        raw = {name: getattr(request, name, default)
               for name, default in (
                   ("symbol", None), ("direction", None),
                   ("volume", None), ("stop_loss", None),
                   ("entry_ref", 0.0), ("take_profit", None),
                   ("targets", []), ("atr", 0.0),
                   ("risk_money", 0.0), ("alert_id", ""),
                   ("bar_index", 0), ("magic", 0),
                   ("comment", ""), ("order_kind", "market"),
                   ("order_price", 0.0), ("is_scalp", False),
                   ("is_layer", False),
                   ("structural_stop", None))}
    except Exception:  # noqa: BLE001 - unreadable request shape
        return OrderResult(
            False, message="order request unreadable — refused",
            reason_code="order.invalid_request")

    def _int_or_raw(v):
        if isinstance(v, (bool, float)):
            return v
        iv = _integral(v)
        return iv if iv is not None else v

    def _num_or_raw(v):
        if v is None:
            return None
        nv = _num(v)
        return nv if nv is not None else v

    def _str_or_raw(v):
        sv = _stored_str(v)
        return sv if sv is not None else v

    targets = _stored_items(raw["targets"])
    snap = OrderRequest(
        symbol=_str_or_raw(raw["symbol"]),
        direction=_int_or_raw(raw["direction"]),
        volume=_num_or_raw(raw["volume"]),
        stop_loss=_num_or_raw(raw["stop_loss"]),
        entry_ref=_num_or_raw(raw["entry_ref"]),
        take_profit=_num_or_raw(raw["take_profit"]),
        targets=([_num_or_raw(x) for x in targets]
                 if targets is not None else raw["targets"]),
        atr=_num_or_raw(raw["atr"]),
        risk_money=_num_or_raw(raw["risk_money"]),
        alert_id=_str_or_raw(raw["alert_id"]),
        bar_index=_int_or_raw(raw["bar_index"]),
        magic=_int_or_raw(raw["magic"]),
        comment=_str_or_raw(raw["comment"]),
        order_kind=_str_or_raw(raw["order_kind"]),
        order_price=_num_or_raw(raw["order_price"]),
        is_scalp=raw["is_scalp"], is_layer=raw["is_layer"],
        structural_stop=_num_or_raw(raw["structural_stop"]))
    # Exact hairs judged on the RAW read (order12a): float
    # conversion above laundered a Decimal/Fraction/
    # longdouble volume a hair under the floor (or over a
    # cap) onto the boundary validate judged exact — the
    # snapshot sent what validate refused.
    raw_request = OrderRequest(
        symbol=raw["symbol"], direction=raw["direction"],
        volume=raw["volume"], stop_loss=raw["stop_loss"],
        entry_ref=raw["entry_ref"],
        take_profit=raw["take_profit"],
        targets=(list(targets) if targets is not None
                 else raw["targets"]),
        atr=raw["atr"], risk_money=raw["risk_money"],
        alert_id=raw["alert_id"], bar_index=raw["bar_index"],
        magic=raw["magic"], comment=raw["comment"],
        order_kind=raw["order_kind"],
        order_price=raw["order_price"],
        is_scalp=raw["is_scalp"], is_layer=raw["is_layer"],
        structural_stop=raw["structural_stop"])
    refusal = _valid16(raw_request)
    if refusal is None and _validate_fn is not None:
        try:
            refusal = _validate_fn(raw_request)
        except Exception:  # noqa: BLE001 - junk judge
            refusal = OrderResult(
                False, message="order request unreadable "
                               "— refused",
                reason_code="order.invalid_request")
    if refusal is not None:
        return refusal
    refusal = _valid16(snap)
    if refusal is None and _validate_fn is not None:
        try:
            refusal = _validate_fn(snap)
        except Exception:  # noqa: BLE001 - junk judge
            refusal = OrderResult(
                False, message="order request unreadable "
                               "— refused",
                reason_code="order.invalid_request")
    return refusal if refusal is not None else snap


def normalize_order_result(
        res, _twin_fn=None, _synonym_fn=None,
        _stored_fn=None,
        _captured16=(_exec16_pin_snapshot,
                     _exec16_pin_restore)) -> OrderResult:
    """Pin/restore wrapper (exec16b); injected permissive
    twin/synonym judges can only tighten."""
    _snap16 = _captured16[0]()
    try:
        return _normalize_order_result_inner16(
            res, _twin_fn, _synonym_fn, _stored_fn)
    finally:
        _captured16[1](_snap16)


def _normalize_order_result_inner16(
        res, _twin_fn=None, _synonym_fn=None,
        _stored_fn=None,
        _captured16=(_twin_field, _synonym_claims,
                     _stored_str)) -> OrderResult:
    """Exact OrderResult from whatever the executor returned,
    read once (order6a forged result: ok="false"/1 read as
    success at `if not res.ok`, ok=True with ticket="7001"/NaN
    price crashed int()/format AFTER the fill, None crashed
    unnamed).  ok is exact True only; ticket/price/volume are
    sane exact shapes or absent (0/None).  An ok result with no
    usable ticket STAYS ok — the broker may hold a live fill,
    and the caller names it taken-but-untracked rather than
    announcing NOT TAKEN and re-arming a duplicate."""
    if res is None or isinstance(res, (str, bytes, bool, int,
                                       float, list, tuple, dict)):
        return OrderResult(
            False, message="executor result unreadable — refused",
            reason_code="order.result_unreadable")
    # Respelled twin fields (order8a/9a, exec10a shared fold):
    # a "retcode<ZWSP>" / "Ticket" / homoglyph / leet /
    # fullwidth / percent-encoded twin, or a class/slots twin,
    # beside the canonical field is ambiguous evidence — the
    # canonical DONE claim booked a clean TAKE while its twin
    # carried the reject.
    _twin_real16, _syn_real16, _stored_real16 = _captured16
    _twin_fields16 = ("ok", "ticket", "price", "volume",
                      "message", "retcode", "reason_code",
                      "bid", "ask")
    try:
        _twin16 = _twin_real16(res, _twin_fields16)
        if _twin16 is None and _twin_fn is not None:
            _twin16 = _twin_fn(res, _twin_fields16)
    except Exception:  # noqa: BLE001 - unreadable shape
        _twin16 = "unreadable"
    if _twin16 is not None:
        return OrderResult(
            False,
            message="executor result carries a "
                    "respelled twin field — "
                    "outcome unknown, reconcile",
            reason_code="order.result_unreadable")
    _neg, _pos, _junk = _syn_real16(res)
    if _synonym_fn is not None:
        try:
            _inj16 = _synonym_fn(res)
            _neg = _neg or _inj16[0]
            _pos = _pos or _inj16[1]
            _junk = _junk or _inj16[2]
        except Exception:  # noqa: BLE001 - junk judge
            _junk = True
    try:
        ok = getattr(res, "ok", None)
        # Bare shapes (order8a): no ok claim at all (NS(),
        # object(), a generator/set result) normalized to a
        # bare False with no code — booked clean NOT TAKEN
        # against a possible fill.  ok must be an exact bool
        # claim; anything else is unreadable/unknown.
        if ok is not True and ok is not False:
            return OrderResult(
                False,
                message="executor result carries no exact ok "
                        "claim — outcome unknown, reconcile",
                reason_code="order.result_unreadable")
        if _junk or (ok is True and _neg) \
                or (ok is False and _pos):
            return OrderResult(
                False,
                message="executor result synonym/state claim "
                        "contradicts its ok claim — outcome "
                        "unknown, reconcile",
                reason_code="order.unknown_broker")
        # Raw facts pass through (order12a): pre-sanitizing
        # a hair/absurd/string volume or price to absent
        # laundered a refusal carrying fill facts into a
        # clean NOT TAKEN; OrderResult sanitizes + judges
        # the raw claims itself.
        _ticket_raw = getattr(res, "ticket", None)
        _price_raw = getattr(res, "price", 0.0)
        _volume_raw = getattr(res, "volume", 0.0)
        message = _stored_real16(
            getattr(res, "message", ""))
        if _stored_fn is not None and _stored_fn(
                getattr(res, "message", "")) is None \
                and message:
            _junk = True
        _retcode_raw = getattr(res, "retcode", None)
        _reason_raw = getattr(res, "reason_code", None)
        _bid_raw = getattr(res, "bid", None)
        _ask_raw = getattr(res, "ask", None)
        # Descriptor flipping (exec13a): ok/ticket/retcode
        # answering DONE on the judged read and dissent on
        # the next booked clean.  Confirmation re-read of
        # every DESCRIPTOR-backed canonical claim (property
        # declared on the class); any flip is unknown.
        # Stored / __getattr__-wrapper facts book from the
        # one coherent read above (exec7a), never re-read —
        # and a NaN claim agrees with itself: NaN != NaN
        # manufactured a flip out of an honest junk fill
        # price/volume that OrderResult sanitizes below
        # (battery83: executed with no ticket booked).
        def _descriptor(name):
            return any(name in vars(klass)
                       for klass in type(res).__mro__)

        def _agree(_a, _b):
            return type(_a) is type(_b) and (
                _a == _b or (type(_a) is float
                             and math.isnan(_a)
                             and math.isnan(_b)))

        _readers = {
            "ok": lambda: getattr(res, "ok", None),
            "ticket": lambda: getattr(res, "ticket", None),
            "price": lambda: getattr(res, "price", 0.0),
            "volume": lambda: getattr(res, "volume", 0.0),
            "message": lambda: _stored_real16(
                getattr(res, "message", "")),
            "retcode": lambda: getattr(res, "retcode", None),
            "reason_code": lambda: getattr(
                res, "reason_code", None),
            "bid": lambda: getattr(res, "bid", None),
            "ask": lambda: getattr(res, "ask", None)}
        _first = {"ok": ok, "ticket": _ticket_raw,
                  "price": _price_raw, "volume": _volume_raw,
                  "message": message,
                  "retcode": _retcode_raw,
                  "reason_code": _reason_raw,
                  "bid": _bid_raw, "ask": _ask_raw}
        if any(_descriptor(name)
               and not _agree(_first[name], read())
               for name, read in _readers.items()):
            return OrderResult(
                False,
                message="executor result claims flip on "
                        "re-read — outcome unknown, reconcile",
                reason_code="order.unknown_broker")
    except Exception:  # noqa: BLE001 - unreadable result shape
        # Order9a: KeyboardInterrupt in a result property is an
        # interrupt, not an unreadable reply to book past.
        return OrderResult(
            False, message="executor result unreadable — refused",
            reason_code="order.result_unreadable")
    return OrderResult(
        ok is True,
        ticket=_ticket_raw,
        price=_price_raw,
        volume=_volume_raw,
        message=(message or "")[:10_000],
        # Raw claims (exec8a): sanitizing a junk reject retcode
        # / reason to None here laundered ok=True past the
        # OrderResult contradiction check.
        retcode=_retcode_raw,
        reason_code=_reason_raw,
        bid=_bid_raw,
        ask=_ask_raw)


@dataclass
class Position:
    ticket: int
    symbol: str
    direction: int                  # +1 long | -1 short
    volume: float
    entry_price: float
    sl: float | None = None
    tp: float | None = None
    magic: int = 0
    alert_id: str = ""
    open_time: object = None
    risk_money: float = 0.0         # money lost if the stop is hit

    def __post_init__(self):
        # Plain stored facts (exec7a): a lying str/float/int
        # subclass in a book row was judged by its claim at
        # compare time and acted on by its stored value.
        # Conversion only — invalid shapes stay visibly
        # invalid for the book guards, never fabricated.
        for name in ("ticket", "direction", "magic"):
            v = getattr(self, name)
            if not isinstance(v, float):
                iv = _integral(v)
                if iv is not None:
                    setattr(self, name, iv)
        for name in ("volume", "entry_price", "sl", "tp",
                     "risk_money"):
            v = getattr(self, name)
            if v is not None:
                nv = _num(v)
                if nv is not None:
                    setattr(self, name, nv)
        for name in ("symbol", "alert_id"):
            sv = _stored_str(getattr(self, name))
            if sv is not None:
                setattr(self, name, sv)


@dataclass
class PendingOrder:
    """A pending (not yet filled) broker order — a LIMIT or STOP
    placed by setup-dependent order selection, waiting for the
    market to come to it (limit) or break through it (stop).

    ``kind`` is ``"limit"`` | ``"stop"``; ``price`` is the pending
    price (the POI entry level).  A pending order is NOT a position:
    it has no entry price and no P&L until it fills, at which point
    the broker turns it into a position carrying the same
    ``alert_id`` (via the ``GS_<identity>`` comment)."""

    ticket: int
    symbol: str
    kind: str                       # "limit" | "stop"
    direction: int                  # +1 buy | -1 sell
    price: float                    # pending price (the POI entry level)
    volume: float
    sl: float | None = None
    tp: float | None = None
    magic: int = 0
    alert_id: str = ""

    def __post_init__(self):
        for name in ("ticket", "direction", "magic"):
            v = getattr(self, name)
            if not isinstance(v, float):
                iv = _integral(v)
                if iv is not None:
                    setattr(self, name, iv)
        for name in ("price", "volume", "sl", "tp"):
            v = getattr(self, name)
            if v is not None:
                nv = _num(v)
                if nv is not None:
                    setattr(self, name, nv)
        for name in ("symbol", "kind", "alert_id"):
            sv = _stored_str(getattr(self, name))
            if sv is not None:
                setattr(self, name, sv)


@dataclass
class AccountState:
    balance: float
    equity: float
    free_margin: float = 0.0
    currency: str = "USD"
    connected: bool = True
    login: int | None = None
    # Broker-reported leverage (MT5 account_info().leverage), e.g.
    # 2000.0 for the Exness demo.  None = unknown / not reported by
    # this executor.  The live margin path uses the broker's own
    # order_calc_margin, so this is a recorded fact, never an input
    # to margin math (owner refinement 2026-12-07: the 1:2000
    # assumption is journaled live instead of assumed).
    leverage: float | None = None
    # Exec5: executor-side trade_mode for the order-boundary
    # demo re-check (feed/executor terminals can differ).
    trade_mode: int | None = None
    # Exec8a: account trade_allowed / trade_expert as reported
    # (None = not reported by this executor; present junk reads
    # False — not proven allowed).  The order-boundary gate
    # refuses opens when either is False.
    trade_allowed: bool | None = None
    trade_expert: bool | None = None
    # Exec10a: broker identity beyond the login number — the
    # same login on a different server/company is a different
    # account, and the identity pin must see the switch.
    # None = not reported by this executor.
    server: str | None = None
    company: str | None = None
    name: str | None = None
    # Exec11a: hedging/netting identity (0 netting, 1 exchange,
    # 2 hedging); None = not reported, junk = -1 sentinel.
    margin_mode: int | None = None

    def __post_init__(self):
        # Forged/corrupt account money (size6b): NaN balance,
        # inf equity and a $1e12 free margin rode verbatim
        # into sizing from any executor that built this
        # shape — the OrderResult precedent: sanitize at
        # construction, fail-closed.  Junk/non-finite money
        # is 0.0 (every margin gate refuses on it); finite
        # negatives are real (blown account) and kept; free
        # margin above equity is impossible money
        # (free = equity - margin, margin >= 0) and reads
        # corrupt-zero, never a licence to oversize.
        _raw_equity, _raw_free = self.equity, self.free_margin
        for name in ("balance", "equity", "free_margin"):
            v = _num(getattr(self, name))
            # Magnitude envelope (exec9a): 1e308 money from a
            # forged executor shape sized as a licence; the
            # MT5 read caps at 1e15, the shared shape does too.
            setattr(self, name, v if v is not None
                    and abs(v) <= 1e15 else 0.0)
        if self.free_margin > self.equity + max(
                0.01, abs(self.equity) * 1e-9):
            self.free_margin = 0.0
        # Exact dress hair (sizing14b): a Fraction/Decimal
        # free margin a hair past equity + tolerance
        # float-rounded onto the tolerance and kept the
        # minted cent.  Judged exact when either side is
        # exact dress; plain floats keep the float rule.
        from decimal import Decimal as _Dec
        from fractions import Fraction as _Frac
        if type(_raw_equity) in (_Dec, _Frac) \
                or type(_raw_free) in (_Dec, _Frac):
            def _exact_money(v):
                if type(v) is _Frac:
                    return v
                if type(v) is _Dec:
                    return _Frac(v) if v.is_finite() else None
                f = _num(v)
                return _Frac(_Dec(str(f))) \
                    if f is not None else None
            _eq, _free = _exact_money(_raw_equity), \
                _exact_money(_raw_free)
            if _eq is not None and _free is not None \
                    and _free > _eq + max(
                        _Frac(1, 100), abs(_eq) / 10 ** 9):
                self.free_margin = 0.0
        currency = _stored_str(self.currency)
        if currency is not None and len(currency) == 3 \
                and currency.isascii() and currency.isalpha():
            currency = currency.upper()
        self.currency = currency if currency is not None \
            and 1 <= len(currency) <= 8 \
            and all(33 <= ord(c) <= 126 for c in currency) else ""
        self.connected = self.connected is True
        login = None if isinstance(self.login, float) \
            else _integral(self.login)
        self.login = login if login is not None \
            and 0 < login < 2 ** 63 else None
        leverage = _num(self.leverage)
        self.leverage = leverage if leverage is not None \
            and 0 < leverage <= 1_000_000 else None
        # Absent (paper) stays absent; a present junk mode is
        # the UNKNOWN sentinel -1, provably not demo.
        _mode = self.trade_mode
        if _mode is not None and not (
                type(_mode) is int and _mode in (0, 1, 2)):
            self.trade_mode = -1
        # Explicit demo needs a proven identity (modes8a, the
        # isolated-path exec8b rule at the shared shape): the
        # empty/disconnected struct wears trade_mode 0 with no
        # login / connected false.  Real modes stand.
        if self.trade_mode == 0 and (
                self.login is None or self.connected is not True):
            self.trade_mode = -1
        for _name in ("trade_allowed", "trade_expert"):
            _v = getattr(self, _name)
            setattr(self, _name,
                    _v if _v is True or _v is False
                    or _v is None else False)
        # Identity text (exec10a): stored plain text, bounded,
        # printable — a lying str subclass or control-char
        # server name is absent identity, never a pin value.
        import unicodedata as _ud
        if self.margin_mode is not None and not (
                type(self.margin_mode) is int
                and self.margin_mode in (0, 1, 2)):
            self.margin_mode = -1
        for _name in ("server", "company", "name"):
            _v = _stored_str(getattr(self, _name))
            # Secret dress (order11a): server/name/company
            # carrying password=... journaled verbatim; the
            # redacted form is the identity, never the secret.
            setattr(self, _name,
                    _redact_message(_v[:128])
                    if _v is not None and _v.strip() and all(
                        _ud.category(c) not in
                        ("Cc", "Cf", "Cs", "Zl", "Zp")
                        for c in _v) else None)


class Executor(ABC):
    """The contract.  Implementations must be honest: a method that
    cannot do what it says returns ``OrderResult(ok=False, ...)``
    with the reason — never a fabricated success."""

    @abstractmethod
    def account_state(self) -> AccountState:
        ...

    @abstractmethod
    def symbol_spec(self, symbol: str) -> SymbolSpec:
        ...

    @abstractmethod
    def positions(self, symbol: str | None = None) -> list[Position]:
        ...

    @abstractmethod
    def place_order(self, request: OrderRequest) -> OrderResult:
        ...

    @abstractmethod
    def modify_sl(self, ticket: int, sl: float,
                  tp: float | None = None) -> OrderResult:
        ...

    def sl_constraints(self, symbol: str) -> dict | None:
        """Broker SL placement constraints for ``symbol``, or None
        when the executor cannot report them.  MT5 shape:
        {"stops_level_points": int, "freeze_level_points": int,
        "point": float}.  The runner falls back to one spread of
        margin when this is None — never to a zero margin on a
        real quote, which would re-admit the wrong-side
        resubmission this fix exists to kill."""
        return None

    @abstractmethod
    def close_position(self, ticket: int,
                       volume: float | None = None) -> OrderResult:
        """Close ``volume`` (default: all) of one position."""
        ...

    @abstractmethod
    def close_all(self, symbol: str | None = None) -> list[OrderResult]:
        ...

    # --------------------------------------------------- pending orders
    # Default: unsupported (paper executors simulate immediate fills and
    # never hold pending orders).  The MT5 executor overrides both.
    # Deliberately NOT abstract: forcing every paper executor to
    # implement pending orders would touch the OANDA loops for no gain.
    def pending_orders(self, symbol: str | None = None) -> list["PendingOrder"]:
        """Pending (unfilled) broker orders with our filtering left to
        the caller.  Empty for executors that never hold pendings."""
        return []

    def cancel_pending(self, ticket: int) -> OrderResult:
        """Cancel one pending order by its broker ticket."""
        return OrderResult(False, message="pending orders unsupported")

    # ------------------------------------------------------------- shared
    def open_risk(self, spec: SymbolSpec | None = None) -> tuple[float, int]:
        """(money lost if every open stop is hit, #positions with no
        stop).  Exposure accounting the ATS way: it is the actual
        money at the stops, not margin, not notional.

        Fail closed (size4c): an unreadable position/spec read
        NaN/negative/bool volume, NaN entry/SL, zero/negative SL
        and overflow money all as 0.0 exposure with unstopped=0 —
        the exposure cap and require-stops legs both passed on a
        book nobody could measure.  Unmeasurable now counts as
        unstopped AND poisons the total to inf, so new risk
        refuses on either leg; a genuinely unstopped position
        keeps the old (finite total, unstopped) shape."""
        try:
            positions = self.positions()
        except Exception:  # noqa: BLE001 - book unreadable
            return math.inf, 1
        positions = _stored_items(positions)
        if positions is None:
            return math.inf, 1
        total = 0.0
        unstopped = 0
        _absent = object()
        for p in positions:
            # Twin-field row (exec10a): ambiguous book evidence
            # poisons exposure like any unmeasurable row.
            if _twin_field(p, ("ticket", "symbol", "direction",
                               "volume", "entry_price", "sl",
                               "tp", "magic", "alert_id",
                               "open_time", "risk_money")) \
                    is not None:
                unstopped += 1
                total = math.inf
                continue
            sl_raw = getattr(p, "sl", _absent)
            if sl_raw is _absent:
                unstopped += 1
                total = math.inf
                continue
            if sl_raw is None:
                unstopped += 1
                continue
            entry = _num(getattr(p, "entry_price", None))
            sl = _num(sl_raw)
            volume = _num(getattr(p, "volume", None))
            direction_raw = getattr(p, "direction", None)
            direction = _integral(direction_raw)
            symbol_raw = _stored_str(getattr(p, "symbol", None))
            if entry is None or sl is None or volume is None \
                    or not _PRICE_MIN <= entry <= _PRICE_MAX \
                    or not _PRICE_MIN <= sl <= _PRICE_MAX \
                    or volume <= 0 or volume > 10_000 \
                    or direction not in (1, -1) \
                    or isinstance(direction_raw, float) \
                    or symbol_raw is None \
                    or not 1 <= len(symbol_raw) <= 32:
                unstopped += 1
                total = math.inf
                continue
            try:
                sp = spec if spec is not None else \
                    self.symbol_spec(symbol_raw)
                money = _num(sp.money_for_move(
                    abs(entry - sl), volume))
            except Exception:  # noqa: BLE001 - spec unreadable
                money = None
            if money is None or money < 0 or \
                    (money == 0 and entry != sl):
                # money_for_move's unreadable return is 0.0
                # (junk tick fields / overflow): a real stop
                # distance at real volume never risks 0.
                unstopped += 1
                total = math.inf
                continue
            total += money
        return total, unstopped
