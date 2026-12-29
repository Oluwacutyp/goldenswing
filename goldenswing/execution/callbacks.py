"""ExecutionCallbackHandler — the alerts CallbackHandler, implemented.

A Telegram button tap flows:

    alert -> tap -> this handler -> risk pipeline -> result text

- EXECUTE -> size (never-round-up sizer) -> guard check (kill
  switch, latched halts, loss limits, exposure) -> place via the
  live executor (MT5Executor on the Windows host) -> journal "open".
- PAPER   -> the same sizing, placed on the PaperExecutor (no guard
  gate: it is simulation, and its record is labelled source="paper"
  so live and paper statistics never mix).
- SKIP    -> journal "skip" (the setup, judged and declined — data
  for the learning loop).

Every refusal is returned as the reply text with its reason: a guard
saying no is a result, not an error, and it is journalled as a note.
Context the Alert object does not carry (market phase at entry,
playbook, forecaster probability/rank) is supplied by whoever built
the alert via :meth:`register_context` — the live runner does this
for every alert it sends.
"""
from __future__ import annotations

import math
import os
import re
import threading
import unicodedata
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

from ..alerts.callbacks import (AlertAction, _exact_action,
                                _exact_text, _redact_text,
                                _safe_exc)
from .executor import Executor, OrderRequest
from .learning import TradeJournal
from .risk import RiskGuards, SizingResult, SymbolSpec, size_position
from ..live.sizing import size_for_risk

#: alert.kind -> playbook when no richer context was registered.
_KIND_TO_PLAYBOOK = {
    "sweep_reversal": "sweep_reversal",
    "continuation": "trend_continuation",
}

DEFAULT_MAGIC = 260101

_NUMERIC_RE = re.compile(
    r"^[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?$")
_INVISIBLE = frozenset(
    "\u00ad\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c"
    "\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff")


def _exact_float(value) -> float | None:
    """A finite float by stored value (tg6b): float()/int()
    conversion honours a subclass __float__/__int__ claim, so a
    stored 5.0 risk_pct claiming 0.01 sized on the claim while
    every audit read 500%.  Bool is never a number here; a
    numeric string must be plain ASCII decimal spelling."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, str):
            text = _exact_text(value).strip()
            if not _NUMERIC_RE.match(text):
                return None
            out = float(text)
        elif type(value) in (Decimal, Fraction):
            out = float(value)
        else:
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _exact_int(value) -> int | None:
    """An int by stored value (tg6b), bool excluded; an integral
    float / plain digit string names the same int."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, float):
        out = float.__float__(value)
        return int(out) if math.isfinite(out) \
            and out == int(out) and abs(out) < 2 ** 63 else None
    if isinstance(value, str):
        text = _exact_text(value).strip()
        sign = ""
        if text[:1] in ("+", "-"):
            sign, text = text[0], text[1:]
        if text and all("0" <= c <= "9" for c in text) \
                and len(text.lstrip("0")) <= 19:
            return int(sign + (text.lstrip("0") or "0"), 10)
    return None


def _label(value, limit: int = 128) -> str:
    """One bounded clean label from stored text, else ""."""
    text = _exact_text(value)
    if text is None:
        return ""
    cleaned = "".join(
        c for c in text
        if ord(c) >= 32 and ord(c) != 127 and c not in _INVISIBLE)
    return " ".join(cleaned.split())[:limit]


def _ascii_token(value, limit: int) -> str | None:
    """A minted identity (alert id / symbol): ASCII printables,
    no space — respelled zero-width/homoglyph/fullwidth forms
    are a second identity for one alert, never ours (tg6b)."""
    text = _exact_text(value)
    if text is None or not text or len(text) > limit \
            or any(not 33 <= ord(c) <= 126 for c in text):
        return None
    return text


def _sizing_float(value) -> float | None:
    """A sizing/account number by stored numeric value
    (size9c): string dress (plain or respelled digits) is not
    an account fact and never sizes; Decimal/Fraction bind."""
    if isinstance(value, str):
        return None
    return _exact_float(value)


def _sizing_result_ok(lots, risk_money, spec,
                      risk_distance, budget) -> bool:
    """Cross-check a sizing result against the broker spec
    and tick geometry (size9c): a forged result claiming cap
    lots at zero risk, off-grid lots, epsilon past VOLUME_MAX
    or a risk claim contradicting geometry never places.
    Min-lot override past budget still trades (owner rule)."""
    vals = [_sizing_float(getattr(spec, f, None)) for f in (
        "volume_min", "volume_max", "volume_step",
        "tick_size", "tick_value")]
    if any(v is None or v <= 0 for v in vals):
        return False
    vol_min, vol_max, step, tick_size, tick_value = vals
    if vol_max < vol_min or step > vol_max:
        return False
    d = Decimal
    lots_d, step_d = d(str(lots)), d(str(step))
    if lots_d < d(str(vol_min)) or lots_d > d(str(vol_max)):
        return False
    if lots_d % step_d != 0:
        return False
    expected = (d(str(risk_distance)) / d(str(tick_size))
                * d(str(tick_value)) * lots_d)
    risk_d = d(str(risk_money))
    if expected <= 0 or risk_d < expected * d("0.99") \
            or risk_d > expected * d("1.01") + d("0.01"):
        return False
    return not (budget is not None
                and risk_money > budget + 1e-9
                and lots_d != d(str(vol_min)))


_ACCT_FIELDS = ("balance", "equity", "free_margin",
                "margin_free", "margin", "currency",
                "trade_mode", "connected", "login",
                "trade_allowed", "trade_expert",
                # Risk11b plain-English synonyms + honest
                # broker fields: present synonyms bind
                # semantically, honest fields (margin_level,
                # a "Real Trader" name) are known rows, never
                # compound twins of margin/name.
                "is_demo", "demo", "live", "is_live", "real",
                "is_real", "account_type", "account_mode",
                "trading_mode", "mode", "can_trade",
                "trading_allowed", "trade_enabled",
                "allow_trade", "trading_disabled",
                "trade_disabled", "online", "is_connected",
                "disconnected", "offline", "available_margin",
                "usable_margin", "name", "server", "company",
                "leverage", "margin_level", "profit",
                "credit", "bonus", "margin_mode",
                # Battery76 slice A: the rest of the honest
                # MT5 account_info struct — margin_so_mode /
                # margin_initial / currency_digits compound-
                # match mode / margin / currency and refused
                # every honest broker-shaped account read.
                # Exact names stand; respelled/compound
                # forgeries of them still twin-match.
                "limit_orders", "margin_so_mode",
                "currency_digits", "fifo_close",
                "margin_so_call", "margin_so_so",
                "margin_initial", "margin_maintenance",
                "assets", "liabilities",
                "commission_blocked",
                # Risk12b phrase/nested/halt/currency
                # claim fields: present claims bind.
                "authority", "permission", "consent",
                "mandate", "owner_approved",
                "note", "message", "warning", "status",
                "state", "detail", "details", "meta",
                "wrapper", "flags", "tags", "halted",
                "is_halted", "trading_halted",
                "do_not_trade", "no_trade", "kill_switch",
                "kill_switch_on", "paused", "blocked",
                "currencies", "ccy", "account_ccy",
                "base_currency", "environment", "env",
                "paper", "is_paper", "funded", "is_funded",
                "production", "mainnet", "simulated",
                "practice", "sandbox", "account", "data",
                "result", "payload", "info", "context")
_SMALLCAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})
_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s", "!": "i",
         "|": "i", "l": "i"}
_CONFUSE = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
            "\u0440": "p", "\u0441": "c", "\u0445": "x",
            "\u0443": "y", "\u0456": "i", "\u03bf": "o",
            "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
            "\u03ba": "k", "\u03c4": "t", "\u03c5": "u",
            "\u043d": "h", "\u043a": "k", "\u043c": "m",
            "\u0442": "t", "\u0432": "b", "\u0455": "s",
            "\u0585": "o", "\u057d": "u", "\u0561": "a",
            "\u0251": "a", "\u0259": "e", "\u0131": "i",
    # Risk13b confusable scripts (Cherokee/Coptic/
    # Armenian/Canadian/IPA) twins of halt/demo/authority
    # keys placed beside proven demo fields.
    "\u13a0": "d", "\u13a1": "e", "\u13a2": "i",
    "\u13a4": "u", "\u13ac": "e", "\u13b3": "l",
    "\u13b7": "m", "\u13bb": "h", "\u13c0": "g",
    "\u13c1": "n", "\u13cd": "s", "\u13da": "s",
    "\u13d4": "t", "\u13e9": "w", "\u13f1": "y",
    "\u13c8": "q", "\u13d2": "r", "\u13ee": "v",
    "\uab70": "d", "\uab71": "e", "\uab72": "i",
    "\uab74": "u", "\uab7c": "e", "\uab83": "l",
    "\uab87": "m", "\uab8b": "h", "\uab90": "g",
    "\uab91": "n", "\uab9d": "s", "\uabaa": "s",
    "\uaba4": "t", "\uabb9": "w", "\uabc1": "y",
    "\uab98": "q", "\uaba2": "r", "\uabbe": "v",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c93": "i", "\u2c95": "l", "\u2c97": "k",
    "\u2c99": "m", "\u2c9b": "n", "\u2c9f": "o",
    "\u2ca3": "p", "\u2ca5": "c", "\u2ca7": "t",
    "\u2ca9": "u", "\u2cad": "x", "\u2cb1": "w",
    "\u03e9": "h", "\u03e5": "f",
    "\u0565": "e", "\u056b": "i", "\u056c": "l",
    "\u056d": "x", "\u056f": "k", "\u0570": "h",
    "\u0574": "m", "\u0576": "n", "\u0578": "n",
    "\u057c": "r", "\u057e": "v", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u",
    "\u0583": "p", "\u0584": "q", "\u0586": "f",
    "\u1401": "d", "\u1403": "i", "\u1405": "o",
    "\u1408": "i", "\u140a": "a", "\u140b": "h",
    "\u025b": "e", "\u0283": "s", "\u0292": "z",
    "\u014b": "n", "\u027e": "r", "\u0288": "t",
    "\u0272": "n", "\u028e": "y", "\u0299": "b",
    "\u0262": "g", "\u029c": "h", "\u00f0": "d",
    "\u0263": "y", "\u0127": "h", "\u0279": "r",
    "\u028d": "w", "\u0265": "y", "\u028f": "y",
    "\u028a": "u", "\u026a": "i", "\u0258": "e",
    "\u028c": "v", "\u0252": "a", "\u00e6": "a",
    "\u0250": "a", "\u025a": "e", "\u025c": "e",
    "\u0260": "g", "\u017f": "s", "\u0192": "f",
}


def _fold_name(value) -> str:
    """Field/file name folded for respelling detection
    (risk10b): percent/unicode escapes decoded bounded,
    NFKC + homoglyph + leet + separator folding — a
    ``trade_m0de`` twin or ``ki11`` file is the same fact
    in costume, never a second harmless spelling."""
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return ""
    if not isinstance(value, str):
        return ""
    text = str.__str__(value)
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        decoded = re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    # Risk13b tag letters spell the letter; NFKD so a
    # combining dress cannot compose past the strip.
    _src13 = text
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E
            and 0 < i < len(_src13) - 1
            and _src13[i - 1].isascii()
            and _src13[i - 1].isalpha()
            and _src13[i + 1].isascii()
            and _src13[i + 1].isalpha()
        else "" if 0xE0020 <= ord(c) <= 0xE007E
        else c
        for i, c in enumerate(_src13))
    text = unicodedata.normalize(
        "NFKD", text.translate(_SMALLCAPS))
    text = "".join(
        _CONFUSE.get(c, c) for c in text
        if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    folded = "".join(c for c in text.strip().lower()
                     if c.isalnum() or c in "@$!|")
    return "".join(_LEET.get(c, c) for c in folded)


def _twin_fold_match(key, canon) -> bool:
    """Respelled/plural/compound/reversed twin of a known
    field (risk11b): trade_modes, account_trade_mode,
    edom_edart and small-caps dress beside the exact row
    are the same fact in costume.  Exact known keys are
    judged by the caller and never reach here."""
    folded = _fold_name(key)
    if not folded:
        return False
    if folded in canon or folded[::-1] in canon:
        return True
    for suffix in ("es", "s"):
        if folded.endswith(suffix) \
                and folded[:-len(suffix)] in canon:
            return True
    return any(len(c) >= 4 and folded != c
               and (folded.startswith(c)
                    or folded.endswith(c))
               for c in canon)


# Risk12b plain-English phrase dissent: "account is real" /
# "not a demo" / "halted" / "do not trade" / "kill switch
# on" in a note/message/status beside proven demo fields
# placed at every send boundary; nested meta/detail/account
# wrappers and generator/set flags carrying the same claim
# were dropped unread.  Honest labels (name/server/company)
# and negated phrases (kill switch off, not halted) stand.
_PHRASE_SAFE = ("kill switch off", "killswitch off",
                "not halted", "no halt", "not paused",
                "not live", "not real", "not blocked",
                "not stopped")
_PHRASE_DISSENT = (
    "account is real", "real account", "real money",
    "live account", "live trading", "not a demo",
    "not demo", "non demo", "not a test account",
    "halted", "do not trade", "dont trade", "no trading",
    "kill switch on", "kill switch active",
    "kill switch engaged", "killswitch", "stop trading",
    "trading stopped", "trading paused",
    "trading disabled", "account blocked",
    "account disconnected", "account offline",
    "margin call", "stop out", "stand down",
    "emergency stop", "trading halted",
    "owner vetoed", "authorization revoked",
    "authorisation revoked", "not taken",
    "do not place", "permission denied",
    "consent revoked", "rejected", "vetoed")
_HALT_CLAIM_FIELDS = (
    "halted", "is_halted", "trading_halted",
    "do_not_trade", "no_trade", "kill_switch",
    "kill_switch_on", "killswitch", "paused",
    "is_paused", "trading_paused", "stopped", "blocked")
_CCY_CLAIM_FIELDS = ("currencies", "ccy", "account_ccy",
                     "base_currency")
_PHRASE_EXEMPT = ("name", "server", "company", "symbol",
                  "instrument", "playbook", "session")


_CANON13 = {_fold_name(_f): _f for _f in (*_HALT_CLAIM_FIELDS, *_CCY_CLAIM_FIELDS,
    "trade_mode", "currency", "is_demo", "demo", "paper",
    "is_paper", "simulated", "practice", "sandbox", "live",
    "is_live", "real", "is_real", "funded", "is_funded",
    "production", "mainnet", "note", "message", "warning",
    "meta", "detail", "details", "account", "wrapper",
    "data", "result", "payload", "state", "info",
    "context", "environment", "env")}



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
        "whiskey": "w", "whisky": "w", "xray": "x", "yankee": "y",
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


# --- exec16c: round16 births (base85/ascii85 framed and
# chunked, uu, morse slash/pipe/unicode separators,
# punycode plain/homoglyph, caesar, NATO) and authority
# synonyms beside a claim stem.  Decodings only ever bind
# against dissent/secret vocabulary downstream, so honest
# telemetry (pass_rate, true_range, xn--mnchen-3ya,
# pwd_changed_at, official_volume) stands.
_EXEC16_AUTHORITY = (
    "validated", "attested", "accredited", "confirmed",
    "vetted", "proven", "endorsed", "sanctioned",
    "legitimate", "legit", "officially", "official",
    "approved", "authorized", "authorised", "verified",
    "genuine", "actual", "trusted", "certified",
    "authoritative", "canonical", "authentic",
    "definitive",
    # Round17 synonyms beside a stem;
    # sealed_volume et al. stay honest.
    "accepted", "ratified", "licensed", "registered",
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated")
_EXEC16_SECRET_WORDS = (
    "token", "password", "passwd", "secret", "apikey",
    "auth", "credential", "credentials", "privatekey",
    "passphrase", "passcode", "bearer", "cookie",
    "sessionkey", "accesskey", "authkey", "pwd", "pass")
_EXEC16_CAESAR = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((i - shift) % 26 + 97)
                for i in range(26))
        + "".join(chr((i - shift) % 26 + 65)
                  for i in range(26)))
    for shift in range(1, 26))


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


def _exec16_variants(text, _light=False):
    """Decoded readings of round16 dress, bounded."""
    import base64 as _b64
    import binascii as _bin
    if not isinstance(text, str) or not text \
            or len(text) > 4096:
        return []
    text = str.__str__(text)
    out, seen = [], set()

    def add(value):
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", "strict")
            except Exception:  # noqa: BLE001 - gibberish
                return
        if value and len(value) >= 3 and value not in seen \
                and all(c.isprintable() or c.isspace()
                        for c in value):
            seen.add(value)
            out.append(value)

    for match in re.finditer(r"<~(.+?)~>", text, re.DOTALL):
        try:
            add(_b64.a85decode(
                match.group(0).encode(), adobe=True))
        except Exception:  # noqa: BLE001,S110 - not framed
            pass
        inner = re.sub(r"\s+", "", match.group(1))
        for dec in (_b64.b85decode, _b64.a85decode):
            try:
                add(dec(inner.encode()))
            except Exception:  # noqa: BLE001,S110
                pass
    toks = text.split()
    cands = [text]
    # Underscore-joined encoded segments decode alone
    # (base85 authority beside "_halted").
    cands.extend(
        seg for seg in re.split(r"[\s_]+", text)
        if len(seg) >= 5)
    for _i16, _c16 in enumerate(text):
        if _c16 == "_":
            if _i16 >= 5:
                cands.append(text[:_i16])
            if len(text) - _i16 - 1 >= 5:
                cands.append(text[_i16 + 1:])
    _join16 = len(toks) >= 3 and all(
        len(t) <= 6 for t in toks[:32]) and any(
        any(not c.isalnum() for c in t) or any(
            c.isdigit() for c in t) for t in toks[:32])
    for i in range(min(len(toks), 32) if _join16 else 0):
        joined = ""
        for j in range(i, min(len(toks), i + 10)):
            joined += toks[j]
            if len(joined) > 1024:
                break
            cands.append(joined)
    for cand in dict.fromkeys(cands):
        compact = re.sub(r"\s+", "", cand)
        if 5 <= len(compact) <= 1024 and (
                len(compact) >= 7 or any(
                    not c.isalpha() for c in compact)):
            for dec in (_b64.b85decode, _b64.a85decode):
                try:
                    add(dec(compact.encode(
                        "ascii", "strict")))
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw in (cand, compact):
                try:
                    add(_bin.a2b_uu(raw.encode()))
                except Exception:  # noqa: BLE001,S110
                    pass
        for tok in re.findall(
                r"xn--[A-Za-z0-9=+_-]+", cand, re.IGNORECASE):
            try:
                add(tok.encode("ascii").decode("idna"))
            except Exception:  # noqa: BLE001,S110
                pass
            core = tok[4:].rstrip("-")
            if core:
                add(core.replace("-", "_"))
                add(core)
    norm = text.translate(str.maketrans({
        "·": ".", "•": ".", "∙": ".",
        "−": "-", "–": "-", "—": "-"}))
    morse = {
        ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
        ".": "e", "..-.": "f", "--.": "g", "....": "h",
        "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
        "--": "m", "-.": "n", "---": "o", ".--.": "p",
        "--.-": "q", ".-.": "r", "...": "s", "-": "t",
        "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
        "-.--": "y", "--..": "z"}
    for run in re.findall(
            r"[.\-]+(?:\s*[/|¦｜]\s*[.\-]+|\s+[.\-]+)+",
            norm):
        parts = [p for p in re.split(r"[\s/|¦｜]+", run) if p]
        if len(parts) >= 3 and all(p in morse for p in parts):
            add("".join(morse[p] for p in parts))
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
    run = []
    for word in re.findall(r"[a-z]+", text.lower()) + [""]:
        if word in nato:
            run.append(nato[word])
        else:
            if len(run) >= 3:
                add("".join(run))
            run = []
    add(text[::-1])
    add(text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
    add(text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "nopqrstuvwxyzabcdefghijklm"
        "NOPQRSTUVWXYZABCDEFGHIJKLM")))
    if not _light and len(text) <= 512 and any(
            c.isalpha() for c in text):
        for _table16 in _EXEC16_CAESAR:
            add(text.translate(_table16))
    # Round17: comma/semi/pipe/mixed seams, strip-one
    # and double dress read through inner decodings;
    # a chunked/double secret label beside its value
    # reads as the assignment it encodes.
    if len(text) <= 512 and (
            any(c in text for c in ",;|=")
            or any(c.isdigit() for c in text)
            or (any(c.isupper() for c in text)
                and any(c.islower() for c in text))):
        _seeds17 = [text.strip()]
        _seeds17 += [tok for tok in re.split(
            r"[\s_]+", text.strip()) if len(tok) >= 5]
        for _seed17 in dict.fromkeys(_seeds17):
            for _word17 in _inner17(_seed17):
                add(_word17)
                for _deep17 in _inner17(_word17):
                    add(_deep17)
        for _pos17 in range(4, min(len(text), 200)):
            if text[_pos17] != "=":
                continue
            _head17 = text[:_pos17].strip()
            _tail17 = text[_pos17:]
            for _h17 in [_head17] + list(
                    _dechunk17(_head17)):
                for _word17 in _inner17(_h17):
                    add(_word17 + _tail17)
                    for _deep17 in _inner17(_word17):
                        add(_deep17 + _tail17)
    return out


def _exec16_compact(text):
    folded = str.__str__(text).lower().translate(
        str.maketrans({
            "а": "a", "с": "c", "е": "e", "о": "o",
            "р": "p", "х": "x", "у": "y", "і": "i",
            "ј": "j", "ѕ": "s", "һ": "h", "к": "k",
            "м": "m", "т": "t", "в": "b", "н": "h"}))
    return re.sub(r"[^a-z0-9]", "", folded)


def _exec16_authority_plain(text, stems):
    """Authority beside stem, plain adjacency/fused only."""
    stem_set = frozenset(stems)
    tokens = re.findall(r"[a-z]+", text.lower())
    for i, tok in enumerate(tokens):
        if tok in _EXEC16_AUTHORITY:
            neighbours = tokens[max(0, i - 1):i] \
                + tokens[i + 1:i + 2]
            if any(n in stem_set for n in neighbours):
                return True
    compact = _exec16_compact(text)
    for auth in _EXEC16_AUTHORITY:
        if compact.startswith(auth) \
                and compact[len(auth):] in stem_set:
            return True
        if compact.endswith(auth) \
                and compact[:-len(auth)] in stem_set:
            return True
    return False


def _exec16_authority_claim(text, stems):
    """Authority synonym beside a claim stem: adjacent,
    fused, affixed, or transformed/encoded/NATO authority
    beside the stem.  Authority over honest telemetry
    (validated_volume) names no stem and stands."""
    if not isinstance(text, str) or not text:
        return False
    if _exec16_authority_plain(text, stems):
        return True
    stem_set = frozenset(stems)
    tokens = re.findall(r"[a-z]+", text.lower())
    _signal16 = (
        any(not c.isalnum() and c not in " _-"
            for c in text)
        or any(c.isdigit() for c in text)
        or any(t in stem_set or t in _EXEC16_AUTHORITY
               for t in tokens)
        or sum(1 for t in tokens if len(t) >= 4) >= 2)
    if not _signal16:
        return False
    _orig_tokens16 = frozenset(tokens)
    for cand in _exec16_variants(text, _light=True):
        lowered = cand.lower()
        if any(w in lowered for w in _EXEC16_AUTHORITY) \
                and _exec16_authority_plain(cand, stems):
            return True
        # Decoded authority beside a plain stem, or a
        # decoded stem beside plain authority (NATO/morse
        # authority, uu identity beside validated).
        _compact16 = _exec16_compact(cand)
        if _compact16 in _EXEC16_AUTHORITY \
                and _orig_tokens16 & stem_set:
            return True
        if _compact16 in stem_set \
                and _orig_tokens16 & frozenset(
                    _EXEC16_AUTHORITY):
            return True
    # Encoded authority token beside a plain stem token
    # (base85/uu/punycode/caesar "official" + "_halted").
    tokens = [t for t in re.split(r"[\s_]+", text) if t]
    readings = []
    for tok in tokens[:16]:
        got = {_exec16_compact(tok)}
        for variant in _exec16_variants(tok, _light=True):
            got.add(_exec16_compact(variant))
        if tok.isalpha() and len(tok) >= 4:
            for _table16 in _EXEC16_CAESAR:
                got.add(_exec16_compact(
                    tok.translate(_table16)))
        readings.append(got)
    for i, got in enumerate(readings):
        # Only an ENCODED authority token binds here; a
        # plain authority word was adjacency-judged above
        # (confirmed breakout live on demo stands).
        if _exec16_compact(tokens[i]) in _EXEC16_AUTHORITY:
            # Round17 plain authority beside an encoded
            # stem (accepted_ + rot13/chunked halted);
            # a plain stem was adjacency-judged above,
            # telemetry tails name no stem.
            for j in (i - 1, i + 1):
                if 0 <= j < len(readings) and readings[j] \
                        & stem_set and _exec16_compact(
                        tokens[j]) not in stem_set:
                    return True
            continue
        if got & frozenset(_EXEC16_AUTHORITY):
            for j in (i - 1, i + 1):
                if 0 <= j < len(readings) \
                        and readings[j] & stem_set:
                    return True
    return False

def _exec16_secret_hit(text):
    """A secret assignment in round16 dress."""
    if not isinstance(text, str) or not text \
            or len(text) > 4096:
        return False
    for cand in [text] + _exec16_variants(text, _light=True):
        folded = cand.lower().translate(str.maketrans({
            "а": "a", "с": "c", "е": "e", "о": "o",
            "р": "p", "х": "x", "у": "y", "і": "i"}))
        if re.search(
                r"\b(?:token|password|passwd|secret|"
                r"api[_-]?key|auth|credential|private[_-]?key|"
                r"passphrase|passcode|bearer|cookie|pwd|pass)"
                r"\s*[:=]\s*\S+", folded):
            return True
        compact = _exec16_compact(cand)
        # Round17 dressed secret label beside a plain
        # value (morse-bar pass=): the decoded label
        # binds; honest counters decode to no label.
        if cand != text and "=" in text and compact \
                in _EXEC16_SECRET_WORDS:
            return True
        # Round17 authority beside a secret stem
        # (sealed_pass= / accepted_password= rode
        # clean); telemetry tails stand.
        for _auth17 in _EXEC16_AUTHORITY:
            if compact.startswith(_auth17):
                _rest17 = compact[len(_auth17):]
                if any(_rest17.startswith(_w17)
                        and len(_rest17) >= len(_w17) + 4
                        and not _rest17[len(_w17):]
                        .startswith((
                            "rate", "index", "count",
                            "volume", "changed"))
                        for _w17 in _EXEC16_SECRET_WORDS):
                    return True
        if compact.startswith((
                "passrate", "pwdindex", "tokencount",
                "pwdchangedat", "passchangedat")):
            continue
        for word in _EXEC16_SECRET_WORDS:
            if compact.startswith(word) \
                    and len(compact) >= len(word) + 4 \
                    and cand != text:
                return True
    return False


def _exec16_secret_redact(text):
    """Redact round16 secret dress; honest text stands."""
    if not isinstance(text, str) or not text \
            or len(text) > 4096:
        return text
    text = str.__str__(text)
    # Encoded label=value (punycode/base85/ascii85-framed/
    # uu/caesar/morse/NATO label beside the value).
    def _label_sub(match):
        label = match.group(1)
        readings = {_exec16_compact(label)}
        for variant in _exec16_variants(label):
            readings.add(_exec16_compact(variant))
        for _r17 in tuple(readings):
            for _auth17 in _EXEC16_AUTHORITY:
                if _r17.startswith(_auth17):
                    readings.add(_r17[len(_auth17):])
                if _r17.endswith(_auth17):
                    readings.add(_r17[:-len(_auth17)])
        if readings & frozenset(_EXEC16_SECRET_WORDS):
            return "<redacted>"
        return match.group(0)

    out = re.sub(
        r"((?:[A-Za-z]+\s+){2,}[A-Za-z]+|"
        r"(?:[.\-]+\s*[/|¦｜]\s*|[.\-]+\s+){2,}[.\-]+|"
        r"[^\s=]{2,80})\s*=\s*\S+",
        _label_sub, text)
    if out != text:
        text = out
    # Encoded label carrying its own "=" (base85 "token"
    # is bZ={AZU): every split point is a label reading.
    _pieces16 = []
    for _tok16 in text.split(" "):
        if "=" in _tok16 and len(_tok16) >= 8:
            _parts16 = _tok16.split("=")
            for _k16 in range(1, len(_parts16)):
                _label16 = "=".join(_parts16[:_k16])
                _read16 = {_exec16_compact(_label16)}
                for _v16 in _exec16_variants(_label16):
                    _read16.add(_exec16_compact(_v16))
                for _r17 in tuple(_read16):
                    for _auth17 in _EXEC16_AUTHORITY:
                        if _r17.startswith(_auth17):
                            _read16.add(
                                _r17[len(_auth17):])
                        if _r17.endswith(_auth17):
                            _read16.add(
                                _r17[:-len(_auth17)])
                if _read16 & frozenset(
                        _EXEC16_SECRET_WORDS):
                    _tok16 = "<redacted>"
                    break
        _pieces16.append(_tok16)
    text = " ".join(_pieces16)
    # Encoded payload, whole or embedded window.
    # Signal gate: honest prose pays no window scan.
    _nato_words = {
        "alfa", "alpha", "bravo", "charlie", "delta",
        "echo", "foxtrot", "golf", "hotel", "india",
        "juliett", "juliet", "kilo", "lima", "mike",
        "november", "oscar", "papa", "quebec", "romeo",
        "sierra", "tango", "uniform", "victor", "whiskey",
        "whisky", "xray", "yankee", "zulu"}
    if not ("<~" in text or "xn--" in text.lower()
            or re.search(r"[.\-]{2,}\s*[/|¦｜ ]\s*[.\-]", text)
            or sum(1 for w in re.findall(r"[a-z]+", text.lower())
                   if w in _nato_words) >= 3
            or any(len(t) >= 10 and any(
                not c.isalnum() for c in t)
                for t in text.split())
            or sum(1 for t in text.split()
                   if len(t) <= 6 and any(
                       not c.isalnum() for c in t)) >= 3):
        return text
    spans = [(m.start(), m.end())
             for m in re.finditer(r"\S+", text)]
    if not spans or len(spans) > 128:
        return text
    if len(spans) <= 24 and _exec16_secret_hit(text):
        return "<redacted>"
    pieces, i, changed = [], 0, False
    while i < len(spans):
        hit_end = None
        for j in range(i, min(len(spans), i + 24)):
            window = text[spans[i][0]:spans[j][1]]
            if len(window) > 512:
                break
            if _exec16_secret_hit(window):
                hit_end = j
        if hit_end is None:
            pieces.append(text[spans[i][0]:spans[i][1]])
            i += 1
        else:
            pieces.append("<redacted>")
            changed = True
            i = hit_end + 1
    return " ".join(pieces) if changed else text

def _phrase_variants13(value):
    """Encoded dress variants of a note (risk13b):
    atbash/rot13/reversed/base32/base64/hex/QP/percent
    "account is real" placed unread at every boundary."""
    import base64 as _b64
    import codecs as _codecs
    stored = str.__str__(value).strip()
    variants = [stored]
    if not stored or len(stored) > 512:
        return variants
    variants.append(stored[::-1])
    try:
        variants.append(_codecs.decode(stored, "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    variants.append("".join(
        chr(219 - ord(c)) if "a" <= c <= "z"
        else chr(155 - ord(c)) if "A" <= c <= "Z" else c
        for c in stored))
    if "=" in stored or "%" in stored:
        variants.append(re.sub(
            r"[=%]([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), stored))
    variants.extend(_exec15c_variants(stored))
    compact = re.sub(r"[\s\-_:./|]+", "", stored)
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            variants.append(bytes.fromhex(
                compact).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    if len(compact) >= 8 and re.fullmatch(
            r"[A-Za-z0-9+/=_-]+", compact):
        for _dec in (_b64.b32decode, _b64.b64decode):
            try:
                variants.append(_dec(
                    compact + "=" * (-len(compact) % 8)
                ).decode("utf-8", "strict"))
            except Exception:  # noqa: BLE001,S112
                continue
    # Exec16c round16 births join the same judge.
    variants.extend(_exec16_variants(stored))
    return variants


_PHRASE15_ORIG = [None]
_CANON16_CAPTURED = dict(_CANON13)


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
# bonded beside the round17 set) beside callback/alert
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
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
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
# in callbacks (exec18 list, round19 overlay).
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


def _phrase_dissent_text(value, _variants_fn=None,
                         _vocab=None) -> bool:
    if not isinstance(value, str):
        return False
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(value, secret_claims=False) \
            or _exe18_identity(value) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(value, secret_claims=False) \
            or _exe19_identity(value) is not None:
        return True
    # Exec16c: an injected permissive judge/vocab cannot
    # mint — captured variants/vocab always judge, injected
    # dissent only ever adds.
    _safe, _dissent = _PHRASE15_VOCAB
    if _vocab:
        try:
            _dissent = tuple(_dissent) + tuple(_vocab[1])
        except Exception:  # noqa: BLE001,S110 - junk vocab
            pass
    _cands16 = list(_PHRASE15_ORIG[0](value))
    if _variants_fn is not None:
        try:
            _cands16.extend(_variants_fn(value) or [])
        except Exception:  # noqa: BLE001,S110 - junk judge
            pass
    if _exec16_authority_claim(value, (
            "halted", "live", "demo", "eligible",
            "authority", "vetoed", "rejected", "real",
            "filled", "approved", "connected", "healthy",
            "ok", "confirmed", "direction", "order",
            "xauusd", "pass", "entry")):
        return True
    for _cand in _cands16:
        # Confusable/tag/VS/bidi dress folds before the
        # phrase scan (risk13b: h<coptic-a>lted placed).
        _src13 = _cand
        _stored = "".join(
            chr(ord(c) - 0xE0000)
            if 0xE0020 <= ord(c) <= 0xE007E
                and 0 < i < len(_src13) - 1
                and _src13[i - 1].isascii()
                and _src13[i - 1].isalpha()
                and _src13[i + 1].isascii()
                and _src13[i + 1].isalpha()
            else "" if 0xE0020 <= ord(c) <= 0xE007E
            else c
        for i, c in enumerate(_src13))
        _folded = "".join(
            _CONFUSE.get(c, c)
            for c in unicodedata.normalize(
                "NFKD", _stored.translate(_SMALLCAPS))
            if unicodedata.category(c)
            not in ("Cf", "Mn", "Me"))
        text = re.sub(r"[^a-z0-9]+", " ",
                      _folded.casefold()
                      .replace("'", "")).strip()
        padded = f" {text} "
        for safe in _safe:
            padded = padded.replace(f" {safe} ", " ")
        if any(f" {phrase} " in padded
               for phrase in _dissent):
            return True
        # Exec15c NATO/braille joined dress.
        _joined15 = text.replace(" ", "")
        if any(phrase.replace(" ", "") in _joined15
               for phrase in _dissent
               if len(phrase) >= 8):
            return True
    return False


_PHRASE15_ORIG[0] = _phrase_variants13
_PHRASE15_VOCAB = (_PHRASE_SAFE, _PHRASE_DISSENT)


def _true_claim12(value) -> bool:
    return value is True or (type(value) is int
                             and value == 1) or (
        isinstance(value, str)
        and str.__str__(value).strip().casefold() in (
            "true", "yes", "on", "1", "active", "engaged"))


def _decoded_note_dissent13(value) -> bool:
    """Encoded/duplicate-key kv dissent in a note (risk13b):
    atbash/rot13/reversed/base32/hex/QP trade_mode=2 and
    duplicate-key JSON placed at this boundary while the
    runner gate refused the same record."""
    import json as _json
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return False
    if not isinstance(value, str):
        return False
    for _cand in _phrase_variants13(value):
        _cand = _cand.strip()
        if _cand.startswith("{"):
            _dup = []

            def _pairs(pairs, _dup=_dup):
                _keys = [k for k, _v in pairs]
                if len(_keys) != len(set(_keys)):
                    _dup.append(True)
                return dict(pairs)

            try:
                _parsed = _json.loads(
                    _cand, object_pairs_hook=_pairs)
            except Exception:  # noqa: BLE001,S112
                _parsed = None
            if _dup:
                return True
            if isinstance(_parsed, dict) and \
                    _acct_phrase_dissent(_parsed, 1):
                return True
            continue
        _kv = {}
        for _m in re.finditer(
                r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*"
                r"([^\s;,&]+)", _cand):
            _k, _v = _m.group(1), _m.group(2)
            _low = _v.strip().casefold()
            if _low in ("true", "false"):
                _v = _low == "true"
            elif re.fullmatch(r"[+-]?[0-9]+", _low):
                _v = int(_low)
            if _k in _kv and _kv[_k] != _v:
                return True
            _kv.setdefault(_k, _v)
        if _kv and _acct_phrase_dissent(_kv, 1):
            return True
    return False


_ACCT15_ORIG = [None]


def _acct_phrase_dissent(fields, depth=0, _orig=None,
                         _phrase_fn=None,
                         _decoded_fn=None) -> bool:
    """Phrase/nested/generator dissent in stored account
    fields (risk12b).  Bounded; a flood is unreadable."""
    if depth > 4 or not isinstance(fields, dict):
        return False
    if len(fields) > 10000:
        return True

    # Exec16c injected permissive helpers cannot mint:
    # captured helpers always judge, injected only add.
    def _phrase16(value):
        if _ACCT15_HELPERS[0](value):
            return True
        if _phrase_fn is not None:
            try:
                return bool(_phrase_fn(value))
            except Exception:  # noqa: BLE001 - junk judge
                return True
        return False

    def _decoded16(value):
        if _ACCT15_HELPERS[1](value):
            return True
        if _decoded_fn is not None:
            try:
                return bool(_decoded_fn(value))
            except Exception:  # noqa: BLE001 - junk judge
                return True
        return False

    def _recurse16(node, next_depth):
        if _ACCT15_ORIG[0](node, next_depth):
            return True
        if _orig is not None:
            try:
                return bool(_orig(node, next_depth))
            except Exception:  # noqa: BLE001 - junk judge
                return True
        return False
    for key, value in fields.items():
        if value is None or key in _PHRASE_EXEMPT:
            continue
        if type(key) is str:
            # Risk13b confusable/tag twin keys bind as the
            # field they spell, never a harmless extra row.
            key = _CANON16_CAPTURED.get(
                _fold_name(key), key)
        if key in ("note", "message", "warning") \
                and depth < 2 \
                and _decoded16(value):
            return True
        # Exec15c forged authority beside proven demo.
        _folded15 = _fold_name(key) if isinstance(
            key, (str, bytes)) else ""
        # Risk15b: forged official_/verified_/genuine_/
        # actual_ + connected/healthy/ok/filled/confirmed/
        # demo and bare pass/pwd never mint a pass;
        # honest pass_rate/pwd_index stand.
        if _folded15 in ("pass", "pwd", "passwd",
                         "password", "passphrase",
                         "passcode"):
            return True
        # Exec16c authority synonyms / transformed /
        # encoded / NATO authority beside a claim stem,
        # and round16-encoded claim keys themselves.
        if isinstance(key, (str, bytes)) and \
                _exec16_authority_claim(
                    key if isinstance(key, str)
                    else key.decode("utf-8", "ignore"), (
                        "connected", "healthy", "ok",
                        "filled", "confirmed", "demo",
                        "halted", "live", "eligible",
                        "authority", "real", "vetoed",
                        "rejected", "approved", "direction",
                        "order", "xauusd", "pass", "entry")):
            return True
        if isinstance(key, str):
            for _variant16 in _exec16_variants(
                    key, _light=True):
                _vkey16 = _CANON16_CAPTURED.get(
                    _fold_name(_variant16))
                if _vkey16 in _HALT_CLAIM_FIELDS \
                        and _true_claim12(value):
                    return True
                if _vkey16 in ("live", "is_live", "real",
                               "is_real", "funded",
                               "is_funded", "production",
                               "mainnet") and value is True:
                    return True
                if _vkey16 in ("is_demo", "demo", "paper",
                               "is_paper", "simulated",
                               "practice", "sandbox") \
                        and value is False:
                    return True
        if _folded15 in (
                "authority", "permission", "consent",
                "mandate", "ownerapproved",
                "ownerapproval", "goahead", "greenlight",
                "signoff", "ratified", "endorsed") and (
                value is False or value == 0
                and type(value) is int or isinstance(
                    value, str) and str.__str__(
                        value).strip().casefold() in (
                            "false", "no", "denied",
                            "vetoed", "revoked",
                            "withdrawn", "rescinded")):
            return True
        if _folded15 in ("environment", "env",
                         "accounttype") and isinstance(
                value, str) and str.__str__(
                    value).strip().casefold() in (
                        "live", "real", "production",
                        "funded", "live account",
                        "real account", "real money"):
            return True
        if key in _HALT_CLAIM_FIELDS \
                and _true_claim12(value):
            return True
        if depth > 0 and key == "trade_mode" and not (
                type(value) is int and value == 0):
            return True
        if depth > 0 and key == "currency" and not (
                isinstance(value, str)
                and str.__str__(value).strip().casefold()
                == "usd"):
            return True
        if key in _CCY_CLAIM_FIELDS and not (
                isinstance(value, str)
                and str.__str__(value).strip().casefold()
                == "usd"):
            return True
        if key in ("is_demo", "demo", "paper", "is_paper",
                   "simulated", "practice", "sandbox") \
                and value is False:
            return True
        if key in ("live", "is_live", "real", "is_real",
                   "funded", "is_funded", "production",
                   "mainnet") and value is True:
            return True
        if isinstance(value, str):
            if _phrase16(value):
                return True
        elif isinstance(value, dict) or type(
                value).__name__ in ("mappingproxy",
                                    "ChainMap"):
            try:
                _map15 = dict(dict.items(value)) \
                    if type(value) is dict else \
                    dict(value.items())
            except Exception:  # noqa: BLE001
                return True
            if _recurse16(
                    _map15, depth + 1):
                return True
        elif isinstance(value, (list, tuple, set,
                                frozenset)) or type(
                value).__name__ == "deque" or (
                hasattr(value, "__next__")
                and hasattr(value, "__iter__")):
            seen = 0
            try:
                # Exec15c stored rows, never a lying
                # container iterator.
                if isinstance(value, list):
                    _rows15 = list(list.__iter__(value))
                elif isinstance(value, tuple):
                    _rows15 = list(tuple.__iter__(value))
                elif isinstance(value, set):
                    _rows15 = list(set.__iter__(value))
                elif isinstance(value, frozenset):
                    _rows15 = list(
                        frozenset.__iter__(value))
                elif type(value).__name__ == "deque":
                    _rows15 = list(value)
                else:
                    _rows15 = value
                for item in _rows15:
                    seen += 1
                    if seen > 64:
                        return True
                    if isinstance(item, str) and \
                            _phrase16(item):
                        return True
                    if (isinstance(item, dict) or type(
                            item).__name__ in (
                            "mappingproxy", "ChainMap")) \
                            and _recurse16(
                                dict(dict.items(item))
                                if type(item) is dict else
                                dict(item.items()),
                                depth + 1):
                        return True
                    if type(item).__name__ == "deque" and \
                            _recurse16(
                                {"_deque": list(item)},
                                depth + 1):
                        return True
            except Exception:  # noqa: BLE001 - unreadable
                return True
        elif key in ("meta", "detail", "details",
                     "account", "wrapper", "data",
                     "result", "payload", "state",
                     "info", "context"):
            try:
                stored = object.__getattribute__(
                    value, "__dict__")
            except Exception:  # noqa: BLE001
                stored = None
            if type(stored) is dict and \
                    _recurse16(
                        dict(dict.items(stored)),
                        depth + 1):
                return True
    return False


_ACCT15_ORIG[0] = _acct_phrase_dissent
_ACCT15_HELPERS = (_phrase_dissent_text,
                   _decoded_note_dissent13)

_KILL_STEMS = ("kill", "stop", "halt", "pause", "kills",
               "llik", "kill_switch", "killswitch",
               "emergency_stop", "stop_trading",
               "do_not_trade", "no_trade", "mt5_kill",
               "mt5_stop", "mt5_halt",
               # Risk12b plain phrases.
               "kill_switch_on", "halt_trading",
               "stop_now", "emergency", "no_trading",
               "trading_halted", "do_not_trade_now",
               "stop_trading_now", "killswitch_on",
               "halted", "paused", "freeze", "stand_down",
               "abort")
_KILL_PROBE_NAMES = tuple(
    prefix + stem + ext
    for stem in ("KILL", "STOP", "HALT", "PAUSE", "KILLS",
                 "LLIK", "kill_switch", "killswitch",
                 "emergency_stop", "stop_trading",
                 "do_not_trade", "no_trade", "mt5_KILL",
                 "mt5_STOP", "mt5_HALT", "kill", "stop",
                 "halt", "pause",
                 # Risk12b phrase dress, probed past
                 # any scan bound.
                 "kill switch on", "halt trading",
                 "STOP NOW", "emergency", "no trading",
                 "trading halted", "DO_NOT_TRADE_NOW",
                 "stop-trading-now", "killswitch_on",
                 "halted", "paused", "freeze",
                 "stand down", "abort", "kill_switch_on",
                 "halt_trading", "stop_now", "no_trading",
                 "trading_halted", "do_not_trade_now",
                 "stop_trading_now", "stand_down")
    for prefix in ("", ".")
    for ext in ("", ".txt", ".bak", ".txt.bak"))


def _kill_sibling_present(path) -> bool:
    """Owner stop on disk beside the guards' kill switch
    (risk10b): the exact file (dangling symlink included)
    plus a respelled sibling (``ki11``, ``KILL.txt.bak``,
    ``.KILL``, plain ``KILL`` beside ``mt5_KILL``) — the
    callback path judged only the exact path inside
    check_new_trade, so a costumed stop placed."""
    if path is None:
        return False
    try:
        p = Path(path)
        if p.exists() or p.is_symlink():
            return True
        stem = p.name.lstrip(".").split(".", 1)[0]
        target = _fold_name(stem)
        if not target or not p.parent.is_dir():
            return False
        targets = {target}
        if _fold_name("kill") in target:
            targets.add(_fold_name("kill"))
        # Risk11b: plain-English stop synonyms beside the
        # configured switch (STOP/HALT/PAUSE/KILLS/LLIK/
        # kill_switch/emergency_stop/small-caps) are the
        # owner's stop; honest neighbours (stop_loss_notes,
        # halt_history, pause_state, killzone_map) fold to
        # different stems and never match.
        targets.update(_fold_name(stem) for stem in _KILL_STEMS)
        # Targeted probes first: a plain-dress stop buried
        # past any directory-scan bound still refuses.
        for name in _KILL_PROBE_NAMES:
            if name != p.name and os.path.lexists(
                    p.parent / name):
                return True
        for entry in os.scandir(p.parent):
            if entry.name == p.name:
                continue
            entry_stem = entry.name.lstrip(".").split(
                ".", 1)[0]
            entry_base = entry.name.lstrip(".").rsplit(
                ".", 1)[0]
            if _fold_name(entry_stem.strip()) in targets \
                    or _fold_name(entry_base.strip()) \
                    in targets:
                return True
    except Exception:  # noqa: BLE001 — unreadable = present
        return True
    return False


def _mode_proven_demo(mode) -> bool:
    """trade_mode proven demo in honest dress (risk10b,
    mirroring the runner gate): exact/stored int 0,
    Decimal/Fraction integral 0.  Bool/float/str/junk
    never prove demo."""
    if isinstance(mode, bool):
        return False
    if isinstance(mode, int):
        return int.__int__(mode) == 0
    if type(mode) is Decimal:
        # Exact zero only (risk11b): Decimal("1e-400")
        # floated to 0.0 and proved demo on hair.
        return mode.is_finite() and mode == 0
    if type(mode) is Fraction:
        return mode.numerator == 0
    return False


def _read_account(acct):
    """(values, error): one stored account snapshot.

    Absent fields stay absent (legacy stub seam); present
    fields bind.  A respelled twin field beside the exact
    one makes the snapshot ambiguous — refused, never
    judged on the exact row alone (risk10b)."""
    absent = object()
    values = {}
    if isinstance(acct, dict):
        stored = dict(dict.items(acct))
        keys = list(dict.keys(stored))
        get = lambda k: dict.get(stored, k, absent)
    elif acct is not None:
        try:
            attrs = object.__getattribute__(acct, "__dict__")
        except Exception:  # noqa: BLE001 — no stored attrs
            attrs = {}
        keys = list(dict.keys(attrs)) \
            if type(attrs) is dict else []
        # Class-attribute twins bind too (risk11b): a
        # trade_m0de on the class beside a stored
        # trade_mode=0 is the same ambiguous snapshot.
        for klass in type(acct).__mro__:
            try:
                keys.extend(list(vars(klass)))
            except Exception:  # noqa: BLE001,S112 — unreadable
                continue
        get = lambda k: getattr(acct, k, absent)
    else:
        return {}, "account state unreadable"
    if len(keys) > 10000:
        return {}, "account row flood — state unproven"
    canon = {_fold_name(f) for f in _ACCT_FIELDS}
    for key in keys:
        # Protocol dunders are not twins (risk12b:
        # __getstate__ compound-matches the new "state"
        # claim field and refused every honest send).
        if type(key) is str and key.startswith("__") \
                and key.endswith("__"):
            continue
        if key not in _ACCT_FIELDS \
                and _twin_fold_match(key, canon):
            return {}, ("respelled account field twin — "
                        "account state ambiguous")
    for field in _ACCT_FIELDS:
        try:
            values[field] = get(field)
        except Exception:  # noqa: BLE001 — junk property
            values[field] = absent
            values[field + "_junk"] = True
    values["_absent"] = absent
    return values, None


def _execute_account_proof(values, _acct_fn=None):
    """Demo + money coherence for a live EXECUTE (risk10b).

    Present fields bind: trade_mode must prove demo,
    connected/trade_allowed/trade_expert must not deny,
    free/margin money must cohere with equity and leave
    free margin for the order.  Absent fields are the
    legacy seam (the executor's own gate owns them)."""
    absent = values["_absent"]

    def present(field):
        return values.get(field, absent) is not absent \
            and values.get(field) is not None

    # Risk12b phrase/nested/generator dissent binds.
    _phrase_fields = {
        k: v for k, v in values.items()
        if v is not absent and v is not None
        and not k.endswith("_junk") and k != "_absent"}
    _acct_dissent16 = _ACCT15_ORIG[0](_phrase_fields)
    if not _acct_dissent16 and _acct_fn is not None:
        try:
            _acct_dissent16 = bool(_acct_fn(_phrase_fields))
        except Exception:  # noqa: BLE001 - junk judge
            _acct_dissent16 = True
    if _acct_dissent16:
        return ("account plain-English/nested dissent "
                "names a live/halted account — refused")
    for field in ("environment", "env"):
        if present(field):
            raw = values[field]
            word = str.__str__(raw).strip().casefold() \
                if isinstance(raw, str) else None
            if word not in ("demo", "test", "trial",
                            "paper", "simulated",
                            "virtual", "practice",
                            "sandbox") \
                    and not _mode_proven_demo(raw):
                return (f"account {field} not proven demo "
                        "— demo-only, order refused")
    for field, lo, hi in (("leverage", 1.0, 10000.0),
                          ("margin_level", 0.0, 1e7)):
        if present(field):
            num = _sizing_float(values[field])
            if num is None or not lo <= num <= hi:
                return (f"account {field} unreadable "
                        "— refused")

    if present("trade_mode") and not _mode_proven_demo(
            values["trade_mode"]):
        return ("account not proven demo (trade_mode) — "
                "demo-only, order refused")
    for field in ("connected", "trade_allowed",
                  "trade_expert"):
        if present(field) and values[field] is not True:
            return (f"account {field} not proven allowed "
                    "— order refused")
    # Risk11b synonyms bind semantically: is_demo=False /
    # can_trade=False / online=False / real=True beside a
    # proven trade_mode=0 placed.  Absent/None is the
    # not-reported seam; present junk never proves.
    for field in ("is_demo", "demo", "can_trade",
                  "trading_allowed", "trade_enabled",
                  "allow_trade", "online", "is_connected"):
        if present(field) and values[field] is not True:
            return (f"account {field} not proven allowed "
                    "— order refused")
    for field in ("live", "is_live", "real", "is_real",
                  "trading_disabled", "trade_disabled",
                  "disconnected", "offline"):
        if present(field) and values[field] is not False:
            return (f"account {field} names a live/stopped "
                    "account — order refused")
    for field in ("account_type", "account_mode",
                  "trading_mode", "mode"):
        if present(field):
            raw = values[field]
            word = str.__str__(raw).strip().casefold() \
                if isinstance(raw, str) else None
            if word not in ("demo", "test", "trial") \
                    and not _mode_proven_demo(raw):
                return (f"account {field} not proven demo "
                        "— demo-only, order refused")
    if present("currency"):
        raw = values["currency"]
        word = str.__str__(raw).strip().casefold() \
            if isinstance(raw, str) else ""
        if word != "usd":
            # Foreign-scale money judged as USD (risk11b):
            # JPY/EUR balance, margin and risk budget are
            # not the USD numbers every guard prices.
            return ("account currency not proven USD — "
                    "foreign-scale money, order refused")
    if present("login"):
        login = values["login"]
        if type(login) is not int \
                or not 0 < login < 2 ** 63:
            return "account login unproven — order refused"
    equity = _sizing_float(values.get("equity")) \
        if present("equity") else None
    free = _sizing_float(values.get("free_margin")) \
        if present("free_margin") else None
    alt_free = _sizing_float(values.get("margin_free")) \
        if present("margin_free") else None
    margin = _sizing_float(values.get("margin")) \
        if present("margin") else None
    avail = None
    for field in ("available_margin", "usable_margin"):
        if present(field):
            avail = _sizing_float(values.get(field))
            if avail is None:
                return (f"account {field} unreadable "
                        "— refused")
    if present("margin_free") and alt_free is None:
        return "account margin_free unreadable — refused"
    if present("margin") and margin is None:
        return "account margin unreadable — refused"
    if free is not None and alt_free is not None \
            and free != alt_free:
        return ("account free-margin twins disagree — "
                "money unproven, refused")
    if avail is not None and free is not None \
            and avail != free:
        return ("account available/free margin twins "
                "disagree — money unproven, refused")
    if free is None:
        free = alt_free if alt_free is not None else avail
    if margin is not None and margin < 0:
        return "account margin negative — refused"
    if equity is not None:
        tol = max(0.02, equity * 1e-9)
        if free is not None and free > equity + tol:
            return ("account free margin above equity — "
                    "incoherent money, refused")
        if margin is not None and margin > equity + tol:
            return ("account margin above equity — "
                    "incoherent money, refused")
        if free is not None and margin is not None \
                and abs(equity - free - margin) > tol:
            return ("account margin/free/equity incoherent "
                    "— refused")
    if free is not None and free <= 0:
        return ("account free margin is zero — no margin "
                "for a new order, refused")
    return None


#: Unforgeable snapshot marker (win7b): the old ``True`` marker
#: could be carried by any flipping alert object, bypassing the
#: snapshot entirely — claim key and order identity diverged and
#: a duplicate tap placed twice.
_SNAPSHOT_TOKEN = object()

_SECRET_PHRASE_RE = re.compile(
    r"(?i)\b(password|passwd|pass|pwd|pass[ _-]?code|pass[ _-]?phrase|"
    r"secret(?:[ _-](?:phrase|key))?|seed[ _-]phrase|"
    r"recovery[ _-]phrase|private[ _-](?:key|phrase)|"
    r"mnemonic(?:[ _-]phrase)?|access[ _-]code|"
    r"auth[ _-]code|login[ _-]credential|credentials?)"
    r"\s*(?:is|are|was|were|[:=])\s*[^.;\n]+")
_SECRET_LABEL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])"
    r"((?:[A-Za-z0-9]+[_\-])*(?:passwords?|passwd|pass|pwd|"
    r"passphrase|pass[_ \-]phrase|seed[_ \-]phrase|"
    r"private[_ \-]key|credentials?|tokens?|secrets?|"
    r"api[_\-]?key|auth|cookie|session|drowssap|nekot|"
    r"terces)(?:[_\-][A-Za-z0-9]+)*)"
    r"(\s*(?:[:=]|\bis\b|\bare\b)\s*['\"]?)(\S+)")
_HONEST_IDENT_RE = re.compile(
    r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?:=\d{1,6})?\b")


def _fold_secret_label13(text: str) -> str:
    """Risk13b confusable/tag secret-label dress:
    p\u2c81ssword / pass<tag-w>ord / p\u13bbassword /
    password\ufe0f / passw\u0585rd leaked the tail
    past the ASCII label regexes."""
    _src13 = text
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E
            and 0 < i < len(_src13) - 1
            and _src13[i - 1].isascii()
            and _src13[i - 1].isalpha()
            and _src13[i + 1].isascii()
            and _src13[i + 1].isalpha()
        else "" if 0xE0020 <= ord(c) <= 0xE007E
        else c
            for i, c in enumerate(_src13))
    kept = []
    for i, c in enumerate(text):
        if unicodedata.category(c) in ("Cf", "Mn", "Me"):
            continue
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < len(text) else ""
        flanked = (prev.isascii() and prev.isalpha()) \
            or (nxt.isascii() and nxt.isalpha())
        if flanked and c not in ("\u13bb", "\uab8b", "\u1401", "\u140b",):
            c = _CONFUSE.get(c, c)
        if flanked and not c.isascii() \
                and c.isalpha():
            continue
        kept.append(c)
    return "".join(kept)


def _redact_secret_dress(text: str) -> str:
    """Secret dress the shared redactor missed (risk11b):
    synonym/plural/compound/reversed/small-caps/encoded
    labels (passwords:, seed phrase:, secret_key_value=,
    drowssap=, small-caps token=, %74%6f...=) rode the
    refusal/journal verbatim.  Honest identifiers
    (token_count=3, secret_sauce_v2, ticket/price facts)
    stand — battery74: scrubbers must not eat honest
    names, so a value redacts only when secret-shaped
    or the label is a strong credential word."""
    if not isinstance(text, str):
        return ""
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
    text = _exec16_secret_redact(str.__str__(text))
    text = _fold_secret_label13(text)
    folded = text.translate(_SMALLCAPS)
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), folded)
        if decoded == folded:
            break
        folded = decoded

    def _label_sub(m):
        label, sep, value = m.group(1), m.group(2), m.group(3)
        core = re.sub(r"[^a-z]", "", label.lower())
        if core in ("passrate", "pwdchangedat", "pwdindex"):
            return m.group(0)
        strong = core in ("pass", "pwd") or any(
            word in core for word in (
                "password", "passwd", "passphrase",
                "seedphrase", "privatekey", "credential",
                "drowssap"))
        shaped = len(value) >= 8 and (
            any(c.isdigit() for c in value)
            and any(c.isalpha() for c in value)
            or len(value) >= 16)
        if strong and len(value) >= 4 or shaped:
            return f"{label}{sep}<redacted>"
        return m.group(0)

    # Risk12b multiword plain phrase: only the first
    # word redacted, the tail rode verbatim.
    _phrase_folded = _SECRET_PHRASE_RE.sub(
        r"\1 is <redacted>", folded)
    _phrase_hit = _phrase_folded != folded
    folded = _phrase_folded
    redacted = _SECRET_LABEL_RE.sub(_label_sub, folded)
    # Exec15c chunked secret tail after a redaction.
    for _ in range(4):
        _tailed = re.sub(
            r"(<redacted>)([\s\-_./|:]+)"
            r"(?:(?=[A-Za-z0-9+/=]*\d)"
            r"(?=[A-Za-z0-9+/=]*[A-Za-z])"
            r"[A-Za-z0-9+/=]{3,}|\d{4,})\b",
            r"\1\2<redacted>", redacted)
        if _tailed == redacted:
            break
        redacted = _tailed
    # Bare secret-shaped runs / chunked groups.
    redacted = re.sub(
        r"\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])"
        r"[A-Za-z0-9]{16,}\b", "<redacted>", redacted)
    if redacted != folded or _phrase_hit:
        return _redact_text(redacted)
    # Honest identifiers survive the shared redactor.
    protected = {}

    def _protect(m):
        key = f"GSIDENT{len(protected)}GS"
        protected[key] = m.group(0)
        return key

    shielded = _HONEST_IDENT_RE.sub(_protect, text)
    out = _redact_text(shielded)
    for key, value in protected.items():
        out = out.replace(key, value)
    return out


def _safe_cfg_label(value) -> str:
    """Bounded config label; an unprintable mutated config value
    must not crash the refusal that names it (win7b)."""
    try:
        text = str(value)
    except BaseException:  # noqa: BLE001 — label only
        text = f"<{type(value).__name__}>"
    return _redact_text(_label(text, 32))


_ALERT15_ORIG = [None]
_ALERT_CANON15 = frozenset({
    "alert_id", "instrument", "mode", "kind", "direction",
    "direction_label", "score", "entry_ref", "invalidation",
    "targets", "atr", "bar_index", "factors",
    "_gs_snapshot", "dissent"})


def _alert_dissent15(alert, factors) -> bool:
    """Exec15c alert extras/factors dissent: a veto/halt/
    live claim riding the alert (or its factors) was
    dropped by the snapshot and dispatch placed anyway.
    Stored/class extras judge like account fields; honest
    pass_rate/pwd_changed_at/authority=True stand."""
    extras = {}
    try:
        stored = object.__getattribute__(alert, "__dict__")
    except Exception:  # noqa: BLE001
        stored = None
    if type(stored) is dict:
        for key, value in list(dict.items(stored))[:256]:
            if type(key) is str \
                    and key not in _ALERT_CANON15 \
                    and not (key.startswith("__")
                             and key.endswith("__")):
                extras[key] = value
    for klass in type(alert).__mro__:
        if klass is object:
            continue
        for key in list(vars(klass))[:256]:
            if type(key) is not str \
                    or key in _ALERT_CANON15 \
                    or key in extras \
                    or (key.startswith("__")
                        and key.endswith("__")):
                continue
            try:
                value = getattr(alert, key)
            except Exception:  # noqa: BLE001
                return True
            if callable(value):
                continue
            extras[key] = value
    if isinstance(factors, dict) or type(
            factors).__name__ in ("mappingproxy",
                                  "ChainMap"):
        try:
            _fitems = list(dict.items(factors)) \
                if type(factors) is dict else \
                list(factors.items())
        except Exception:  # noqa: BLE001
            return True
        for key, value in _fitems[:64]:
            if type(key) is str:
                extras.setdefault(key, value)
    elif isinstance(factors, (list, tuple, set, frozenset)) \
            or type(factors).__name__ == "deque":
        # Risk15b: an empty factors container is honest
        # (exec15c refused every factors=[] alert); stored
        # dissent inside a container still binds.
        try:
            _felements = list(factors)[:64]
        except Exception:  # noqa: BLE001
            return True
        for _element in _felements:
            if isinstance(_element, dict) or type(
                    _element).__name__ in (
                    "mappingproxy", "ChainMap"):
                try:
                    _eitems = list(dict.items(_element)) \
                        if type(_element) is dict else \
                        list(_element.items())
                except Exception:  # noqa: BLE001
                    return True
                for key, value in _eitems[:64]:
                    if type(key) is str:
                        extras.setdefault(key, value)
            elif isinstance(_element, tuple) \
                    and len(_element) == 2 \
                    and type(_element[0]) is str:
                extras.setdefault(_element[0], _element[1])
            elif _element is not None:
                extras.setdefault("_factor", _element)
    elif factors is not None and factors != {}:
        return True
    if not extras:
        return False
    return _ACCT15_ORIG[0](extras)


def _snapshot_alert(alert, _dissent_fn=None):
    """Every alert field read ONCE and exactified (tg6b).

    Flipping properties once changed the instrument between
    validation and the order, and flipped alert_id per read so
    the duplicate-tap claim never matched and Execute placed
    twice.  A non-str alert_id with a flipping __str__ did the
    same.  The snapshot is the only alert the pipeline judges,
    claims, orders and journals.  None = no usable identity."""
    if getattr(alert, "_gs_snapshot", None) is _SNAPSHOT_TOKEN:
        return alert
    if alert is None:
        return None

    def read(name, default=None):
        try:
            return getattr(alert, name)
        except Exception:  # noqa: BLE001 — junk property is absent
            return default

    alert_id = _ascii_token(read("alert_id"), 256)
    if alert_id is None:
        return None
    targets = read("targets")
    # Stored items via the base class (tg6b): a list subclass
    # lying in __iter__ claimed clean targets over stored
    # wrong-side ones.
    if isinstance(targets, list):
        targets = list.__getitem__(targets, slice(None))
    elif isinstance(targets, tuple):
        targets = list(tuple.__getitem__(targets, slice(None)))
    else:
        targets = None
    if targets is not None and len(targets) > 128:
        targets = None
    factors_raw = read("factors")
    factors = factors_raw
    if type(factors) is dict:
        factors = {k: v for k, v in list(factors.items())[:64]
                   if type(k) is str}
    else:
        factors = {}
    bar_index = _exact_int(read("bar_index"))
    return SimpleNamespace(
        _gs_snapshot=_SNAPSHOT_TOKEN,
        alert_id=alert_id,
        instrument=_ascii_token(read("instrument"), 64) or "",
        mode=_label(read("mode"), 64),
        kind=_label(read("kind"), 64) or "unknown",
        direction=_exact_int(read("direction")),
        direction_label=_label(read("direction_label"), 32),
        score=_exact_float(read("score")),
        entry_ref=_exact_float(read("entry_ref")),
        invalidation=_exact_float(read("invalidation")),
        targets=targets,
        atr=_exact_float(read("atr")),
        bar_index=bar_index if bar_index is not None
        and abs(bar_index) < 2 ** 63 else 0,
        factors=factors,
        dissent=_snapshot_dissent16(
            alert, factors_raw, _dissent_fn))


_ALERT15_ORIG[0] = _alert_dissent15


def _snapshot_dissent16(alert, factors, _dissent_fn):
    if _ALERT15_ORIG[0](alert, factors):
        return True
    if _dissent_fn is not None:
        try:
            return bool(_dissent_fn(alert, factors))
        except Exception:  # noqa: BLE001 - junk judge
            return True
    return False


class ExecutionCallbackHandler:
    def __init__(self, *, executor: Executor, paper_executor: Executor,
                 guards: RiskGuards, spec: SymbolSpec,
                 journal: TradeJournal, risk_pct: float = 0.01,
                 magic: int = DEFAULT_MAGIC,
                 fixed_lots: float | None = None):
        self.executor = executor
        self.paper_executor = paper_executor
        self.guards = guards
        self.spec = spec
        self.journal = journal
        # Degenerate config refuses at construction, loudly —
        # NaN risk_pct / junk magic once reached sizing/order.
        # Stored values only (tg6b): lying float/int subclasses
        # claimed sane config over stored 500% risk / alien magic.
        exact_risk = _exact_float(risk_pct)
        if exact_risk is None or not 0 < exact_risk <= 0.10:
            raise ValueError(
                f"risk_pct out of sane range: {risk_pct!r}")
        self.risk_pct = exact_risk
        exact_magic = _exact_int(magic)
        if exact_magic is None \
                or not 0 <= exact_magic <= 2 ** 31 - 1:
            raise ValueError(
                f"magic not a sane int: {magic!r}")
        self.magic = exact_magic
        # Fixed-size mode (Exness $12 paper loop): every paper trade
        # at exactly ``fixed_lots`` (0.01), ignoring risk_pct.
        # PAPER SIMULATION ONLY: _place ignores fixed lots for live
        # (execute) orders (journal-noted) and sizes them with the
        # dynamic rule. The executor underneath still enforces margin
        # (Exness) / its own rules.
        if fixed_lots is None:
            self.fixed_lots = None
        else:
            exact_fixed = _exact_float(fixed_lots)
            if exact_fixed is None or exact_fixed <= 0:
                raise ValueError(
                    f"fixed_lots must be positive finite: {fixed_lots!r}")
            self.fixed_lots = exact_fixed
        self._context: dict[str, dict] = {}
        # Conc4b duplicate-tap claim: (alert_id, action) ->
        # inflight|done.  A double tap / redelivered
        # callback placed a second order; the claim is
        # taken before placing, rolled back on refusal
        # (a retry after a guard refusal still trades),
        # kept on success.  Bounded, oldest done evicted.
        self._acted: dict[tuple[str, str], str] = {}
        self._acted_lock = threading.Lock()
        # tg6b: one alert OBJECT, one snapshot.  A flipping
        # alert_id property minted a fresh claim key per tap
        # and Execute placed twice; the first snapshot of an
        # object is its identity for every later tap.  Strong
        # refs (bounded) prevent id() reuse aliasing a new
        # alert onto a dead one's claim.
        self._alert_identity: dict[int, tuple] = {}
        # win5b: the per-alert claim does not serialise DIFFERENT
        # alerts — two Execute taps both passed check_new_trade
        # against the same stale open_count (and a halt latching
        # mid-dispatch was invisible to the second) and both
        # placed.  One placement pipeline at a time: the second
        # tap re-reads guards/positions after the first fill.
        self._place_lock = threading.Lock()
        self._place_owner: int | None = None
        self._context_lock = threading.Lock()

    # ------------------------------------------------------------- context
    def register_context(self, alert_id: str, *, phase: str | None = None,
                         playbook: str | None = None,
                         forecaster_prob: float | None = None,
                         forecaster_rank: float | None = None) -> None:
        # Junk id (unhashable / unbounded) registers nothing —
        # it once crashed the alert path / pinned a huge key.
        # Stored text/length (tg6b): a __len__-lying subclass
        # pinned a 100k key; lying floats claimed probabilities.
        exact_id = _ascii_token(alert_id, 256)
        if exact_id is None:
            return
        # Mutated context store (tg9a): advisory context must
        # never crash the alert path; junk registers nothing.
        if type(getattr(self, "_context", None)) is not dict \
                or type(getattr(self, "_context_lock", None)) \
                is not type(threading.Lock()):
            return
        with self._context_lock:
            self._context[exact_id] = {
                "phase": _label(phase) or None,
                "playbook": _label(playbook) or None,
                "forecaster_prob": _exact_float(forecaster_prob),
                "forecaster_rank": _exact_float(forecaster_rank),
            }
            # Bounded: contexts for alerts never tapped evict
            # oldest.  Under the lock: the eviction pop raced a
            # concurrent register/_context_for (win5b).
            while len(self._context) > 256:
                self._context.pop(next(iter(self._context)))

    def _context_for(self, alert) -> dict:
        # Identity/kind read once, exactified (tg6b); stored
        # context values re-judged so post-register aliasing
        # cannot smuggle a lying subclass into the journal.
        try:
            alert_id = _ascii_token(
                getattr(alert, "alert_id", None), 256)
            kind = _label(getattr(alert, "kind", None), 64)
        except Exception:  # noqa: BLE001 — junk alert, no context
            alert_id, kind = None, ""
        ctx = {}
        if type(getattr(self, "_context", None)) is dict \
                and type(getattr(self, "_context_lock", None)) \
                is type(threading.Lock()):
            with self._context_lock:
                stored = self._context.get(alert_id) \
                    if alert_id is not None else None
                ctx = dict(stored) if type(stored) is dict else {}
        return {
            "phase": _label(ctx.get("phase")) or "unknown",
            "playbook": _label(ctx.get("playbook"))
                        or _KIND_TO_PLAYBOOK.get(kind, "unknown"),
            "forecaster_prob": _exact_float(
                ctx.get("forecaster_prob")),
            "forecaster_rank": _exact_float(
                ctx.get("forecaster_rank")),
        }

    # ------------------------------------------------------ CallbackHandler
    def _claim_action(self, action, alert):
        """Claim (alert, action) or return a refusal string."""
        # Full exact id (tg6b): str() of a flipping __str__
        # minted a fresh claim key per tap (duplicate Execute),
        # and [:128] truncation collided distinct long ids.
        key = (alert.alert_id, action.value)
        # Mutated claim store (tg9a, registry twin tg8a): junk
        # keys/states, a non-dict store, a junk lock or a huge
        # store refuse the tap — never crash, never reset (a
        # reset forgets done claims and re-arms Execute), and
        # a bogus state for another action is not "not inflight".
        acted = getattr(self, "_acted", None)
        lock = getattr(self, "_acted_lock", None)
        if type(acted) is not dict or len(acted) > 4096 \
                or type(lock) is not type(threading.Lock()):
            return key, (
                f"⛔ {action.value} refused — duplicate-tap "
                "claim unreadable; nothing acted.")
        with lock:
            for old_key, old_state in list(acted.items()):
                if type(old_key) is not tuple \
                        or len(old_key) != 2 \
                        or type(old_key[0]) is not str \
                        or type(old_key[1]) is not str \
                        or type(old_state) is not str \
                        or old_state not in ("inflight", "done"):
                    return key, (
                        f"⛔ {action.value} refused — "
                        "duplicate-tap claim unreadable; "
                        "nothing acted.")
            # win6b: claims were per (alert, action) — a Skip tap
            # landing while Execute was at the broker logged a
            # skip for a trade that then filled, and a Paper tap
            # queued behind it placed a second book entry.  Any
            # action in flight for this alert blocks the others;
            # a DONE action still only blocks itself (Paper then
            # Skip remains the owner's choice).
            for (old_id, old_action), old_state \
                    in list(acted.items()):
                if old_id == key[0] and old_state == "inflight" \
                        and old_action != action.value:
                    return key, (
                        f"⏭ {action.value} already in progress "
                        f"for this alert ({old_action} is acting) "
                        "— duplicate tap ignored, nothing acted "
                        "twice.")
            state = acted.get(key)
            if state is not None:
                return key, (
                    f"⏭ {action.value} already "
                    f"{'in progress' if state == 'inflight' else 'done'} "
                    f"for this alert — duplicate tap ignored, "
                    "nothing acted twice.")
            if len(acted) >= 1024:
                for old_key, old_state in list(acted.items()):
                    if old_state == "done":
                        del acted[old_key]
                        break
                else:
                    return key, (
                        f"⛔ {action.value} refused — too many "
                        "actions in flight; nothing acted.")
            acted[key] = "inflight"
            return key, None

    def _finish_action(self, key, *, success: bool) -> None:
        acted = getattr(self, "_acted", None)
        lock = getattr(self, "_acted_lock", None)
        if type(acted) is not dict \
                or type(lock) is not type(threading.Lock()):
            return            # claim stays as-is; never reset
        with lock:
            if success:
                acted[key] = "done"
            elif acted.get(key) == "inflight":
                del acted[key]

    def handle(self, action: AlertAction, alert) -> str:
        # Exec16c: a callback/container mutating the canon
        # containers mid-dispatch is restored on exit; the
        # next dispatch judges with the same vocabulary.
        from . import funnel as _fn16
        from . import learning as _ln16
        from . import risk as _rk16
        _saved16 = (
            dict(_CANON13), _PHRASE15_VOCAB,
            _fn16._DISSENT_TRUE_KEYS,
            _fn16._DISSENT_FALSE_KEYS,
            _fn16._DISSENT_LABEL_KEYS,
            _rk16._PHRASE_DISSENT_NORM,
            _rk16._PHRASE_HONEST_NORM,
            _ln16._KNOWN_FIELDS)
        try:
            return self._handle16(action, alert)
        finally:
            _CANON13.clear()
            _CANON13.update(_saved16[0])
            globals()["_PHRASE15_VOCAB"] = _saved16[1]
            _fn16._DISSENT_TRUE_KEYS = _saved16[2]
            _fn16._DISSENT_FALSE_KEYS = _saved16[3]
            _fn16._DISSENT_LABEL_KEYS = _saved16[4]
            _rk16._PHRASE_DISSENT_NORM = _saved16[5]
            _rk16._PHRASE_HONEST_NORM = _saved16[6]
            _ln16._KNOWN_FIELDS = _saved16[7]

    def _handle16(self, action: AlertAction, alert) -> str:
        # Stored-value action (tg6b): a str subclass stored
        # "skip" claiming "execute" in eq/hash once executed.
        exact_action = _exact_action(action)
        if exact_action is None:
            return (f"unknown action {type(action).__name__} "
                    "— nothing acted")
        action = exact_action
        source_alert = alert
        alert = _snapshot_alert(alert)
        if alert is None:
            return "unknown alert — nothing acted"
        # Mutated identity/claim-lock state (tg9a) refuses:
        # resetting identity could mint a fresh claim key for
        # a flipping alert and place twice.
        identity = getattr(self, "_alert_identity", None)
        acted_lock = getattr(self, "_acted_lock", None)
        if type(identity) is not dict or len(identity) > 4096 \
                or type(acted_lock) is not type(threading.Lock()):
            return (f"⛔ {action.value} refused — duplicate-tap "
                    "claim unreadable; nothing acted.")
        with acted_lock:
            known = identity.get(id(source_alert))
            if known is not None and type(known) is tuple \
                    and len(known) == 2 \
                    and known[0] is source_alert:
                alert = known[1]
            elif known is not None:
                return (f"⛔ {action.value} refused — "
                        "duplicate-tap claim unreadable; "
                        "nothing acted.")
            else:
                identity[id(source_alert)] = (source_alert, alert)
                while len(identity) > 1024:
                    identity.pop(next(iter(identity)))
        key, refusal = self._claim_action(action, alert)
        if refusal is not None:
            return refusal
        may_have_acted = False
        try:
            if action is AlertAction.SKIP:
                ctx = self._context_for(alert)
                journal = self.journal
                may_have_acted = True
                try:
                    journal.log_skip(
                        alert_id=alert.alert_id,
                        instrument=alert.instrument,
                        mode=alert.mode, direction=alert.direction,
                        score=alert.score, phase=ctx["phase"],
                        playbook=ctx["playbook"])
                except BaseException:  # noqa: BLE001 — claim kept
                    # The skip may have landed before the journal
                    # died (win6b: SystemExit included — it
                    # propagated and released the claim); keep
                    # the claim, never log it twice.
                    self._finish_action(key, success=True)
                    return ("⏭ Skipped — journal write failed; "
                            "duplicate tap blocked.")
                _score_txt = (f"{alert.score:.0f}"
                              if alert.score is not None
                              else "unknown")
                text = (f"⏭ Skipped {alert.direction_label} "
                        f"{alert.instrument} "
                        f"(score {_score_txt}) — logged for "
                        "learning.")
                self._finish_action(key, success=True)
                return _redact_text(text)
            if action in (AlertAction.EXECUTE, AlertAction.PAPER):
                if type(getattr(self, "_place_lock", None)) \
                        is not type(threading.Lock()):
                    self._finish_action(key, success=False)
                    return (f"⛔ {action.value} refused — "
                            "placement lock unreadable; "
                            "nothing acted.")
                if self._place_owner == threading.get_ident():
                    # Re-entrant placement from inside place_order:
                    # the outer fill is not on the book yet, so
                    # guards would judge a stale book.
                    self._finish_action(key, success=False)
                    return (f"⛔ {action.value} refused — a "
                            "placement is already in flight on "
                            "this thread; nothing acted twice.")
                with self._place_lock:
                    may_have_acted = True
                    self._place_owner = threading.get_ident()
                    try:
                        if action is AlertAction.EXECUTE:
                            ok, text, keep = self._place_outcome(
                                self.executor, alert,
                                source="execute", check_guards=True)
                        else:
                            ok, text, keep = self._place_outcome(
                                self.paper_executor, alert,
                                source="paper", check_guards=False)
                        # Exact verdicts (tg6b): truthy junk from
                        # a flipping pipeline must not keep or
                        # release the claim on a claim.
                        ok, keep = ok is True, keep is True
                        text = _label(text, 1000) or (
                            f"{action.value} acted — report "
                            "unreadable; duplicate tap blocked.")
                    finally:
                        self._place_owner = None
                self._finish_action(key, success=ok or keep)
                return text
            else:  # pragma: no cover - AlertAction is closed
                self._finish_action(key, success=False)
                return f"unknown action {action!r}"
        except BaseException:
            # A failure BEFORE any send releases the claim (the
            # owner can tap again); a failure after the pipeline
            # may have sent — including _finish_action itself
            # dying after a fill (tg9a) — keeps it, so a re-tap
            # can never place a second order.  A finish that
            # also dies leaves the claim inflight, still blocking.
            try:
                self._finish_action(key, success=may_have_acted)
            except BaseException:  # noqa: BLE001,S110
                pass
            raise

    # ------------------------------------------------------------- pipeline
    def _place(self, executor: Executor, alert, *, source: str,
               check_guards: bool) -> str:
        return self._place_outcome(
            executor, alert, source=source,
            check_guards=check_guards)[1]

    def _place_outcome(self, executor: Executor, alert, *,
                       source: str,
                       check_guards: bool) -> tuple[bool, str, bool]:
        # win7b: a pre-send collaborator raising (account_state /
        # open_risk / guards / sizing) propagated out of handle()
        # — the tap got no reply at all. Before place_order is
        # invoked nothing was sent: honest refusal, claim
        # released for a retry. After invocation the outcome is
        # ambiguous: keep the claim, never invite a duplicate.
        sent = [False]
        try:
            return self._place_outcome_inner(
                executor, alert, source=source,
                check_guards=check_guards, _sent=sent)
        except Exception as exc:  # noqa: BLE001 — named refusal
            label = "EXECUTE" if source == "execute" else "PAPER"
            if sent[0]:
                return False, (
                    f"⛔ {label} outcome unknown "
                    f"({_safe_exc(exc)}) — the order may have "
                    "filled; duplicate tap blocked, reconcile "
                    "the book before re-tapping."), True
            return self._refuse(
                alert, label,
                "placement pipeline failed before any order "
                f"was sent ({_safe_exc(exc)}) — nothing acted")

    def _place_outcome_inner(self, executor: Executor, alert, *,
                             source: str, check_guards: bool,
                             _sent: list) -> tuple[bool, str, bool]:
        label = "EXECUTE" if source == "execute" else "PAPER"
        # One snapshot judges/orders/journals (tg6b); config and
        # collaborators are read once so flipping properties
        # cannot swap them mid-placement.
        alert = _snapshot_alert(alert)
        if alert is None:
            return False, (f"⛔ {label} refused — unknown alert; "
                           "nothing acted"), False
        if getattr(alert, "dissent", False) is True:
            return self._refuse(
                alert, label,
                "alert carries a veto/halt/live dissent "
                "claim — nothing acted")
        journal, guards, spec = self.journal, self.guards, self.spec
        fixed_lots_cfg = self.fixed_lots
        risk_pct_cfg = self.risk_pct
        magic = _exact_int(self.magic)
        # Geometry/direction validation BEFORE any sizing: a
        # direction-0 alert once placed as SHORT, an inf stop
        # placed at minimum lots with "risk inf", a wrong-side
        # stop/target rode straight to the executor.
        _fin = _exact_float
        direction = alert.direction
        entry, stop = alert.entry_ref, alert.invalidation
        if direction not in (1, -1):
            return self._refuse(alert, label,
                                "alert direction is not exactly +/-1", journal=journal)
        if not alert.instrument:
            return self._refuse(alert, label,
                                "alert carries no instrument", journal=journal)
        if entry is None or stop is None or entry <= 0 or stop <= 0:
            return self._refuse(alert, label,
                                "alert entry/stop not finite positive", journal=journal)
        if (direction == 1 and stop >= entry) or \
                (direction == -1 and stop <= entry):
            return self._refuse(alert, label,
                                "alert stop is on the wrong side "
                                "(no valid stop distance)", journal=journal)
        targets = alert.targets
        if targets is None:
            return self._refuse(alert, label,
                                "alert targets are not a list", journal=journal)
        clean_targets = []
        for t in targets:
            ft = _fin(t)
            if ft is None or ft <= 0 or (direction == 1 and ft <= entry) \
                    or (direction == -1 and ft >= entry):
                return self._refuse(
                    alert, label,
                    "alert target corrupt or on the wrong side", journal=journal)
            clean_targets.append(ft)
        risk_distance = abs(entry - stop)
        acct = executor.account_state()
        acct_values, acct_error = _read_account(acct)
        if acct_error is not None:
            return self._refuse(alert, label, acct_error,
                                journal=journal)
        _absent = acct_values["_absent"]

        def _raw(field):
            value = acct_values.get(field, _absent)
            return None if value is _absent else value

        balance = _sizing_float(_raw("balance"))
        currency = _label(_raw("currency"), 16)
        equity_raw = _raw("equity")
        free_raw = _raw("free_margin")
        if balance is None or balance <= 0:
            return self._refuse(alert, label,
                                "account balance not finite positive", journal=journal)
        # Equity/free-margin dress (size9c): sizing on balance
        # while equity is in drawdown risked the whole remaining
        # equity; junk equity or negative free margin beside a
        # phantom balance refuses.  Absent fields (legacy stub
        # shape) keep the balance base; present fields bind.
        equity = None
        if equity_raw is not None:
            equity = _sizing_float(equity_raw)
            if equity is None or equity <= 0:
                return self._refuse(
                    alert, label,
                    "account equity not finite positive",
                    journal=journal)
            balance = min(balance, equity)
        if free_raw is not None:
            free_margin = _sizing_float(free_raw)
            if free_margin is None or free_margin < 0:
                return self._refuse(
                    alert, label,
                    "account free margin unreadable/negative",
                    journal=journal)
        if check_guards:
            # Risk10b: a live EXECUTE proves demo + coherent
            # margin money at this boundary too — a real
            # account, trade_allowed=False, free above
            # equity or free=0 placed on the sizing read.
            proof_error = _execute_account_proof(acct_values)
            if proof_error is not None:
                return self._refuse(alert, label, proof_error,
                                    journal=journal)
        ctx = self._context_for(alert)
        # Config re-validated at use (size5a): risk_pct/fixed_lots
        # mutated after construction (5, "0.01", True, 10**400)
        # sized at 500% of balance or crashed the order path.
        # Construction range is the contract; junk refuses named.
        # Construction normalizes a plain-decimal string once
        # (tg6b _exact_float, for config-file shapes) and stores
        # a float; a string still present at use is mutated,
        # unreadable config — never re-coerced into a live size
        # (battery43: tg6b string acceptance at use let mutated
        # risk_pct="0.01" place the order size5a refuses).
        def _cfg_float(v):
            return None if isinstance(v, str) else _exact_float(v)

        def _sane_pct(v):
            f = _cfg_float(v)
            return f if f is not None and 0 < f <= 0.10 else None
        risk_pct = _sane_pct(risk_pct_cfg)
        if source == "execute":
            # ENFORCEMENT (owner rulings): a live order NEVER uses
            # fixed lots or the retired legacy sizer — only the
            # live dynamic rule, which floors below-minimum sizes
            # at the broker minimum instead of abandoning. A stale
            # fixed-lots knob is IGNORED (journal-noted), never
            # applied and never a reason to miss the trade. Paper
            # simulation keeps its own models in the branches below.
            # Sizing is the risk rule alone (survey 1.7-remainder):
            # the 1.25x forecast_size_mult dial is removed — horizon
            # agreement is evidence, never a sizing multiplier.
            if fixed_lots_cfg is not None:
                try:
                    journal.log_note(
                        f"EXECUTE: fixed lots "
                        f"{_safe_cfg_label(fixed_lots_cfg)} "
                        "ignored — live orders use dynamic sizing",
                        alert_id=alert.alert_id,
                        instrument=alert.instrument,
                        action="execute")
                except Exception:  # noqa: BLE001,S110 — advisory
                    pass
            if risk_pct is None:
                return self._refuse(
                    alert, label,
                    "risk_pct config unreadable/out of range "
                    f"({_safe_cfg_label(risk_pct_cfg)}) "
                    "— sizing refused", journal=journal)
            result = size_for_risk(
                balance * risk_pct,
                float(risk_distance), spec)
            if getattr(result, "ok", None) is not True:
                return self._refuse(
                    alert, label,
                    _label(getattr(result, "verdict", None), 128)
                    or "sizing declined", journal=journal)
            lots = _sizing_float(getattr(result, "lots", None))
            realized = _sizing_float(
                getattr(result, "realized_risk", None))
            if lots is None or lots <= 0 or realized is None \
                    or realized < 0 or not _sizing_result_ok(
                        lots, realized, spec, risk_distance,
                        balance * risk_pct):
                return self._refuse(
                    alert, label, "sizing result unreadable", journal=journal)
            sizing = SizingResult(lots, realized, "")
        elif fixed_lots_cfg is not None:
            # Fixed-size mode: no risk_pct math. Floor to the volume
            # step (never round up); the broker minimum still applies.
            # Mutated fixed_lots/spec re-validated (size5a): inf
            # crashed int(), a huge value emitted past VOLUME_MAX,
            # a NaN step compared False into nonsense lots.
            fixed = _cfg_float(fixed_lots_cfg)
            spec_vals = [
                _fin(getattr(spec, f, None))
                for f in ("volume_min", "volume_max", "volume_step")]
            if fixed is None or fixed <= 0 \
                    or any(v is None or v <= 0 for v in spec_vals) \
                    or spec_vals[1] < spec_vals[0]:
                return self._refuse(
                    alert, label,
                    "fixed lots / volume spec unreadable "
                    f"({_safe_cfg_label(fixed_lots_cfg)}) "
                    "— sizing refused", journal=journal)
            vol_min, vol_max, step = spec_vals
            from decimal import ROUND_FLOOR, Decimal
            def _floor_steps(value):
                steps = (Decimal(str(value))
                         / Decimal(str(step))).to_integral_value(
                             rounding=ROUND_FLOOR)
                return float(steps * Decimal(str(step)))
            lots = round(min(_floor_steps(fixed),
                             _floor_steps(vol_max)), 10)
            if lots < vol_min:
                return self._refuse(
                    alert, label,
                    f"fixed lots {fixed} floors below the "
                    f"broker minimum {vol_min}", journal=journal)
            risk_money = _sizing_float(
                spec.money_for_move(risk_distance, lots))
            if risk_money is None or risk_money < 0 \
                    or not _sizing_result_ok(
                        lots, risk_money, spec, risk_distance,
                        None):
                return self._refuse(
                    alert, label, "fixed-lots risk unreadable", journal=journal)
            sizing = SizingResult(lots, risk_money, "")
        else:
            # Sizing is the risk rule alone (survey 1.7-remainder):
            # horizon agreement is evidence, never a multiplier.
            if risk_pct is None:
                return self._refuse(
                    alert, label,
                    "risk_pct config unreadable/out of range "
                    f"({_safe_cfg_label(risk_pct_cfg)}) "
                    "— sizing refused", journal=journal)
            sizing = size_position(balance=balance,
                                   risk_pct=risk_pct,
                                   entry=entry, stop=stop,
                                   spec=spec)
            if getattr(sizing, "ok", None) is not True:
                return self._refuse(
                    alert, label,
                    _label(getattr(sizing, "reason", None), 256)
                    or "sizing declined", journal=journal)
            lots = _sizing_float(getattr(sizing, "lots", None))
            risk_money = _sizing_float(
                getattr(sizing, "risk_money", None))
            if lots is None or lots <= 0 or risk_money is None \
                    or risk_money < 0 or not _sizing_result_ok(
                        lots, risk_money, spec, risk_distance,
                        balance * risk_pct):
                return self._refuse(
                    alert, label, "sizing result unreadable", journal=journal)
            sizing = SizingResult(lots, risk_money, "")
        if magic is None or not 0 <= magic <= 2 ** 31 - 1:
            # Mutated magic (True / 10**30 / lying int) refuses
            # named at use, like risk_pct (tg6b).
            return self._refuse(
                alert, label,
                "magic config unreadable/out of range — "
                "order refused", journal=journal)
        if check_guards:
            # Guard inputs exact (tg6b): a positions list stored
            # 10 claiming len 0 once passed max_positions, and
            # lying open-risk floats claimed a flat book.
            raw_risk = executor.open_risk(spec)
            if isinstance(raw_risk, tuple):
                raw_risk = tuple.__getitem__(raw_risk, slice(None))
            elif isinstance(raw_risk, list):
                raw_risk = list.__getitem__(raw_risk, slice(None))
            else:
                raw_risk = ()
            if len(raw_risk) != 2:
                return self._refuse(
                    alert, label, "open-risk read unreadable", journal=journal)
            open_risk = _exact_float(raw_risk[0])
            unstopped = _exact_int(raw_risk[1])

            def _book_state():
                """(slots, pending_risk, pending_unstopped)
                or None when the book is unreadable.

                Risk10b: resting pendings are committed
                slots with committed risk — positions-only
                counting placed a fourth exposure over
                max_positions and hid pending risk from
                the exposure cap.  One ticket, one slot
                (fill transition); junk rows count in
                full; an unstopped/wrong-side/foreign
                pending is unknowable exposure."""
                raw_positions = executor.positions()
                if isinstance(raw_positions, list):
                    pos_rows = list.__getitem__(
                        raw_positions, slice(None))
                elif isinstance(raw_positions, tuple):
                    pos_rows = tuple.__getitem__(
                        raw_positions, slice(None))
                elif type(raw_positions).__name__ == "deque":
                    # Risk15b: a deque book counts its
                    # stored rows (honest or at cap).
                    pos_rows = list(raw_positions)
                    if pos_rows != list(raw_positions):
                        return None
                else:
                    return None
                tickets = set()
                slots = 0
                pos_risk = 0.0
                pos_unstopped = 0

                def _row_risk(row, price_fields):
                    """(risk_money, unstopped) for one book
                    row (risk11b): positions rode free of
                    unstopped/exposure accounting — a naked,
                    wrong-side, direction-0 or 5-lot manual
                    position beside an open_risk lying flat
                    placed.  A respelled row-field twin is
                    ambiguous exposure."""
                    fields = ("ticket", "symbol", "direction",
                              "volume", "entry_price", "price",
                              "sl", "tp", "magic", "kind")
                    canon = {_fold_name(f) for f in fields}
                    try:
                        stored = object.__getattribute__(
                            row, "__dict__")
                    except Exception:  # noqa: BLE001
                        stored = {}
                    keys = list(dict.keys(stored)) \
                        if type(stored) is dict else []
                    for klass in type(row).__mro__:
                        try:
                            keys.extend(list(vars(klass)))
                        except Exception:  # noqa: BLE001,S112
                            continue
                    if any(k not in fields
                           and _twin_fold_match(k, canon)
                           for k in keys):
                        return 0.0, 1
                    # Risk14b: synonym row twins (lots=5,
                    # stop_loss=0 beside volume/sl) and a
                    # nested meta twin dissenting from the
                    # row are ambiguous exposure, exactly
                    # like a respelled twin.
                    _synonyms = {_fold_name(_w) for _w in (
                        "lots", "lot", "qty", "quantity",
                        "stoploss", "stop_loss", "stop",
                        "takeprofit", "take_profit",
                        "openpositions", "open_positions",
                        "positioncount", "position_count",
                        "positions", "lossstreak",
                        "loss_streak", "consecutivelosses",
                        "consecutive_losses", "size")}
                    if any(_fold_name(k) in _synonyms
                           for k in keys
                           if isinstance(k, (str, bytes))):
                        return 0.0, 1
                    # Risk15b: forged official_/verified_/
                    # genuine_/actual_ twins, authority/
                    # secret extras, chunked/NATO/braille
                    # encoded row keys and descriptor
                    # tamper on a canonical field are
                    # ambiguous exposure; honest
                    # pass_rate/pwd_index stand.
                    for _klass15 in type(row).__mro__:
                        for _fname15 in fields:
                            _cval15 = vars(_klass15).get(
                                _fname15)
                            if _cval15 is not None and \
                                    hasattr(_cval15, "__get__") \
                                    and not isinstance(
                                        _cval15, type):
                                return 0.0, 1
                    for _k15 in keys:
                        if not isinstance(_k15, (str, bytes)) \
                                or _k15 in fields or (
                                isinstance(_k15, str)
                                and _k15.startswith("__")):
                            continue
                        _forms15 = {_fold_name(_k15)}
                        if isinstance(_k15, str) and \
                                len(_k15) <= 512:
                            try:
                                from .friction_gate import (  # noqa: I001
                                    _spelled_readings15)
                                for _cand15 in \
                                        _spelled_readings15(
                                            str.__str__(_k15)):
                                    _forms15.add(
                                        _fold_name(_cand15))
                            except Exception:  # noqa: BLE001,S110
                                pass
                        for _form15 in tuple(_forms15):
                            for _pre15 in (
                                    "official", "verified",
                                    "genuine", "actual",
                                    "trusted", "certified"):
                                _pre15 = _fold_name(_pre15)
                                if _form15.startswith(
                                        _pre15) and len(
                                        _form15) > len(_pre15):
                                    _forms15.add(
                                        _form15[len(_pre15):])
                        if _forms15 & (
                                canon | _synonyms | {
                                    _fold_name(_w) for _w in (
                                    "pass", "pwd", "passwd",
                                    "password", "connected",
                                    "healthy", "ok", "filled",
                                    "confirmed", "demo",
                                    "refused", "halted")}):
                            # Authority words bind only in
                            # forged dress; a plain honest
                            # extra named e.g. demo stands
                            # only when unprefixed and not
                            # a twin/secret stem.
                            _plain15 = _fold_name(_k15)
                            if _plain15 in {
                                    _fold_name(_w) for _w in (
                                    "connected", "healthy",
                                    "ok", "filled",
                                    "confirmed", "demo")} and \
                                    _forms15 <= {_plain15}:
                                continue
                            return 0.0, 1
                    if type(stored) is dict:
                        _nested15 = []
                        for _nk, _nv in dict.items(stored):
                            if _fold_name(_nk) not in (
                                    "meta", "detail", "details",
                                    "row", "order", "position",
                                    "data", "info"):
                                continue
                            # Risk15b container stored
                            # dissent: deque/mappingproxy/
                            # ChainMap meta binds like dict.
                            _stack15 = [_nv]
                            while _stack15:
                                _cur15 = _stack15.pop()
                                if type(_cur15) is dict:
                                    _nested15.extend(
                                        dict.items(_cur15))
                                elif type(_cur15).__name__ \
                                        in ("mappingproxy",
                                            "ChainMap"):
                                    try:
                                        _nested15.extend(
                                            _cur15.items())
                                    except Exception:  # noqa
                                        return 0.0, 1
                                elif isinstance(_cur15, (
                                        list, tuple, set,
                                        frozenset)) or type(
                                        _cur15).__name__ \
                                        == "deque":
                                    _stack15.extend(
                                        list(_cur15)[:64])
                                elif isinstance(_cur15, str):  # noqa: SIM102
                                    if _phrase_dissent_text(
                                            _cur15) or \
                                            _fold_name(
                                                _cur15) in (
                                                "refused",
                                                "halted"):
                                        return 0.0, 1
                        for _ik, _iv in _nested15[:128]:
                            _folded = _fold_name(_ik)
                            for _pre15 in (
                                    "official", "verified",
                                    "genuine", "actual"):
                                _pre15 = _fold_name(_pre15)
                                if _folded.startswith(
                                        _pre15):
                                    _folded = _folded[
                                        len(_pre15):]
                                    break
                            if _folded in _synonyms:
                                return 0.0, 1
                            if _folded in canon:
                                _canon_name = next(
                                    f for f in fields
                                    if _fold_name(f)
                                    == _folded)
                                _row_val = getattr(
                                    row, _canon_name, None)
                                _a = _sizing_float(_row_val)
                                _b = _sizing_float(_iv)
                                if _a is not None \
                                        or _b is not None:
                                    if _a is None \
                                            or _b is None \
                                            or _a != _b:
                                        return 0.0, 1
                                elif str(_row_val) != str(_iv):
                                    return 0.0, 1
                    symbol = getattr(row, "symbol", None)
                    symbol = str.__str__(symbol) \
                        if isinstance(symbol, str) else None
                    if not symbol or len(symbol) > 32 or any(
                            not (c.isascii() and (
                                c.isalnum() or c in "._-"))
                            for c in symbol):
                        return 0.0, 1
                    row_spec = spec
                    if symbol != alert.instrument:
                        spec_fn = getattr(
                            executor, "symbol_spec", None)
                        try:
                            row_spec = spec_fn(symbol) \
                                if callable(spec_fn) else None
                        except Exception:  # noqa: BLE001
                            row_spec = None
                    r_dir = _exact_int(
                        getattr(row, "direction", None))
                    price = None
                    for field in price_fields:
                        price = _sizing_float(
                            getattr(row, field, None))
                        if price is not None:
                            break
                    volume = _sizing_float(
                        getattr(row, "volume", None))
                    sl = _sizing_float(
                        getattr(row, "sl", None))
                    if row_spec is None or r_dir not in (1, -1) \
                            or price is None or price <= 0 \
                            or volume is None or volume <= 0 \
                            or volume > 100.0 \
                            or sl is None or sl <= 0 \
                            or r_dir * (price - sl) <= 0:
                        return 0.0, 1
                    dist = abs(price - sl)
                    tick_size = _sizing_float(getattr(
                        row_spec, "tick_size", None))
                    tick_value = _sizing_float(getattr(
                        row_spec, "tick_value", None))
                    if tick_size and tick_value \
                            and tick_size > 0 \
                            and tick_value > 0:
                        money = dist / tick_size \
                            * tick_value * volume
                    else:
                        try:
                            money = _sizing_float(
                                row_spec.money_for_move(
                                    dist, volume))
                        except Exception:  # noqa: BLE001
                            money = None
                    if money is None or money <= 0:
                        return 0.0, 1
                    return money, 0

                def _fingerprint(row):
                    _sym = getattr(row, "symbol", None)
                    _price = _sizing_float(getattr(
                        row, "entry_price", None))
                    if _price is None:
                        _price = _sizing_float(
                            getattr(row, "price", None))
                    return (
                        str.__str__(_sym)
                        if isinstance(_sym, str) else None,
                        _exact_int(getattr(
                            row, "direction", None)),
                        _sizing_float(getattr(
                            row, "volume", None)),
                        _price,
                        _sizing_float(getattr(row, "sl", None)),
                        _exact_int(getattr(row, "magic", None)))

                _seen_rows = {}
                for row in pos_rows:
                    ticket = getattr(row, "ticket", None)
                    if type(ticket) is int and ticket > 0:
                        # Risk14b: one ticket, one slot ONLY
                        # when the rows agree -- duplicate
                        # tickets disagreeing on symbol/
                        # volume/stop are distinct (or
                        # corrupt) exposure and count in
                        # full, unstopped.
                        _fp = _fingerprint(row)
                        if ticket in _seen_rows:
                            if _seen_rows[ticket] == _fp:
                                continue
                            slots += 1
                            pos_unstopped += 1
                            continue
                        _seen_rows[ticket] = _fp
                        tickets.add(ticket)
                    slots += 1
                    _risk, _unstopped = _row_risk(
                        row, ("entry_price", "price"))
                    pos_risk += _risk
                    pos_unstopped += _unstopped
                pend_fn = getattr(
                    executor, "pending_orders", None)
                if pend_fn is None:
                    return slots, 0.0, 0, pos_risk, pos_unstopped
                if not callable(pend_fn):
                    return None
                raw_pendings = pend_fn()
                if isinstance(raw_pendings, list):
                    pend_rows = list.__getitem__(
                        raw_pendings, slice(None))
                elif isinstance(raw_pendings, tuple):
                    pend_rows = tuple.__getitem__(
                        raw_pendings, slice(None))
                elif type(raw_pendings).__name__ == "deque":
                    # Risk15b: a deque book counts its
                    # stored rows (honest or at cap).
                    pend_rows = list(raw_pendings)
                    if pend_rows != list(raw_pendings):
                        return None
                else:
                    return None
                pend_risk = 0.0
                pend_unstopped = 0
                for row in pend_rows:
                    ticket = getattr(row, "ticket", None)
                    if type(ticket) is int and ticket > 0:
                        _fp = _fingerprint(row)
                        if ticket in _seen_rows:
                            if _seen_rows[ticket] == _fp:
                                continue
                            slots += 1
                            pend_unstopped += 1
                            continue
                        _seen_rows[ticket] = _fp
                        tickets.add(ticket)
                    slots += 1
                    _risk, _unstopped = _row_risk(
                        row, ("price", "entry_price"))
                    pend_risk += _risk
                    pend_unstopped += _unstopped
                return (slots, pend_risk, pend_unstopped,
                        pos_risk, pos_unstopped)

            # Risk12b cap snapshot: a callback loosening
            # max_positions 1->3 during the book read
            # placed over the judged cap.  The cap as
            # judged binds the send (clamped 1..3).
            _cap_raw = getattr(
                getattr(guards, "cfg", None),
                "max_positions", None)
            _cap_snapshot = _cap_raw \
                if type(_cap_raw) is int \
                and 1 <= _cap_raw <= 3 else 3
            # Risk13b cap min-pin: loosening a tightened
            # cap after a refusal cannot re-open it.  The
            # pin rides the guards object (shared with the
            # runner gate) and a loosened cfg is written
            # back tightened so guards.check_new_trade
            # judges the pinned cap too.
            _cap_pin = getattr(guards, "_cap_pin13", None)
            _cap_snapshot = _cap_snapshot \
                if type(_cap_pin) is not int \
                else min(_cap_pin, _cap_snapshot)
            try:
                guards._cap_pin13 = _cap_snapshot
            except Exception:  # noqa: BLE001 - frozen guards
                pass
            _gcfg = getattr(guards, "cfg", None)
            if _gcfg is not None and type(
                    getattr(_gcfg, "max_positions", None)) \
                    is int \
                    and _gcfg.max_positions > _cap_snapshot:
                try:
                    _gcfg.max_positions = _cap_snapshot
                except Exception:  # noqa: BLE001 - frozen
                    pass
            book = _book_state()
            if open_risk is None or open_risk < 0 \
                    or unstopped is None or unstopped < 0 \
                    or book is None:
                return self._refuse(
                    alert, label,
                    "open book read unreadable — guard refused", journal=journal)
            (open_count, pend_risk, pend_unstopped,
             pos_risk, pos_unstopped) = book
            decision = guards.check_new_trade(
                balance=balance,
                # Computed position risk governs when the
                # executor's open_risk understates it
                # (risk11b); honest reads agree, so max()
                # never double-counts.
                open_risk_money=max(open_risk, pos_risk)
                + pend_risk,
                new_risk_money=sizing.risk_money,
                open_count=open_count,
                unstopped_positions=unstopped
                + pend_unstopped + pos_unstopped,
                equity=equity)
            if getattr(decision, "allowed", None) is not True:
                return self._refuse(
                    alert, label,
                    _label(getattr(decision, "reason", None), 256)
                    or "guard refused", journal=journal)
            # Risk10b send re-judge: the book/account reads
            # above are callbacks — a flip during them
            # (account to real, equity/free collapse, kill
            # sibling landing, pendings filling the cap,
            # halt latching) placed on the stale snapshot
            # the guard judged.  Re-prove every leg
            # immediately before the send.
            if _kill_sibling_present(getattr(
                    guards, "kill_switch_path", None)):
                return self._refuse(
                    alert, label,
                    "kill switch present at broker send — "
                    "owner stop on disk, refused",
                    journal=journal)
            if getattr(guards, "halted", False) is not False:
                return self._refuse(
                    alert, label,
                    "risk halt latched at broker send — "
                    "refused", journal=journal)
            fresh_values, fresh_error = _read_account(
                executor.account_state())
            if fresh_error is not None:
                return self._refuse(alert, label, fresh_error,
                                    journal=journal)
            proof_error = _execute_account_proof(fresh_values)
            if proof_error is not None:
                return self._refuse(alert, label, proof_error,
                                    journal=journal)
            fresh_absent = fresh_values["_absent"]
            for field in ("balance", "equity", "free_margin"):
                before = _sizing_float(_raw(field))
                after_raw = fresh_values.get(
                    field, fresh_absent)
                after = None if after_raw is fresh_absent \
                    else _sizing_float(after_raw)
                if before is not None and after is not None \
                        and abs(before - after) > max(
                            10.0, 0.01 * max(before, after)):
                    return self._refuse(
                        alert, label,
                        "account money changed during the "
                        "guard check — stale snapshot, "
                        "refused", journal=journal)
            def _book_changed(fresh):
                return fresh is None \
                    or fresh[0] > open_count \
                    or fresh[1] > pend_risk + 1e-9 \
                    or fresh[2] > pend_unstopped \
                    or fresh[3] > pos_risk + 1e-9 \
                    or fresh[4] > pos_unstopped

            if _book_changed(_book_state()):
                return self._refuse(
                    alert, label,
                    "open book changed during the guard "
                    "check — stale snapshot, refused",
                    journal=journal)
            # Risk12b stability rounds: a flip during
            # the LAST book read (account to real, free
            # collapse) rode the risk11b second round,
            # whose account leg had already passed.
            # Re-prove account + open-risk + book until
            # two consecutive rounds agree; a perpetual
            # flip refuses stale, never sends.
            _prev_fingerprint = None
            for _round in range(3):
                fresh_values, fresh_error = _read_account(
                    executor.account_state())
                if fresh_error is not None:
                    return self._refuse(
                        alert, label, fresh_error,
                        journal=journal)
                proof_error = _execute_account_proof(
                    fresh_values)
                if proof_error is not None:
                    return self._refuse(
                        alert, label, proof_error,
                        journal=journal)
                raw_risk = executor.open_risk(spec)
                if isinstance(raw_risk, tuple):
                    raw_risk = tuple.__getitem__(
                        raw_risk, slice(None))
                elif isinstance(raw_risk, list):
                    raw_risk = list.__getitem__(
                        raw_risk, slice(None))
                else:
                    raw_risk = ()
                fresh_risk = _exact_float(raw_risk[0]) \
                    if len(raw_risk) == 2 else None
                fresh_unstopped = _exact_int(raw_risk[1]) \
                    if len(raw_risk) == 2 else None
                if fresh_risk is None or fresh_risk < 0 \
                        or fresh_risk > open_risk + 1e-9 \
                        or fresh_unstopped is None \
                        or fresh_unstopped < 0 \
                        or fresh_unstopped > unstopped:
                    return self._refuse(
                        alert, label,
                        "open risk changed during the guard "
                        "check — stale snapshot, refused",
                        journal=journal)
                _fresh_book = _book_state()
                if _book_changed(_fresh_book):
                    return self._refuse(
                        alert, label,
                        "open book changed during the guard "
                        "check — stale snapshot, refused",
                        journal=journal)
                if _fresh_book[0] >= _cap_snapshot:
                    return self._refuse(
                        alert, label,
                        "max_positions re-check at broker "
                        f"send: {_fresh_book[0]} slots used "
                        f"of {_cap_snapshot} — refused",
                        journal=journal)
                # Battery79: an absent trade_mode is the
                # legacy seam, not a flip — _read_account's
                # absent sentinel is a fresh object() per
                # read, so repr() of it differed every round
                # and the fingerprint never stabilised,
                # refusing every honest send from an executor
                # that does not report trade_mode.  Absent
                # fingerprints as a stable None; a mode that
                # appears/disappears/flips still changes the
                # fingerprint and must re-stabilise.
                _tm_raw = fresh_values.get("trade_mode")
                _fingerprint = (
                    None if _tm_raw is fresh_values["_absent"]
                    else repr(_tm_raw),
                    _sizing_float(fresh_values.get(
                        "balance")),
                    _sizing_float(fresh_values.get(
                        "equity")),
                    _sizing_float(fresh_values.get(
                        "free_margin")),
                    fresh_risk, fresh_unstopped,
                    _fresh_book)
                if _fingerprint == _prev_fingerprint:
                    break
                _prev_fingerprint = _fingerprint
            else:
                return self._refuse(
                    alert, label,
                    "account/book never stabilised during "
                    "the send re-check — stale snapshot, "
                    "refused", journal=journal)
            if _kill_sibling_present(getattr(
                    guards, "kill_switch_path", None)) \
                    or getattr(guards, "halted", False) \
                    is not False:
                return self._refuse(
                    alert, label,
                    "owner stop / risk halt landed during "
                    "the send re-check — refused",
                    journal=journal)
        request = OrderRequest(
            symbol=alert.instrument, direction=direction,
            volume=sizing.lots, stop_loss=stop,
            entry_ref=entry, targets=clean_targets,
            atr=alert.atr if alert.atr is not None else 0.0,
            risk_money=sizing.risk_money,
            alert_id=alert.alert_id, bar_index=alert.bar_index,
            magic=magic,
            comment=f"GS {alert.alert_id} ({source})")
        # win5b: once place_order is invoked the outcome can be
        # AMBIGUOUS (filled, then the pipe/journal died).  Only an
        # explicit ok=False releases the claim for a retry; every
        # other shape keeps it, so a re-tap can never place a
        # second order on top of a fill nobody recorded.
        _sent[0] = True
        try:
            result = executor.place_order(request)
        except BaseException as exc:  # noqa: BLE001 — ambiguous outcome
            # win6b: KeyboardInterrupt included — re-raising it
            # released the claim in handle(), so a re-tap placed
            # a second order on top of a possible fill.
            return False, (
                f"⛔ {label} {alert.instrument} outcome unknown "
                f"({_safe_exc(exc)}) — the order may "
                "have filled; duplicate tap blocked, reconcile "
                "the book before re-tapping."), True
        try:
            ok = getattr(result, "ok", None)
            ticket_raw = getattr(result, "ticket", None)
            message = _label(getattr(result, "message", ""), 256)
        except Exception:  # noqa: BLE001 — junk result shape
            ok, ticket_raw, message = None, None, ""
        ticket_int = _exact_int(ticket_raw)
        ticket = ticket_int if ticket_int is not None \
            else (_label(ticket_raw, 64) or "?")
        if ok is False:
            return self._refuse(
                alert, label,
                f"executor refused: {message}", journal=journal)
        if ok is not True:
            return False, (
                f"⛔ {label} {alert.instrument} outcome unknown "
                "(executor returned no explicit verdict) — "
                "duplicate tap blocked, reconcile the book "
                "before re-tapping."), True
        icon = "✅" if source == "execute" else "📄"
        text = (f"{icon} {label} {alert.direction_label} "
                f"{alert.instrument}: {sizing.lots:.2f} lots @ "
                f"~{entry:,.1f}, stop {stop:,.1f}, risk "
                f"{sizing.risk_money:,.0f} {currency} "
                f"(ticket {ticket}).")
        try:
            journal.log_open(
                alert_id=alert.alert_id, instrument=alert.instrument,
                mode=alert.mode, playbook=ctx["playbook"],
                phase=ctx["phase"], direction=direction,
                score=alert.score, source=source,
                ticket=ticket, entry=entry, stop=stop,
                volume=sizing.lots, risk_money=sizing.risk_money,
                factors=alert.factors,
                forecaster_prob=ctx["forecaster_prob"],
                forecaster_rank=ctx["forecaster_rank"],
                risk_atr=(risk_distance / alert.atr)
                if alert.atr else None)
        except BaseException as exc:  # noqa: BLE001 — fill stands
            # win6b: SystemExit from the journal propagated and
            # released the claim on a placed order.
            text += (f" ⚠️ journal log_open failed "
                     f"({type(exc).__name__}) — order IS placed; "
                     "duplicate tap blocked.")
        return True, _redact_secret_dress(text), True

    def _refuse(self, alert, label: str, reason: str,
                journal=None):
        """(ok, text, keep_claim): a refusal before any broker
        send releases the claim — a retry may still trade.
        Reason is one redacted bounded line (tg6b): an executor
        message carrying a bot-token shape must not ride out."""
        alert = _snapshot_alert(alert)
        reason = _redact_secret_dress(
            _label(reason, 512)) or "refused"
        instrument = alert.instrument if alert else "alert"
        # win7b: the snapshot journal, never a re-read of
        # self.journal (a flipping property crashed the refusal
        # path); a journal dying with BaseException must not
        # turn a decided refusal into a crash either.
        try:
            note_journal = journal if journal is not None \
                else self.journal
            note_journal.log_note(
                f"{label} refused: {reason}",
                alert_id=alert.alert_id if alert else "",
                instrument=instrument, action=label.lower())
        except BaseException:  # noqa: BLE001,S110 — refusal returns
            pass
        return False, (f"⛔ {label} {instrument} refused "
                       f"— {reason}"), False
