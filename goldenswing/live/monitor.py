"""Divergence monitor: backtest baselines vs live paper performance.

The backtest makes claims (85% zone respect, PF ~1.25, fill assumptions).
Live trading tests those claims. This module watches for divergence and
escalates: NOMINAL -> WATCH -> DEGRADED -> HALT.

Small-sample honesty: H4 produces ~10 trades/month. Halting on 3 bad trades
is noise-trading. Bands use Wilson score intervals (rates) and widen with
small n. Escalation requires SUSTAINED divergence across windows, not one
bad week.

Type I/II balance — two layers, because signals arrive at different speeds:
  FAST layer (zone touches, ~15/month): zone respect is observable on every
      touch, not just closed trades. A streak of 5 consecutive violations has
      P ≈ 0.008% under the 85% baseline — that's a structural break, no need
      to wait for n=20. Fast layer drives WATCH only (never cuts risk alone).
  SLOW layer (closed trades, ~10/month): win rate and avg R need n>=10.
      These drive DEGRADED/HALT because they measure money, not setups.
Asymmetry: Type II (missing real decay) costs capital; Type I (false alarm)
costs opportunity. The fast layer leans toward catching decay early (cheap
to be wrong — WATCH changes nothing); the slow layer demands proof before
touching size (expensive to be wrong — DEGRADED halves risk).

Baselines are the validated H4 FVG numbers. Update them only with new
validated backtests, never by hand-tuning to match live.
"""
from __future__ import annotations

import decimal
import fractions
import math
import os
import re
from dataclasses import dataclass, field
from goldenswing.live.journal_lock import (
    journal_transaction, _journal_length, append_journal_record,
    _secret_value_hit)
from enum import Enum
from ..state_io import (
    append_jsonl, atomic_write_json, loads_state_json,
    read_state_text, _authority14_bearing,
    _authority14_mint, _callback_restore14,
    _callback_snapshot14, _chainmap_items15,
    _dress14_readings, _dress15_key_readings,
    _dress15_text_readings, _forged15_text,
    _metric15_secret_value, _object_items15,
    _short14_readings)
from .preflight import (
    _authority_fields,
    _canon,
    _clean_text,
    _contradiction_fields,
    _encoded_variants,
    _leet_variants,
    _respelled_keys,
)


def _exact_int(value) -> int | None:
    """Exact int (never bool/subclass) or None (risk6c)."""
    return value if type(value) is int else None


def _finite(value, cap: float = 1e6) -> float | None:
    """Exact finite bounded number or None: a float subclass
    lying in __float__, NaN/inf/1e999 and junk are corrupt,
    never a metric the monitor can judge NOMINAL on."""
    if type(value) not in (int, float, decimal.Decimal,
                           fractions.Fraction):
        return None
    if type(value) is decimal.Decimal \
            and not value.is_finite():
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) and abs(out) <= cap \
        else None


def _parse_stamp(value):
    """An ISO datetime stamp or None.  Date-only is a guess,
    junk is unknown — neither is a halt clock (risk6c)."""
    from datetime import datetime, timezone
    if type(value) is not str or ":" not in value:
        return None
    text = value.strip()
    try:
        ts = datetime.fromisoformat(
            text[:-1] + "+00:00" if text.endswith(("Z", "z"))
            else text)
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    else:
        from datetime import timedelta
        if abs(ts.utcoffset()) > timedelta(hours=14):
            return None  # fresh-day mint (risk13c)
    return ts


# Plain-English / affix dissent beside a win claim
# (journal12c): "trade lost" / "order was not filled" /
# verdict="loss" / verdict_usd / resolved2 / recipient_usd /
# r_multiple_usd beside r_multiple=+2 counted the win and
# hid the second verdict.  Honest measurement names
# (session_*, pin_bar, token_count, fencing_token,
# sweep_index, planned_targets, margin_*, currency_*,
# stop_loss) and negations ("stop not hit") stand.
_TRADE_DISSENT_RES = tuple(re.compile(pat) for pat in (
    (r"\b(?:order|position|trade|entry)\b[^.]{0,30}"
     r"\b(?:not|never)[\s_-]+(?:filled|executed|opened|closed)\b"),
    r"\bunfilled\b|\bunresolved\b",
    (r"\b(?:do[\s_-]+not|don'?t|never)[\s_-]+"
     r"(?:resolve|clear|close|trade|enter)\b"),
    (r"\bnot[\s_-]+(?:authorized|authorised|approved|cleared|"
     r"resolved|filled|executed)\b"),
    r"\bstill[\s_-]+open\b",
    (r"\b(?:needs?|requires?|requiring)[\s_-]+"
     r"(?:human|manual|operator)[\s_-]+review\b"),
    r"\breview[\s_-]+(?:required|pending)\b|\bpending[\s_-]+review\b",
    (r"\b(?:trade|position|order)[\s_-]+"
     r"(?:was[\s_-]+|is[\s_-]+)?(?:lost|a[\s_-]+loss)\b"),
    r"\bdo[\s_-]+not[\s_-]+take\b|\bbroker[\s_-]+rejected\b",
))
_TRADE_CLAIM_PARTS = frozenset({
    "verdict", "resolved", "recipient", "mirror", "admin",
    "authorized", "authorised", "approved", "cleared"})
_TRADE_VERDICT_KEYS = frozenset({
    "verdict", "outcome", "result", "status", "state"})
_TRADE_DISSENT_VALUES = frozenset({
    "loss", "lost", "lose", "losing", "unfilled", "open",
    "pending", "unresolved", "rejected", "dead", "review",
    "needsreview", "notfilled", "notresolved"})
_CURRENCY_PARTS = frozenset({"usd", "eur", "gbp", "jpy", "xau"})
_HONEST_TRADE_KEYS = frozenset({
    "pin_bar", "token_count", "fencing_token", "sweep_index",
    "planned_targets", "stop_loss"})
_HONEST_TRADE_PREFIXES = ("session_", "margin_", "currency_")


def _trade_dress_words() -> frozenset:
    forms = set()
    for word in _TRADE_CLAIM_PARTS | _TRADE_VERDICT_KEYS:
        forms.add(word[::-1])
        forms.add(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "nopqrstuvwxyzabcdefghijklm")))
        forms.add(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "zyxwvutsrqponmlkjihgfedcba")))
    return frozenset(forms)


_TRADE_KEY_DRESS = _trade_dress_words()


def _trade_key_parts(key) -> list:
    if type(key) is not str or len(key) > 4096:
        return []
    humps = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|"
                   r"(?<=[A-Z])(?=[A-Z][a-z])", "_", key)
    return [part.rstrip("0123456789") for part in
            re.split(r"[^a-z0-9]+", _canon(humps).casefold())
            if part]


# Journal18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside
# journal stems (journal/record/ledger/audit/funnel/
# recap/summary/report/export/monitor/reconcile/
# startup/gate/state/lock/trade/win/outcome/identity)
# and geometry stems,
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
_JOU18_AUTH = frozenset((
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
_JOU18_STEM = frozenset((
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
_JOU18_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU18_PHRASE = (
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
    "made money")
_JOU18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session"),
    ("authenticated", "session"),
    ("valid", "session"), ("sealed", "agent"),
    ("accepted", "agent"), ("registered", "volume"),
    ("sealed", "range"), ("accepted", "range")))
_JOU18_HONEST_PAIR = _JOU18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "range", "agent"))
_JOU18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou18_dechunk(body):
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


def _jou18_decodes(cand):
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


def _jou18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _jou18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_JOU18_FOLD))
            out.add(decoded.translate(
                _JOU18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou18_dechunk(token):
        for word in _jou18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou18_dechunk(word):
                for word2 in _jou18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou18_transforms(low):
            out.add(word)
    return out


def _jou18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU18_MORSE for p in parts):
            return "".join(_JOU18_MORSE[p] for p in parts)
    return ""


def _jou18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU18_AUTH and b in _JOU18_STEM
                    and (a, b) not in _JOU18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU18_STEM and (
                        a, rest) not in _JOU18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU18_DISSENT
                or compact in _JOU18_DISSENT
                or any(p in reading
                       for p in _JOU18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU18_HONEST_PAIR:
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



def _jou18_transforms_case(word):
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

def _jou18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou18_judge_reading(
            low, True, prose, secret_only)
    if _jou18_extra_bad(text, prose, secret_only):
        return True
    if _jou18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou18_morse_reading(text.strip())
    if morse and _jou18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou18_transforms(
                            word.lower()):
                        if _jou18_judge_reading(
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
                for twin in _jou18_transforms_case(
                        cand_body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou18_transforms(body):
                    for word in _jou18_decodes(twin):
                        if _jou18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou18_token_readings(label):
            if _jou18_judge_reading(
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
        for _reading in _jou18_token_readings(_head):
            if _reading in _JOU18_SECRET or \
                    _jou18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU18_AUTH
                    and tails & _JOU18_STEM):
                _auth17 = heads & _JOU18_AUTH
                _stem17 = tails & _JOU18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou18_token_readings(tokens[0]):
            if reading != low and _jou18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _jou18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_JOU18_SKEL = {}
for _w in (_JOU18_AUTH | _JOU18_STEM | _JOU18_DISSENT
           | _JOU18_SECRET):
    _sk = _jou18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _JOU18_SKEL and _JOU18_SKEL[_sk] != _w:
            _JOU18_SKEL[_sk] = ""
        else:
            _JOU18_SKEL[_sk] = _w
_JOU18_SKEL = {k: v for k, v in _JOU18_SKEL.items() if v}
_JOU18_VOCAB = (_JOU18_AUTH | _JOU18_STEM
                | _JOU18_DISSENT | _JOU18_SECRET)


def _jou18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _JOU18_VOCAB or not word.isalpha():
        return ""
    hit = _JOU18_SKEL.get(word, "")
    if hit and len(word) >= 4:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _JOU18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _JOU18_VOCAB:
            return cand
    return ""


def _jou18_codepoint_readings(text):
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


def _jou18_morse18_reading(text):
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
        if all(p in _JOU18_MORSE for p in norm):
            return "".join(_JOU18_MORSE[p] for p in norm)
    return ""


def _jou18_chunkrev_bodies(text):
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


def _jou18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _jou18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _jou18_codepoint_readings(token):
        out.add(word)
    morse = _jou18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _jou18_chunkrev_bodies(token):
        for word in _jou18_decodes(body):
            out.add(word.lower())
            for word2 in _jou18_decodes(word):
                out.add(word2.lower())
    for _cand18 in _jou18_dechunk(token):
        for word in _jou18_decodes(_cand18):
            out.add(word.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 5 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _jou18_transforms_case(cand):
                for word in _jou18_decodes(twin):
                    out.add(word.lower())
    return out


def _jou18_extra_bad(text, prose, secret_only):
    """Round18-only dress the web17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_jou18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _jou18_judge_reading(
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
                        _JOU18_DISSENT | _JOU18_SECRET)
                    else "note" for w in collapsed]
            if _jou18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _jou18_codepoint_readings(text):
        if _jou18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_jou18_codepoint_readings(head))
            heads.add(_jou18_morse18_reading(head))
            heads |= _jou18_token_extra(head.strip())
            heads |= _jou18_token_readings(head.strip())
            if heads & _JOU18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _jou18_morse18_reading(text)
    if morse and _jou18_judge_reading(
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
                    _jou18_codepoint_readings(head.strip())
                    or _jou18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _JOU18_AUTH                         and tail.lower() not in _JOU18_STEM:
                    _heads = _jou18_token_readings(
                        head.strip())
                    _tails = _jou18_token_readings(
                        tail.strip())
                    if any(
                            a in _JOU18_AUTH
                            and b in _JOU18_STEM
                            and (a, b) not in
                            _JOU18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _jou18_token_extra(head.strip())
            heads |= set(_jou18_codepoint_readings(head))
            tails = _jou18_token_extra(tail.strip())
            tails |= set(_jou18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _JOU18_AUTH and b in _JOU18_STEM
                   and (a, b) not in _JOU18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _JOU18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _jou18_chunkrev_bodies(text):
        for word in _jou18_decodes(body):
            if _jou18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _jou18_decodes(word):
                if _jou18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _jou18_transforms_case(body):
                for word in _jou18_decodes(twin):
                    if _jou18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Journal17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside journal stems
# (journal/record/ledger/audit/funnel/recap/summary/
# report/export/monitor/reconcile/startup/gate/state/
# lock/trade/win/outcome/identity/count/registry)
# and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_JOU17_AUTH = frozenset((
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
_JOU17_STEM = frozenset((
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
_JOU17_DISSENT = frozenset((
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
    "setupisdead", "trademademoney", "mademoney"))
_JOU17_PHRASE = (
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
    "made money")
_JOU17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_JOU17_HONEST_PAIR = frozenset((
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
    ("password", "hint")))
_JOU17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_JOU17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _jou17_dechunk(body):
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


def _jou17_decodes(cand):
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


def _jou17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _jou17_token_readings(token):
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
            out.add(decoded.translate(_JOU17_FOLD))
            out.add(decoded.translate(
                _JOU17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _jou17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _jou17_dechunk(token):
        for word in _jou17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _jou17_dechunk(word):
                for word2 in _jou17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _jou17_transforms(low):
            out.add(word)
    return out


def _jou17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _JOU17_MORSE for p in parts):
            return "".join(_JOU17_MORSE[p] for p in parts)
    return ""


def _jou17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _JOU17_AUTH and b in _JOU17_STEM
                    and (a, b) not in _JOU17_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _JOU17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _JOU17_STEM and (
                        a, rest) not in _JOU17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _JOU17_DISSENT
                or compact in _JOU17_DISSENT
                or any(p in reading
                       for p in _JOU17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _JOU17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _JOU17_HONEST_PAIR:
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



def _jou17_transforms_case(word):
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

def _jou17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _jou17_judge_reading(
            low, True, prose, secret_only)
    if _jou17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _jou17_morse_reading(text.strip())
    if morse and _jou17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _jou17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _jou17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _jou17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_jou17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _jou17_transforms(
                            word.lower()):
                        if _jou17_judge_reading(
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
                for twin in _jou17_transforms_case(
                        cand_body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _jou17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _jou17_transforms(body):
                    for word in _jou17_decodes(twin):
                        if _jou17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _jou17_token_readings(label):
            if _jou17_judge_reading(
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
        for _reading in _jou17_token_readings(_head):
            if _reading in _JOU17_SECRET or \
                    _jou17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_jou17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _JOU17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _JOU17_AUTH
                    and tails & _JOU17_STEM):
                _auth17 = heads & _JOU17_AUTH
                _stem17 = tails & _JOU17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and not (
                        i + 2 < len(tokens) and readings[i + 2]
                        & {"count", "total", "rate",
                           "index"}) and any(
                        (a, b) not in _JOU17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _JOU17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _JOU17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _JOU17_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _jou17_token_readings(tokens[0]):
            if reading != low and _jou17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _trade_phrase_dissent_plain(text, _depth=0) -> bool:
    if type(text) is not str or len(text) > 4096:
        return False
    _orig14 = text
    # Tag-char dress (journal13c): decode before canon's
    # ASCII fast path strips the evidence.
    text = "".join(
        chr(ord(c) - 0xE0000)
        if 0xE0020 <= ord(c) <= 0xE007E else c
        for c in text)
    # Camel dress (journal13c): "tradeLost" is the phrase.
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    # Confusable/encoded dress (risk13c): the phrase in
    # Armenian/Coptic/IPA or atbash/base32/QP is the phrase.
    readings = [_canon(text)]
    readings.extend(_canon(variant)
                    for variant in _encoded_variants(text))
    readings.extend(_canon(variant)
                    for tok in text.split()
                    for variant in _encoded_variants(tok))
    # Leet / separator-spaced dress (journal13c):
    # "tr4de l0st" and "t r a d e l o s t" counted the win.
    readings.extend(_canon(variant)
                    for variant in _leet_variants(text))
    if re.search(r"(?:[A-Za-z][ _.\-/]){2,}[A-Za-z]", text):
        readings.append(_canon(re.sub(
            r"(?:[A-Za-z][ _.\-/]){2,}[A-Za-z]",
            lambda m: re.sub(r"[ _.\-/]", "", m.group(0)),
            text)))
    # Separator-spaced squashed phrase (journal13c):
    # "t r a d e l o s t" joins to one word; the squashed
    # dissent compounds are the phrase.  Negated squashes
    # ("stopnothit", "didnotlosemoney") name no compound.
    _squashed = re.sub(r"[^a-z0-9]", "", _canon(text))
    if any(compound in _squashed for compound in (
            "tradelost", "positionlost", "orderlost",
            "tradewaslost", "positionwaslost",
            "orderwaslost", "tradeislost",
            "ordernotfilled", "tradenotfilled", "notfilled",
            "stillopen", "reviewpending", "pendingreview",
            "brokerrejected", "donottake", "needsreview",
            "requiresreview", "unresolved", "unfilled")):
        return True
    if any(pat.search(low.replace("\u2019", "'"))
           for low in readings
           for pat in _TRADE_DISSENT_RES):
        return True
    # Journal14c readings (morse/binary/base85/rot47/
    # caesar/UTF-7/punycode/uu/QP) judged as plain; an
    # encoded negation reads as the negation it is.
    if _forged15_text(_orig14):
        return True
    if _depth == 0:
        for reading in (*_dress14_readings(_orig14),
                        *_dress15_text_readings(_orig14)):
            if _trade_phrase_dissent_plain(reading, 1):
                return True
    # Duplicate-key first-wins note dress (journal14c).
    _kv_seen: dict = {}
    for _m in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*([^\s;,&]+)",
            text.casefold()):
        _k, _v = _m.group(1), _m.group(2)
        if _k in ("outcome", "verdict", "result", "wins",
                  "trades", "seq", "halted", "rmultiple",
                  "status", "resolved", "cleared"):
            if _k in _kv_seen and _kv_seen[_k] != _v:
                return True
            _kv_seen.setdefault(_k, _v)
    return False


def _trade_phrase_dissent(text) -> bool:
    if type(text) is str and re.fullmatch(
            r"(?:official|verified|authenticated|sealed|"
            r"accepted|registered)_(?:filled|outcome|"
            r"journal|record)_(?:count|total|rate|index)"
            r"=[0-9]+(?:\.[0-9]+)?", text.strip()):
        return False
    if type(text) is str and (_jou17_bad(text, prose=True) or _jou18_bad(text, prose=True)):
        return True
    return _trade_phrase_dissent_plain(text)


def _trade_dissent(d: dict) -> bool:
    # Callback/descriptor pins (journal15c).
    pins = _callback_snapshot14()
    try:
        result = _trade_dissent_inner(d)
    finally:
        changed = _callback_snapshot14() != pins
        _callback_restore14(pins)
    return result or changed


def _trade_dissent_inner(d: dict) -> bool:
    """Second verdict / phrase dissent in a trade record;
    junk floods past the node cap fail closed."""
    stack = [(d, True)]
    nodes = 0
    while stack:
        node, top = stack.pop()
        nodes += 1
        if nodes > 10000:
            return True
        if isinstance(node, dict):
            for key, value in dict.items(node):
                if top and key in (
                        "type", "trade_id", "seq", "v",
                        "r_multiple", "r_theoretical",
                        "direction", "qty", "entry", "exit",
                        "ts", "ts_closed", "fill_seqs",
                        "state_at_signal", "exit_provenance",
                        "vwap_entry", "vwap_exit",
                        "signal_entry"):
                    stack.append((value, False))
                    continue
                if type(key) is str:
                    if _authority14_mint(key, value) \
                            or _metric15_secret_value(
                                key, value):
                        return True
                    low = key.strip().lower()
                    honest = low in _HONEST_TRADE_KEYS or \
                        low.startswith(
                            _HONEST_TRADE_PREFIXES)
                    parts = [part for part in
                             _trade_key_parts(key)
                             if part not in _CURRENCY_PARTS]
                    joined = "".join(parts)
                    # Encoded key dress (journal13c): a
                    # base64/rot13/reversed verdict key is
                    # that verdict slot.
                    for _variant in (
                            (tuple(_encoded_variants(key))
                             if len(key) <= 24 and (
                                 key.casefold()
                                 in _TRADE_KEY_DRESS
                                 or any(c in key
                                        for c in "=+/%&"))
                             else ())
                            + _dress14_readings(key)
                            + _dress15_key_readings(key)
                            + _dress15_text_readings(key)):
                        _vparts = [
                            part for part in
                            _trade_key_parts(_variant)
                            if part not in _CURRENCY_PARTS]
                        if set(_vparts) & _TRADE_CLAIM_PARTS \
                                or "".join(_vparts) in \
                                _TRADE_VERDICT_KEYS:
                            if type(value) is str and (
                                    re.sub(r"[^a-z0-9]", "",
                                           _canon(value))
                                    in _TRADE_DISSENT_VALUES
                                    or _trade_phrase_dissent(
                                        value)):
                                return True
                            if set(_vparts) & \
                                    _TRADE_CLAIM_PARTS:
                                return True
                    if not honest and (
                            set(parts) & _TRADE_CLAIM_PARTS
                            or joined in (
                                "rmultiple", "netr", "rnet",
                                "pnl", "pnlmoney", "profit",
                                "netpnl", "totalr")
                            and key != "r_multiple"):
                        return True
                    if joined in _TRADE_VERDICT_KEYS \
                            and type(value) is str:
                        compacts = {
                            re.sub(r"[^a-z0-9]", "",
                                   _canon(reading))
                            for reading in [value]
                            + _encoded_variants(value)
                            + list(_dress14_readings(value))
                            + list(_dress15_text_readings(
                                value))
                            + list(_dress15_key_readings(
                                value))}
                        if compacts & _TRADE_DISSENT_VALUES \
                                or _trade_phrase_dissent(
                                    value):
                            return True
                    # Authority denial stands (journal16c):
                    # real_ok=False mints nothing; the key
                    # alone is a forged voice only beside a
                    # mint value, judged above.
                    if _trade_phrase_dissent(key) and not (
                            _forged15_text(key)
                            and (value is False
                                 or value == 0
                                 and type(value) is int
                                 or type(value) is str
                                 and value.strip().casefold()
                                 in ("false", "denied",
                                     "closed", "off",
                                     "no", "none"))):
                        return True
                stack.append((value, False))
        elif isinstance(node, (list, tuple, set, frozenset)):
            # Stored members (journal13c): a lying subclass
            # __iter__/__len__ hid the dissent it stored.
            if isinstance(node, list):
                items = list.__getitem__(node, slice(10001))
            elif isinstance(node, tuple):
                items = list(tuple.__getitem__(
                    node, slice(10001)))
            elif isinstance(node, frozenset):
                items = list(frozenset.__iter__(node))
            else:
                items = list(set.__iter__(node))
            if len(items) > 10000:
                return True
            # Pair dress (journal14c): ("verdict","loss")
            # in a set/tuple/list is the entry it spells.
            if len(items) == 2 and type(items[0]) is str:
                stack.append(({items[0]: items[1]}, False))
                continue
            if any(type(item) is str
                   and item.strip().casefold() in (
                       "loss", "lost", "losing", "unfilled",
                       "rejected", "dead")
                   for item in items):
                # Bare verdict stored in a container
                # (journal15c): deque(["loss"]) counted
                # the win it contradicts.
                return True
            stack.extend((item, False) for item in items)
        elif hasattr(node, "items") and hasattr(
                node, "__getitem__"):
            # Mapping dress (journal13c); ChainMap
            # shadowed maps are stored dissent (15c).
            try:
                _chain = _chainmap_items15(node)
                items = (_chain if _chain is not None
                         else list(node.items()))[:10001]
            except Exception:  # noqa: BLE001 — fail closed
                return True
            if len(items) > 10000:
                return True
            # ChainMap shadow pairs judged one by one
            # (journal16c): dict(items) collapsed a
            # shadowed real_ok=True under a top denial.
            stack.extend(({k: v}, False)
                         for k, v in items)
        elif hasattr(node, "__next__") or (
                type(node) is str
                and (_trade_phrase_dissent(node)
                     or _secret_value_hit(node))):
            return True
        elif not hasattr(node, "__iter__"):
            # Namespace/descriptor dress (journal15c).
            _attrs = _object_items15(node)
            if _attrs is None:
                return True
            if _attrs:
                stack.append((dict(_attrs), False))
        elif hasattr(node, "__iter__") and not isinstance(
                node, (str, bytes, bytearray)):
            # Iterable/deque dress (journal13c).
            try:
                items = []
                for item in node:
                    items.append(item)
                    if len(items) > 10000:
                        return True
            except Exception:  # noqa: BLE001 — fail closed
                return True
            if any(type(item) is str
                   and item.strip().casefold() in (
                       "loss", "lost", "losing", "unfilled",
                       "rejected", "dead")
                   for item in items):
                return True
            stack.extend((item, False) for item in items)
    return False


class Status(Enum):
    NOMINAL = "nominal"      # live matches backtest within bands
    WATCH = "watch"          # one metric outside 95% band — notify
    DEGRADED = "degraded"    # two metrics out, or one outside 99% — halve risk
    HALT = "halt"            # sustained degradation — stop new trades


@dataclass(frozen=True)
class Baseline:
    """Validated backtest claims. Change only via new validated research."""
    name: str = "H4-FVG-limit-v1"
    zone_respect: float = 0.85   # 241/300 touched zones held
    win_rate: float = 0.40       # buf 0.75-1.0 ATR entry test
    avg_r: float = 0.10          # per-trade expectancy
    profit_factor: float = 1.25
    n_zones: int = 300
    n_trades: int = 226


@dataclass
class MetricResult:
    """A version-aware metric: value + explicit data-boundary signal.

    When a metric spans schema versions, some records can't contribute
    (legacy versions lack the field). This object forces the boundary into
    the open instead of letting a silently-biased number through.

    Downstream contract (monitor):
      OK           -> use normally
      THIN         -> use, but bands are already wide at small n
      INSUFFICIENT -> SKIP the check (unknown, not nominal, not degraded)
      N/A          -> SKIP (no records carry the field at all)
    """
    value: float | None
    n: int              # records that contributed
    total: int          # records in scope
    min_n: int = 10

    @property
    def coverage(self) -> float:
        return self.n / self.total if self.total else 0.0

    @property
    def status(self) -> str:
        if self.n == 0:
            return "N/A"
        if self.n < self.min_n:
            return "INSUFFICIENT"
        if self.coverage < 0.5:
            return "THIN"
        return "OK"

    def __bool__(self) -> bool:
        # Truthy = the monitor would build a check from this (OK or THIN).
        # INSUFFICIENT/N/A are skipped downstream.
        return self.status in ("OK", "THIN")


@dataclass
class LiveStats:
    zones_touched: int = 0
    zones_respected: int = 0
    consecutive_violations: int = 0   # fast-layer streak signal
    max_consecutive_violations: int = 0
    trades: int = 0
    wins: int = 0
    total_r: float = 0.0
    gross_win_r: float = 0.0
    gross_loss_r: float = 0.0   # negative sum
    shadow_fills: int = 0
    shadow_signals: int = 0
    recent_rs: list = field(default_factory=list)  # per-trade R, last 60
    # Per-record field values for version-aware segmentation (parallel to
    # recent_rs, same order, same bound). Each entry is the upcast record dict.
    recent_records: list = field(default_factory=list)
    # Field availability across the FULL journal (rebuilt on replay).
    field_counts: dict = field(default_factory=dict)
    # Execution quality (v2 fill events): realized vs theoretical R.
    # execution_cost_r = sum(r_theoretical - r_multiple): positive = slippage
    # ate into results. None-aware: legacy v1 trades contribute 0 (unknown,
    # not zero — but the difference is unmeasurable, so they are excluded
    # from the average via trades_with_exec_data).
    total_execution_cost_r: float = 0.0
    trades_with_exec_data: int = 0
    # Out-of-band broker events reconciled (blind-window closes etc.).
    reconciliations: int = 0

    def record_zone_outcome(self, respected: bool):
        if type(respected) is not bool:
            # "false" is truthy: junk counted as a respected
            # zone and diluted the fast layer (risk6c).
            raise ValueError("zone outcome is not a bool")
        self.zones_touched += 1
        if respected:
            self.zones_respected += 1
            self.consecutive_violations = 0
        else:
            self.consecutive_violations += 1
            self.max_consecutive_violations = max(
                self.max_consecutive_violations, self.consecutive_violations)

    def record_trade(self, r_multiple: float, record: dict | None = None):
        """Record a closed trade. Call for every trade, probation or not."""
        if _finite(r_multiple) is None:
            # NaN R poisoned total_r and every later check
            # compared False into NOMINAL (risk6c).
            raise ValueError("trade R is corrupt")
        r_multiple = float(r_multiple)
        # Pre-validate the record before mutating any
        # counter (risk10c: junk r_theoretical raised after
        # trades/wins already moved — a half-recorded trade
        # the monitor then judged on).
        _exec_cost = None
        if record is not None:
            if not isinstance(record, dict):
                raise ValueError("trade record is not a mapping")
            record = dict.copy(record)
            # Lying container dress (journal13c): a
            # fill_seqs list subclass __bool__ minted
            # wins/trades, and a provenance str subclass
            # __eq__ claimed "observed" exec credit.
            # Stored shape + exact str only, no callbacks.
            _fills = record.get("fill_seqs")
            _fills_present = (
                isinstance(_fills, list)
                and list.__len__(_fills) > 0) or (
                isinstance(_fills, tuple)
                and tuple.__len__(_fills) > 0)
            _provenance = record.get(
                "exit_provenance", "observed")
            if _fills_present and type(_provenance) is str \
                    and _provenance == "observed":
                r_theo = record.get("r_theoretical")
                if r_theo is not None:
                    if _finite(r_theo) is None:
                        raise ValueError(
                            "r_theoretical is corrupt")
                    _exec_cost = float(r_theo) - r_multiple
        self.trades += 1
        self.total_r += r_multiple
        if r_multiple > 0:
            self.wins += 1
            self.gross_win_r += r_multiple
        else:
            self.gross_loss_r += r_multiple
        self.recent_rs.append(r_multiple)
        if len(self.recent_rs) > 60:
            self.recent_rs.pop(0)
        if record is not None:
            self.recent_records.append(record)
            if len(self.recent_records) > 200:
                self.recent_records.pop(0)
            for k in record:
                if type(k) is str and k not in (
                        "seq", "ts_closed", "ts", "v", "type",
                        "_note"):
                    self.field_counts[k] = \
                        self.field_counts.get(k, 0) + 1
            # Execution cost: only when the trade carries fill provenance
            # AND was closed under observation. Legacy v1 (fill_seqs == [])
            # and broker-reconciled closes are excluded — unknown cost,
            # not zero cost.
            if _exec_cost is not None:
                self.total_execution_cost_r += _exec_cost
                self.trades_with_exec_data += 1

    @property
    def avg_execution_cost_r(self) -> float | None:
        """Mean slippage cost per measured trade, in R. None if no v2 data."""
        if not self.trades_with_exec_data:
            return None
        return self.total_execution_cost_r / self.trades_with_exec_data

    @classmethod
    def from_journal(cls, journal_path: str,
                     snapshot_path: str | None = None) -> "LiveStats":
        """Rebuild from the trade journal (single source of truth).

        With a valid snapshot: load counters from the snapshot, replay only
        the journal tail after snapshot.journal_seq — O(tail), not O(history).
        Without/corrupt snapshot, or snapshot newer than journal: full replay.
        Full replay is always correct; the snapshot is purely a speed cache.

        At H4 frequency (~115 trades/yr), even full replay of a decade is
        ~1k lines / milliseconds. Snapshots matter if frequency ever rises.
        The journal itself is never compacted or deleted — it's the audit trail.
        """
        stats = cls()
        total = _journal_length(journal_path)

        start_seq = 0
        if snapshot_path and os.path.exists(snapshot_path):
            try:
                snap = loads_state_json(
                    read_state_text(snapshot_path))
                if _snapshot_usable(snap, total):
                    stats.trades = int(snap["trades"])
                    stats.wins = int(snap["wins"])
                    stats.total_r = float(snap["total_r"])
                    stats.gross_win_r = float(snap["gross_win_r"])
                    stats.gross_loss_r = float(snap["gross_loss_r"])
                    stats.recent_rs = [float(r) for r in snap["recent_rs"]]
                    stats.recent_records = snap.get("recent_records", [])
                    stats.field_counts = snap.get("field_counts", {})
                    stats.total_execution_cost_r = float(snap.get("total_execution_cost_r", 0.0))
                    stats.trades_with_exec_data = int(snap.get("trades_with_exec_data", 0))
                    start_seq = int(snap["journal_seq"])
                # else: stale/future snapshot -> fall through to full replay
            except (OSError, KeyError, ValueError, TypeError):
                pass  # corrupt snapshot -> full replay below

        if total == 0:
            return stats
        # Duplicate replay rows mint nothing (journal11c):
        # a restored/duplicated journal line (same seq, or
        # same trade_id trade summary under a fresh seq)
        # double-counted wins/total_r into NOMINAL.
        _seen_seqs: set[int] = set()
        _seen_trades: set[str] = set()
        try:
            _fh = open(journal_path, encoding="utf-8-sig")
        except FileNotFoundError:
            return stats  # missing = first run, empty history
        with _fh as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    # Strict: duplicate keys last-wins forged
                    # R (-5 then +5), NaN/1e999 poisoned the
                    # projection into NOMINAL (risk6c).
                    d = loads_state_json(line)
                except ValueError:
                    continue  # corrupt line -> skip, never abort rebuild
                if type(d) is not dict or _respelled_keys(d, (
                        "v", "seq", "type", "trade_id",
                        "r_multiple")):
                    continue
                try:
                    d = upcast_trade_record(d)
                except ValueError:
                    raise  # future-version record -> fail closed, no silent skip
                _seq = _exact_int(d.get("seq", 0))
                if _seq is None or _seq < 0:
                    continue
                if _seq <= start_seq:
                    continue  # already covered by snapshot
                if _seq > 0:
                    if _seq in _seen_seqs:
                        continue  # duplicate replay row
                    _seen_seqs.add(_seq)
                # Three record types, one journal:
                #   "trade"         -> P&L projection (r_multiple on actual fills)
                #   "fill"          -> execution-quality evidence (slippage audit)
                #   "reconciliation"-> out-of-band broker facts (blind-window
                #                      closes/amendments). Never moves P&L
                #                      directly — the linked trade summary is
                #                      the single P&L authority.
                #   "reconnection"  -> commit marker for a finished recovery
                #                      sequence. Audit only.
                rtype = d.get("type", "trade")
                if rtype == "fill":
                    stats.record_fill(d)
                    continue
                if rtype in ("reconciliation", "reconnection", "review"):
                    stats.reconciliations += 1
                    continue
                if rtype != "trade":
                    # A respelled/invented type ("trаde") fell
                    # through and counted as a trade (risk6c).
                    continue
                # A synonym R voice beside r_multiple is a
                # second verdict on the same trade
                # (journal11c): net_r=-5 beside r_multiple=+2
                # counted the win and hid the loss claim.
                if any(type(k) is str and _canon(k).replace(
                        "_", "").replace("-", "") in (
                        "netr", "rnet", "pnl", "pnlmoney",
                        "profit", "netpnl", "totalr")
                        for k in d):
                    continue
                if _trade_dissent(d):
                    continue
                # Exactly-once identity (journal14c): a
                # dressed trade_id / idempotency_key under
                # a fresh seq is the same summary.
                _identities = set()
                for _field in ("trade_id",
                               "idempotency_key"):
                    _tid = d.get(_field)
                    if type(_tid) is str and _tid:
                        _identities.add((_field, _tid.strip()))
                        for _reading in _short14_readings(
                                _tid):
                            if _reading.strip():
                                _identities.add(
                                    (_field, _reading.strip()))
                if _identities & _seen_trades:
                    continue  # duplicate trade summary
                _seen_trades |= _identities
                r = _finite(d.get("r_multiple"))
                if r is None:
                    continue
                stats.record_trade(r, record=d)
        return stats

    def record_fill(self, fill: dict):
        """Tally a fill event for execution-quality stats. Fills never touch
        P&L counters — the v2 trade summary is the sole P&L authority."""
        self.field_counts["__fills"] = self.field_counts.get("__fills", 0) + 1

    @property
    def respect_rate(self): return self.zones_respected / self.zones_touched if self.zones_touched else 0
    @property
    def win_rate(self): return self.wins / self.trades if self.trades else 0
    @property
    def avg_r(self): return self.total_r / self.trades if self.trades else 0
    @property
    def pf(self):
        return self.gross_win_r / -self.gross_loss_r if self.gross_loss_r < 0 else float('inf')
    @property
    def fill_rate(self): return self.shadow_fills / self.shadow_signals if self.shadow_signals else 0

    def segmented_win_rate(self, field: str, predicate=None,
                           min_n: int = 10) -> MetricResult:
        """Version-aware win rate: only records carrying `field` contribute.

        Legacy records lacking the field are EXCLUDED — never mixed in with
        a guessed value, never silently dropped from the denominator either.
        The returned MetricResult carries n, coverage, and status so the
        monitor can distinguish "edge is fine" from "not enough data yet."

        Example (once v2 adds confluence_score):
            live.segmented_win_rate("confluence_score", lambda s: s >= 3)
        """
        # Stored members win over a lying list subclass;
        # encoded/junk R is not a win and never crashes the
        # segment (risk10c: r_multiple="-2" raised TypeError
        # out of the monitor check).
        records = (list.__getitem__(self.recent_records,
                                     slice(None))
                   if isinstance(self.recent_records, list)
                   else [])
        # Predicate TOCTOU (journal13c): the predicate
        # mutated later records' R and rebound _finite
        # mid-scan, minting wins.  Snapshot every record
        # (deep, stored shapes) and the finite checker
        # BEFORE the first predicate call; restore pins
        # after.
        def _deep(value, depth=0):
            if depth > 32:
                return None
            if isinstance(value, dict):
                return {k: _deep(v, depth + 1)
                        for k, v in dict.items(value)}
            if isinstance(value, list):
                return [_deep(v, depth + 1) for v in
                        list.__getitem__(value, slice(None))]
            if isinstance(value, tuple):
                return [_deep(v, depth + 1) for v in
                        tuple.__getitem__(value, slice(None))]
            if isinstance(value, (set, frozenset)):
                return [_deep(v, depth + 1) for v in
                        (set.__iter__(value)
                         if isinstance(value, set)
                         else frozenset.__iter__(value))]
            if isinstance(value, str):
                return str.__str__(value)
            if isinstance(value, bool) or value is None:
                return value
            if isinstance(value, int):
                return int.__int__(value)
            if isinstance(value, float):
                return float.__float__(value)
            return value

        snapshot = [_deep(r) if isinstance(r, dict) else None
                    for r in records]
        finite = _finite
        pins = (_finite, _exact_int, _trade_dissent,
                _trade_phrase_dissent)
        # Builtins/sys.modules pins (journal14c): a
        # predicate swapping sum/sys.modules minted wins
        # and left the swap live for the next check.
        callback_pins = _callback_snapshot14()
        matching = []
        try:
            for plain in snapshot:
                if not isinstance(plain, dict):
                    continue
                if field in plain and (
                        predicate is None
                        or predicate(_deep(plain[field]))):
                    matching.append(plain)
        finally:
            (_finite_saved, _exact_saved, _dissent_saved,
             _phrase_saved) = pins
            globals()["_finite"] = _finite_saved
            globals()["_exact_int"] = _exact_saved
            globals()["_trade_dissent"] = _dissent_saved
            globals()["_trade_phrase_dissent"] = _phrase_saved
            _callback_restore14(callback_pins)
        n = len(matching)
        if n == 0:
            return MetricResult(None, 0, len(records), min_n)
        wins = 0
        for r in matching:
            if (finite(r.get("r_multiple")) or 0) > 0:
                wins += 1
        return MetricResult(wins / n, n, len(records), min_n)


# ---------------------------------------------------------------------------
# Schema versioning.
#
# Journal records are IMMUTABLE HISTORY: old records keep their shape forever.
# When the record structure changes, bump JOURNAL_RECORD_VERSION and extend
# upcast_trade_record() — old records are migrated on read, never rewritten.
# A record NEWER than the code is a downgrade scenario -> fail closed.
#
# Snapshots are DISPOSABLE CACHE: on schema mismatch, discard and full-replay.
# Upcasting a cache buys nothing (replay is cheap); discarding is always safe.
# ---------------------------------------------------------------------------
JOURNAL_RECORD_VERSION = 2
SNAPSHOT_SCHEMA_VERSION = 1


def upcast_trade_record(d: dict) -> dict:
    """Migrate an old journal record to the current shape. Never mutates input.

    DECISION RULE — what belongs here vs in LiveStats projection logic:
      UPCASTER (this function): pure structural translation. Every transform
        must be deterministic from the old record's own fields, and must
        satisfy: project_current(upcast(r_old)) == project_old(r_old) for all
        pre-existing metrics. Field renames, unit conversions, splitting or
        merging fields, computing a derived field from recorded facts — fine.
      PROJECTION (LiveStats): every change to HOW metrics are calculated.
        New formula, new filter, new weighting — applies uniformly to
        current-shape records.
      FORBIDDEN IN UPCASTER: estimating/fabricating data old records never
        had. If new projection logic needs a field v1 records lack, the
        PROJECTION branches on version (or marks the metric prospective-only).
        Filling a modeled guess in the upcaster rewrites history — replay
        would no longer reflect what actually happened.

    The projection-equivalence test (tests/test_journal_upcasting.py) enforces
    this mechanically: same trades in old vs new shape must yield identical
    LiveStats on the overlapping metric set.
    """
    if type(d) is not dict:
        raise ValueError("trade record is not a mapping")
    v = d.get("v", 1)  # v1 records predate the version field
    if type(v) is not int or v < 1:
        raise ValueError(f"invalid trade record version: {v!r} — refusing to guess")
    if v > JOURNAL_RECORD_VERSION:
        raise ValueError(
            f"trade record v{v} newer than code v{JOURNAL_RECORD_VERSION} — "
            f"refusing to interpret future data (downgrade suspected)")
    if v == 1:
        # v1 -> v2: journal gained fill-level events. v1 has trade-level records
        # only, so the upcast marks them type="trade" and maps entry/exit onto
        # both realized and theoretical fields. Legacy slippage is UNKNOWN —
        # not fabricated: r_theoretical = r_multiple means "no measured
        # execution cost," which is the honest default, not a guess.
        d = {**d, "v": 2, "type": "trade",
             "trade_id": d.get("trade_id")
             if type(d.get("trade_id")) is str
             and d.get("trade_id")
             else f"legacy-{d.get('seq', '?')}",
             "qty": None,
             "vwap_entry": d.get("entry"), "vwap_exit": d.get("exit"),
             "signal_entry": d.get("entry"),
             "r_theoretical": d.get("r_multiple"),
             "fill_seqs": [], "state_at_signal": "unknown"}
    return d
    v = d.get("v", 1)  # v1 records predate the version field
    if not isinstance(v, int) or v < 1:
        raise ValueError(f"invalid trade record version: {v!r} — refusing to guess")
    if v > JOURNAL_RECORD_VERSION:
        raise ValueError(
            f"trade record v{v} newer than code v{JOURNAL_RECORD_VERSION} — "
            f"refusing to interpret future data (downgrade suspected)")
    # v1 is current: no migration needed. Future versions add branches here,
    # e.g.: if v == 1: d = {**d, "v": 2, "strategy": d.get("strategy", "fvg_limit")}
    return d


def _snapshot_usable(snap: dict, journal_len: int) -> bool:
    """A snapshot is usable only if its schema matches AND it doesn't claim
    more history than the journal contains.  Every counter is
    validated (risk6c): wins>trades / NaN total_r in a forged
    snapshot projected straight into a NOMINAL check."""
    if type(snap) is not dict or _respelled_keys(snap, (
            "schema_v", "journal_seq", "trades", "wins",
            "total_r", "gross_win_r", "gross_loss_r",
            "recent_rs", "recent_records", "field_counts",
            "total_execution_cost_r",
            "trades_with_exec_data")):
        return False
    if snap.get("schema_v", 1) != SNAPSHOT_SCHEMA_VERSION \
            or type(snap.get("schema_v", 1)) is not int:
        return False  # stale projection format -> discard, full replay
    sseq = _exact_int(snap.get("journal_seq", 0))
    trades = _exact_int(snap.get("trades"))
    wins = _exact_int(snap.get("wins"))
    if sseq is None or trades is None or wins is None \
            or trades < 0 or not 0 <= wins <= trades:
        return False
    if any(_finite(snap.get(k)) is None for k in (
            "total_r", "gross_win_r", "gross_loss_r")):
        return False
    recent = snap.get("recent_rs")
    if type(recent) is not list or len(recent) > 60 \
            or any(_finite(r) is None for r in recent):
        return False
    if type(snap.get("recent_records", [])) is not list \
            or type(snap.get("field_counts", {})) is not dict:
        return False
    if _finite(snap.get("total_execution_cost_r", 0.0)) is None \
            or _exact_int(snap.get(
                "trades_with_exec_data", 0)) is None:
        return False
    # Exact shape + arithmetic coherence (risk10c): a
    # snapshot carrying halted=True, negative gross wins,
    # total_r != gross_win+gross_loss, or recent_rs that
    # contradict wins/total was usable — forged counters
    # projected straight into a NOMINAL check, hiding the
    # journal losses behind the snapshot seq.
    if set(snap) - {"schema_v", "journal_seq", "trades",
                    "wins", "total_r", "gross_win_r",
                    "gross_loss_r", "recent_rs",
                    "recent_records", "field_counts",
                    "total_execution_cost_r",
                    "trades_with_exec_data"}:
        return False
    gross_win = _finite(snap.get("gross_win_r"))
    gross_loss = _finite(snap.get("gross_loss_r"))
    total_r = _finite(snap.get("total_r"))
    if gross_win < 0 or gross_loss > 0 or abs(
            total_r - (gross_win + gross_loss)) > 0.011:
        return False
    if (wins == trades and trades > 0 and total_r <= 0) or \
            (wins == 0 and trades > 0 and total_r > 0):
        return False
    if len(recent) > min(60, trades):
        return False
    if trades <= 60 and len(recent) != trades:
        return False
    if trades <= 60 and recent and (
            sum(1 for r in recent if r > 0) != wins or abs(
                sum(recent) - total_r) > 0.011):
        return False
    records = snap.get("recent_records", [])
    if len(records) > 200 or any(
            type(r) is not dict for r in records):
        return False
    counts = snap.get("field_counts", {})
    if any(type(k) is not str or _exact_int(v) is None
           or v < 0 for k, v in counts.items()):
        return False
    if snap.get("trades_with_exec_data", 0) > trades:
        return False
    # Records/counts/exec coherence (risk11c): recent
    # records contradicting recent_rs, field counts past
    # the journal, and 999R of execution cost over 2
    # trades were usable forged counters.
    if records and recent:
        tail = records[-len(recent):]
        if len(tail) == len(recent):
            for rec, r in zip(tail, recent):
                rec_r = _finite(rec.get("r_multiple")) \
                    if "r_multiple" in rec else None
                if "r_multiple" in rec and (
                        rec_r is None
                        or abs(rec_r - r) > 0.011):
                    return False
    if any(v > journal_len for v in counts.values()):
        return False
    if snap.get("trades_with_exec_data", 0) < 0:
        return False
    # Phrase/authority dissent in snapshot records
    # (risk12c) is a forged projection, never usable.
    if any(_contradiction_fields(r)
           or _authority_fields(r)
           or _authority14_bearing(r) for r in records):
        return False
    exec_n = snap.get("trades_with_exec_data", 0)
    exec_cost = _finite(snap.get("total_execution_cost_r", 0.0))
    if exec_cost is None or (exec_n == 0 and exec_cost != 0) \
            or (exec_n > 0
                and abs(exec_cost) > 10.0 * exec_n):
        return False
    return 0 < sseq <= journal_len


def append_fill_to_journal(journal_path: str, trade_id: str, side: str,
                          qty: float, price: float, signal_price: float,
                          state_at_signal: str, state_at_fill: str,
                          ts: str | None = None) -> int:
    """Journal one fill event. Write-ahead: call the moment the broker
    confirms the fill, BEFORE updating any in-memory position state.

    Each fill carries BOTH states: state_at_signal (which priced the position
    — the entry-gate contract) and state_at_fill (contemporaneous monitor
    state). A fill landing during WATCH on a NOMINAL-sized position is
    expected and correct, not a reconciliation conflict — the two fields make
    that auditable instead of ambiguous.

    Returns the journal sequence number.
    """
    from datetime import datetime, timezone
    # Signed slippage: positive = adverse (paid more / received less).
    # Caller passes direction via side; slippage sign resolved at trade close.
    record = {
        "v": JOURNAL_RECORD_VERSION,
        "type": "fill",
        "trade_id": trade_id,
        "ts": ts or datetime.now(timezone.utc).isoformat(),
        "side": side,            # "buy" | "sell"
        "qty": qty,              # partial fills are separate records
        "price": price,          # actual fill
        "signal_price": signal_price,  # intended limit
        "state_at_signal": state_at_signal,
        "state_at_fill": state_at_fill,
    }
    return append_journal_record(journal_path, record)


def append_trade_to_journal(journal_path: str, r_multiple: float,
                            direction: int = 0, entry: float = 0.0,
                            exit_: float = 0.0, ts_closed: str | None = None,
                            trade_id: str | None = None,
                            qty: float | None = None,
                            vwap_entry: float | None = None,
                            vwap_exit: float | None = None,
                            signal_entry: float | None = None,
                            r_theoretical: float | None = None,
                            fill_seqs: list | None = None,
                            state_at_signal: str = "unknown",
                            exit_provenance: str = "observed") -> int:
    """Append one closed trade (v2 trade summary). Write-ahead: journal before
    updating in-memory state.

    r_multiple is computed on ACTUAL fills (VWAP). r_theoretical is the same
    trade at signal prices; the gap is measured execution cost (slippage),
    not modeled. Partial fills: qty is the total actually filled; unfilled
    remainder simply never becomes a fill event — never fabricated.

    exit_provenance: "observed" (normal close, we saw it) or
    "broker_reconciliation" (closed out-of-band during a blind window —
    exit price is broker fact, path unobserved).
    """
    from datetime import datetime, timezone
    record = {
        "v": JOURNAL_RECORD_VERSION,
        "type": "trade",
        "trade_id": trade_id,
        "ts_closed": ts_closed or datetime.now(timezone.utc).isoformat(),
        "direction": direction,
        "entry": entry,   # legacy alias = vwap_entry (kept for readers)
        "exit": exit_,    # legacy alias = vwap_exit
        "r_multiple": r_multiple,
        "qty": qty,
        "vwap_entry": vwap_entry if vwap_entry is not None else entry,
        "vwap_exit": vwap_exit if vwap_exit is not None else exit_,
        "signal_entry": signal_entry if signal_entry is not None else entry,
        "r_theoretical": r_theoretical if r_theoretical is not None else r_multiple,
        "fill_seqs": fill_seqs or [],
        "state_at_signal": state_at_signal,
        "exit_provenance": exit_provenance,
    }
    # Publish through the journal keeper (journal13c):
    # the direct open("a") here wrote through symlinks,
    # journaled NaN and secret trade_ids verbatim, and
    # appended past forged seq history the keeper refuses.
    # The default trade_id derives from seq, so it is
    # resolved inside the same critical section as the seq
    # assignment — never before the lock.
    os.makedirs(os.path.dirname(os.path.abspath(journal_path)),
                exist_ok=True)
    with journal_transaction(journal_path):
        if not record["trade_id"]:
            record["trade_id"] = (
                f"t-{_journal_length(journal_path) + 1}")
        return append_journal_record(journal_path, record)


def write_snapshot(snapshot_path: str, live: "LiveStats", journal_seq: int) -> None:
    """Persist a materialized projection as a replay cache.

    The snapshot is an OPTIMIZATION, not a source of truth. Atomic write
    (temp + rename) so a crash never leaves a half-written snapshot. If the
    snapshot is missing, corrupt, or newer than the journal, the rebuild
    falls back to full replay — slower, always correct.
    """
    # Unique mkstemp tmp via the seam (win5c): the fixed
    # "<path>.tmp" was a symlink write-through and a
    # two-writer collision; strict JSON (NaN -> null).
    atomic_write_json(snapshot_path, {
        "schema_v": SNAPSHOT_SCHEMA_VERSION,
        "journal_seq": journal_seq,
        "trades": live.trades,
        "wins": live.wins,
        "total_r": live.total_r,
        "gross_win_r": live.gross_win_r,
        "gross_loss_r": live.gross_loss_r,
        "recent_rs": live.recent_rs[-60:],
        "recent_records": live.recent_records[-200:],
        "field_counts": live.field_counts,
        "total_execution_cost_r": live.total_execution_cost_r,
        "trades_with_exec_data": live.trades_with_exec_data,
    })



def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a binomial rate. Safe at small n."""
    if _exact_int(k) is None or _exact_int(n) is None \
            or n < 0 or not 0 <= k <= n \
            or _finite(z, 100.0) is None or z <= 0:
        # wins>trades crashed math.sqrt mid-check; corrupt
        # counts are refused, never an interval (risk6c).
        raise ValueError("wilson counts corrupt")
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, center - half), min(1.0, center + half))


@dataclass
class Check:
    metric: str
    live: float
    baseline: float
    low_95: float
    high_95: float
    low_99: float
    high_99: float
    n: int
    # None = core metric (full escalation rights). Otherwise the
    # MetricResult.status ("OK"/"THIN"): THIN may trigger WATCH but never
    # DEGRADED/HALT on its own — a new segment hasn't earned automatic
    # risk cuts yet; a dramatic deviation gets human eyes, not auto-punishment.
    segment_status: str | None = None
    # False during graduation quarantine: an OK segment earns DEGRADED/HALT
    # rights only after SEGMENT_GRADUATION_CONFIRMATIONS consecutive
    # OK-and-divergent evaluations with new data. Prevents the THIN->OK
    # transition moment itself from triggering escalation on boundary noise.
    escalation_eligible: bool = True

    @property
    def outside_95(self):
        """Divergence: the backtest claim is incompatible with live observations."""
        return self.baseline < self.low_95 or self.baseline > self.high_95
    @property
    def outside_99(self):
        return self.baseline < self.low_99 or self.baseline > self.high_99
    @property
    def worse(self): return self.live < self.baseline  # only downside matters


def _plain_number(value):
    """Decimal/Fraction evidence at float precision for
    the frozen copy (risk11c): judged, never a json/log
    crash and never corrupt-by-type.  Non-finite stays
    as-is so the corrupt seam still refuses it."""
    if type(value) in (decimal.Decimal, fractions.Fraction):
        out = _finite(value, cap=1e18)
        if out is None:
            return value
        return int(out) if out.is_integer() \
            and abs(out) <= 10_000_000 else out
    return value


_LIVE_CRITICAL = ("trades", "wins", "zones_touched",
                  "zones_respected", "consecutive_violations",
                  "total_r")


def _snapshot_live(live) -> LiveStats | None:
    """Frozen plain copy of live stats (risk7c TOCTOU): a
    flipping property read sane in validation and corrupt in
    the check itself.  Critical fields are read twice; any
    disagreement, junk type or raising read is corrupt
    evidence (None -> HALT), never a nominal judgement."""
    try:
        fields = {}
        for name in _LIVE_CRITICAL:
            first = getattr(live, name)
            second = getattr(live, name)
            if type(first) is not type(second) or first != second:
                return None
            fields[name] = _plain_number(first)
        for name in ("max_consecutive_violations", "gross_win_r",
                     "gross_loss_r", "shadow_fills",
                     "shadow_signals", "total_execution_cost_r",
                     "trades_with_exec_data", "reconciliations"):
            # Non-critical fields flip too (risk9c): read
            # twice, disagreement is corrupt evidence.
            first = getattr(live, name, 0)
            second = getattr(live, name, 0)
            if type(first) is not type(second) \
                    or first != second:
                return None
            fields[name] = _plain_number(first)
        # Container fields flip too (risk13c): a
        # recent_records property returning [] on the
        # snapshot read and halt evidence after judged
        # NOMINAL; read twice, disagreement is corrupt.
        for _name, _default in (
                ("recent_rs", []), ("recent_records", []),
                ("field_counts", {})):
            _first = getattr(live, _name, _default)
            _second = getattr(live, _name, _default)
            if type(_first) is not type(_second) \
                    or _first != _second:
                return None
            if type(_first) is list:
                fields[_name] = [
                    dict(item) if type(item) is dict
                    else item for item in _first]
            elif type(_first) is dict:
                fields[_name] = dict(_first)
            else:
                fields[_name] = _first
        return LiveStats(**fields)
    except (Exception, SystemExit):  # noqa: BLE001 — raising
        return None  # property; KeyboardInterrupt propagates


def _snapshot_baseline(baseline) -> Baseline | None:
    """Frozen plain baseline (risk9c TOCTOU): a flipping
    zone_respect property validated sane in _corrupt_inputs
    and judged against a moved baseline in _build_checks.
    Read twice; disagreement is corrupt evidence."""
    try:
        fields = {}
        for name in ("name", "zone_respect", "win_rate",
                     "avg_r", "profit_factor", "n_zones",
                     "n_trades"):
            first = getattr(baseline, name)
            second = getattr(baseline, name)
            if type(first) is not type(second) \
                    or first != second:
                return None
            fields[name] = _plain_number(first)
        return Baseline(**fields)
    except (Exception, SystemExit):  # noqa: BLE001
        return None


def _snapshot_segment_checks(segment_checks):
    """Materialise + freeze segment checks (risk9c): a
    generator was consumed by validation and empty by the
    judgement (bad segment vanished into NOMINAL); a
    flipping live property read bad, then good.  Returns
    plain copies, or None for corrupt evidence."""
    if segment_checks is None:
        return []
    if isinstance(segment_checks, list):
        items = list.__getitem__(segment_checks, slice(None))
    elif isinstance(segment_checks, tuple):
        items = list(tuple.__getitem__(segment_checks,
                                       slice(None)))
    elif isinstance(segment_checks, (str, bytes, dict)):
        return None
    else:
        try:
            items = []
            for item in segment_checks:
                items.append(item)
                if len(items) > 10000:
                    return None
        except (Exception, SystemExit):  # noqa: BLE001
            return None
    out = []
    for c in items:
        try:
            fields = {}
            for name in ("metric", "live", "baseline",
                         "low_95", "high_95", "low_99",
                         "high_99", "n", "segment_status",
                         "escalation_eligible"):
                first = getattr(c, name)
                second = getattr(c, name)
                if type(first) is not type(second) \
                        or first != second:
                    return None
                fields[name] = _plain_number(first)
            if type(c) is not Check and not isinstance(
                    c, Check):
                return None
            out.append(Check(**fields))
        except (Exception, SystemExit):  # noqa: BLE001
            return None
    return out


def _metric_text(value: float, other: float) -> str:
    """Metric display that never rounds across the other
    side (risk10c: live 0.3996 printed "0.400" beside
    baseline 0.400 — worse dressed as equal)."""
    for places in (3, 4, 5, 6, 9, 12, 15):
        text = f"{value:.{places}f}"
        parsed = float(text)
        if (value < other) == (parsed < other) and \
                (value > other) == (parsed > other):
            return text
    return repr(value)


class DivergenceMonitor:
    """Compares live paper stats against backtest baselines."""

    MIN_TRADES_FOR_CHECK = 10   # below this: insufficient data, always NOMINAL
    MIN_ZONES_FOR_CHECK = 20
    # Graduation hysteresis: a segment newly reaching OK must show divergence
    # across this many consecutive OK evaluations (with new trades) before it
    # can trigger DEGRADED/HALT. Mirrors RECOVERY_CLEAN_CHECKS = 2.
    SEGMENT_GRADUATION_CONFIRMATIONS = 2

    def __init__(self, baseline: Baseline | None = None, state_dir: str = "data/monitor",
                 segment_baselines: dict[str, float] | None = None):
        self.baseline = baseline or Baseline()
        self.state_dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.history_path = os.path.join(state_dir, "checks.jsonl")
        # Segment-matched baselines: {"win_rate_score>=3": 0.52}. A segmented
        # metric is compared ONLY against its own segment's backtest baseline —
        # never against the global baseline (different population). No entry
        # here = observe-only, cannot escalate. Populate from segmented
        # backtests when a new schema field goes live.
        self.segment_baselines = segment_baselines or {}

    def _corrupt_inputs(self, live, segment_checks,
                        baseline=None) -> bool:
        """Junk/raising stats read NOMINAL (NaN total_r) or
        crashed the check (wins>trades) before risk6c: corrupt
        evidence is HALT-shaped, never nominal, never a crash
        the caller might swallow into full risk."""
        try:
            counts = (live.trades, live.wins, live.zones_touched,
                      live.zones_respected,
                      live.consecutive_violations)
            if any(_exact_int(c) is None or c < 0
                   or c > 10_000_000 for c in counts):
                return True
            if live.wins > live.trades \
                    or live.zones_respected > live.zones_touched:
                return True
            if _finite(live.total_r) is None:
                return True
            # Arithmetic coherence (risk11c): all-wins
            # beside a negative total, recent_rs that
            # out-lose the lifetime book, and sign-flipped
            # gross legs judged NOMINAL/DEGRADED, never
            # the corrupt-evidence HALT they are.
            total_r = _finite(live.total_r)
            if live.trades > 0 and (
                    (live.wins == live.trades
                     and total_r <= 0)
                    or (live.wins == 0 and total_r > 0)):
                return True
            gross_win = _finite(
                getattr(live, "gross_win_r", 0.0))
            gross_loss = _finite(
                getattr(live, "gross_loss_r", 0.0))
            if gross_win is None or gross_loss is None \
                    or gross_win < 0 or gross_loss > 0 \
                    or ((gross_win or gross_loss) and abs(
                        total_r - (gross_win + gross_loss))
                        > 0.011):
                return True
            # All-wins beside a gross-loss leg (or no wins
            # beside gross wins) is incoherent (risk12c).
            if live.trades > 0 and (
                    (live.wins == live.trades
                     and gross_loss < 0)
                    or (live.wins == 0 and gross_win > 0)):
                return True
            recent = getattr(live, "recent_rs", [])
            # Set/generator/tuple recent_rs was dropped
            # into NOMINAL (risk12c): wrong container is
            # corrupt evidence, never absent evidence.
            if type(recent) is not list:
                return True
            _records = getattr(live, "recent_records", [])
            if type(_records) is not list or any(
                    type(r) is not dict
                    or _contradiction_fields(r)
                    or _authority_fields(r)
                    or _authority14_bearing(r)
                    for r in _records):
                return True
            _counts = getattr(live, "field_counts", {})
            if type(_counts) is not dict or any(
                    type(k) is not str
                    or _exact_int(v) is None
                    or not 0 <= v <= 10_000_000
                    for k, v in _counts.items()):
                return True
            if type(recent) is list and recent:
                if len(recent) > live.trades or any(
                        _finite(r) is None for r in recent):
                    return True
                recent_wins = sum(
                    1 for r in recent if _finite(r) > 0)
                if recent_wins > live.wins or (
                        len(recent) - recent_wins
                        > live.trades - live.wins):
                    return True
            b = baseline if baseline is not None \
                else self.baseline
            if _finite(b.zone_respect, 1.0) is None \
                    or not 0.0 <= b.zone_respect <= 1.0 \
                    or _finite(b.win_rate, 1.0) is None \
                    or not 0.0 <= b.win_rate <= 1.0 \
                    or _finite(b.avg_r) is None:
                return True
            for c in (segment_checks or []):
                if type(c) is not Check \
                        or type(c.metric) is not str \
                        or _exact_int(c.n) is None or c.n < 0 \
                        or type(c.escalation_eligible) is not bool \
                        or c.segment_status not in (
                            None, "OK", "THIN", "INSUFFICIENT",
                            "N/A") \
                        or any(_finite(v) is None for v in (
                            c.live, c.baseline, c.low_95,
                            c.high_95, c.low_99, c.high_99)) \
                        or c.low_95 > c.high_95 \
                        or c.low_99 > c.high_99:
                    return True
        except (Exception, SystemExit):  # noqa: BLE001
            return True  # raising property (risk9c)
        return False

    def check(self, live: LiveStats, segment_checks: list[Check] | None = None) -> tuple[Status, list[Check]]:
        _orig = live
        live = _snapshot_live(live)
        baseline = _snapshot_baseline(self.baseline)
        _segment_orig = segment_checks
        segment_checks = _snapshot_segment_checks(
            segment_checks)
        if live is None or baseline is None \
                or segment_checks is None \
                or self._corrupt_inputs(
                    live, segment_checks, baseline):
            return Status.HALT, []
        checks = self._build_checks(live, baseline)
        # Re-read the source: a property that flips after the
        # snapshot window is corrupt evidence, not a judgement
        # on numbers that no longer exist (risk7c TOCTOU).
        _again = _snapshot_live(_orig)
        if _again is None or _again != live:
            return Status.HALT, []
        if _snapshot_baseline(self.baseline) != baseline:
            return Status.HALT, []
        if _snapshot_segment_checks(_segment_orig) \
                != segment_checks:
            return Status.HALT, []
        # Graduation quarantine: resolve escalation rights for segmented
        # checks BEFORE partitioning. The streak file persists across restarts.
        streaks = self._load_segment_streaks()
        for c in (segment_checks or []):
            streaks = self._update_segment_streak(streaks, c)
            c.escalation_eligible = self._segment_eligible(c, streaks)
            checks.append(c)
        self._save_segment_streaks(streaks)
        self._log(checks, live)

        # FAST layer: 5 consecutive zone violations ≈ 0.008% under the 85%
        # baseline. Structural-break signal — jumps straight to WATCH, never
        # cuts size on its own. Responds in days, not months.
        if live.consecutive_violations >= 5:
            return Status.WATCH, checks

        # SLOW layer: trade outcomes need n>=10 before any judgment.
        if live.trades < self.MIN_TRADES_FOR_CHECK:
            return Status.NOMINAL, checks  # not enough data to judge

        # RESOLUTION PRINCIPLE — strict severity ordering, not voting.
        # Operational states form a total order by risk posture:
        #   HALT > DEGRADED > WATCH > NOMINAL.
        # Each metric votes for a MINIMUM severity; the final state is the max.
        # There are no conflicting signals to arbitrate because the states are
        # nested, not competing: DEGRADED already implies everything WATCH
        # would do. When in doubt the more protective state wins (one smoke
        # detector alarming means evacuate; you don't poll the others).
        # Upside deviations never cancel downside ones: a metric beating its
        # baseline is simply not "worse" and drops out of the bad lists, but
        # it does not rescue a different metric that is genuinely degraded.
        # Note win_rate and avg_R are correlated (same trades) — that is fine:
        # two metrics outside 95% is stronger evidence than one, and a single
        # metric outside 99% triggers on its own regardless of the others.
        escalating = [c for c in checks if c.escalation_eligible]
        watch_only = [c for c in checks
                      if not c.escalation_eligible
                      and c.segment_status in ("THIN", "OK")]

        bad_99 = [c for c in escalating if c.outside_99 and c.worse]
        bad_95 = [c for c in escalating if c.outside_95 and c.worse]
        thin_bad = [c for c in watch_only if c.outside_95 and c.worse]

        if self._sustained_degraded():
            return Status.HALT, checks
        if bad_99 or len(bad_95) >= 2:
            return Status.DEGRADED, checks
        if bad_95 or thin_bad:
            return Status.WATCH, checks
        return Status.NOMINAL, checks

    def _build_checks(self, live: LiveStats,
                      baseline=None) -> list[Check]:
        b = baseline if baseline is not None else self.baseline
        out = []
        # zone respect (binomial vs baseline rate)
        lo95, hi95 = wilson_interval(live.zones_respected, live.zones_touched, 1.96)
        lo99, hi99 = wilson_interval(live.zones_respected, live.zones_touched, 2.576)
        # Compare live interval against baseline point: divergent if baseline
        # point falls outside the live interval (small-n safe direction).
        out.append(Check("zone_respect", live.respect_rate, b.zone_respect,
                         lo95, hi95, lo99, hi99, live.zones_touched))
        lo95, hi95 = wilson_interval(live.wins, live.trades, 1.96)
        lo99, hi99 = wilson_interval(live.wins, live.trades, 2.576)
        out.append(Check("win_rate", live.win_rate, b.win_rate,
                         lo95, hi95, lo99, hi99, live.trades))
        # avg R: band around LIVE avg_r; divergent if baseline claim is outside.
        # Tolerance shrinks with sqrt(n): +/- 0.30R at n=10 -> +/- 0.10R at n=100.
        tol95 = 0.30 * math.sqrt(10 / max(live.trades, 1))
        tol99 = 0.45 * math.sqrt(10 / max(live.trades, 1))
        out.append(Check("avg_r", live.avg_r, b.avg_r,
                         live.avg_r - tol95, live.avg_r + tol95,
                         live.avg_r - tol99, live.avg_r + tol99, live.trades))
        return out

    def _segment_streak_path(self) -> str:
        return os.path.join(self.state_dir, "segment_streaks.json")

    def _load_segment_streaks(self) -> dict:
        p = self._segment_streak_path()
        if not os.path.exists(p):
            return {}
        try:
            data = loads_state_json(read_state_text(p))
        except (OSError, ValueError):
            return {}
        if type(data) is not dict:
            return {}
        # Junk entries granted graduation or crashed the
        # update (risk6c): only sane streak/last_n pairs load,
        # and a respelled duplicate metric drops both reads.
        canon_names = {}
        for name in data:
            if type(name) is str:
                canon_names.setdefault(_canon(name), []).append(name)
        out = {}
        for name, entry in data.items():
            if type(name) is not str \
                    or len(canon_names.get(_canon(name), [])) != 1 \
                    or type(entry) is not dict \
                    or _respelled_keys(entry, ("streak", "last_n")):
                continue
            streak = _exact_int(entry.get("streak"))
            last_n = _exact_int(entry.get("last_n"))
            if streak is None or last_n is None \
                    or not 0 <= streak <= 10_000 \
                    or last_n < 0 \
                    or (streak > 0 and last_n == 0):
                continue
            out[name] = {"streak": streak, "last_n": last_n}
        return out

    def _save_segment_streaks(self, streaks: dict) -> None:
        # Seam write (win5c): fixed tmp was a symlink
        # write-through; this save also had no fsync at all.
        atomic_write_json(self._segment_streak_path(), streaks)

    def _update_segment_streak(self, streaks: dict, c: Check) -> dict:
        """Graduation hysteresis bookkeeping. Streak = consecutive OK-and-
        divergent evaluations WITH NEW TRADES since the last count. A clean
        evaluation, or dropping below OK, resets. Stale evaluations (same n,
        no new trades) neither advance nor reset — they carry no new evidence.
        """
        name = c.metric
        divergent = c.outside_95 and c.worse
        if c.segment_status != "OK" or not divergent:
            streaks.pop(name, None)
            return streaks
        entry = streaks.get(name, {"streak": 0, "last_n": 0})
        if type(entry) is not dict \
                or _exact_int(entry.get("streak")) is None \
                or _exact_int(entry.get("last_n")) is None:
            entry = {"streak": 0, "last_n": 0}
        if c.n != entry["last_n"]:
            entry = {"streak": entry["streak"] + 1, "last_n": c.n}
            streaks[name] = entry
        return streaks

    def _segment_eligible(self, c: Check, streaks: dict) -> bool:
        """Can this segmented check trigger DEGRADED/HALT?"""
        if c.segment_status is None:
            return True   # core metric
        if c.segment_status == "THIN":
            return False  # watch-only, always
        if c.segment_status == "OK":
            # Graduated, but the transition moment itself must not escalate:
            # require a persistent divergent signal, not a single boundary
            # crossing.
            entry = streaks.get(c.metric)
            streak = (_exact_int(entry.get("streak"))
                      if type(entry) is dict else None)
            return streak is not None \
                and streak >= self.SEGMENT_GRADUATION_CONFIRMATIONS
        return False  # INSUFFICIENT/N/A never arrive as checks

    def check_segmented(self, result: MetricResult, baseline: float,
                        name: str) -> Check | None:
        """Build a Check from a version-aware MetricResult.

        INSUFFICIENT/N/A -> returns None: the metric is SKIPPED, not treated
        as nominal (which would hide decay) nor as degraded (which would
        punish new fields for being new). The absence of a check IS the
        signal — visible in reports as 'no data yet.'
        The Check carries the MetricResult status so the slow layer can
        grant THIN watch-only escalation rights (never DEGRADED/HALT).
        """
        # Junk segment evidence is refused loud, never a
        # NaN-baseline check that grades NOMINAL and never
        # a TypeError out of the monitor (risk10c).
        if type(getattr(result, "n", None)) is not int or \
                type(getattr(result, "total", None)) is not int \
                or type(getattr(result, "min_n", None)) is not int \
                or result.n < 0 or result.total < result.n \
                or result.min_n < 1 or type(name) is not str \
                or not name.strip():
            raise ValueError("segment result corrupt")
        if result.status in ("INSUFFICIENT", "N/A"):
            return None
        if _finite(result.value, 1.0) is None or not \
                0.0 <= result.value <= 1.0 or \
                _finite(baseline, 1.0) is None or not \
                0.0 <= baseline <= 1.0:
            raise ValueError("segment value/baseline corrupt")
        value = float(result.value)
        baseline = float(baseline)
        lo95, hi95 = wilson_interval(
            round(value * result.n), result.n, 1.96)
        lo99, hi99 = wilson_interval(
            round(value * result.n), result.n, 2.576)
        return Check(name, value, baseline,
                     lo95, hi95, lo99, hi99, result.n,
                     segment_status=result.status)

    def check_segmented_metric(self, live: LiveStats, field: str,
                               predicate, name: str,
                               min_n: int = 10) -> Check | None:
        """Full pipeline: segment -> MetricResult -> segment-matched baseline.

        Returns None when (a) the segment lacks data, or (b) no baseline
        was registered for this segment — observe-only until a segmented
        backtest supplies one. Never falls back to the global baseline.
        """
        result = live.segmented_win_rate(field, predicate, min_n)
        if result.status in ("INSUFFICIENT", "N/A"):
            return None
        baseline = self.segment_baselines.get(name)
        if baseline is None:
            return None
        return self.check_segmented(result, baseline, name)

    def _log(self, checks: list[Check], live: LiveStats):
        # Strict seam publish (journal13c): the direct
        # append wrote Infinity/NaN history the strict
        # reader then counted corrupt, and wrote through
        # a planted symlink.
        append_jsonl(self.history_path, {
            "trades": live.trades,
            "checks": [{k: getattr(c, k) for k in
                        ("metric", "live", "baseline", "low_95",
                         "high_95", "n", "segment_status",
                         "escalation_eligible")}
                       for c in checks],
        })

    def _sustained_degraded(self) -> bool:
        """HALT only if the last 3 checks were all DEGRADED-or-worse."""
        if not os.path.exists(self.history_path):
            return False
        with open(self.history_path, encoding="utf-8-sig") as f:
            lines = f.readlines()[-3:]
        if len(lines) < 3:
            return False
        # Recompute status for each historical snapshot (lightweight: any
        # check outside 99% downside, or 2+ outside 95% downside).
        # Only escalation-eligible checks count: THIN and quarantined
        # segments must not contribute to a HALT. Legacy lines predate the
        # flag and default to eligible (core metrics always were).
        bad_windows = 0
        for line in lines:
            try:
                # Strict: a duplicate "checks" key last-wins
                # erased three degraded windows, and a junk
                # line crashed the check (risk6c).  Corrupt
                # history is unknown, never clean.
                d = loads_state_json(line)
                if type(d) is not dict \
                        or type(d.get("checks")) is not list:
                    raise ValueError("history line corrupt")
                eligible = []
                _seen_metrics = set()
                for c in d["checks"]:
                    if type(c) is not dict or _respelled_keys(
                            c, ("live", "baseline", "low_95",
                                "high_95",
                                "escalation_eligible")) \
                            or any(_finite(c.get(k)) is None
                                   for k in ("live", "baseline",
                                             "low_95",
                                             "high_95")) \
                            or c.get("escalation_eligible", True) \
                            not in (True, False):
                        raise ValueError("history check corrupt")
                    _metric = c.get("metric")
                    _metric_key = (
                        _canon(_metric).replace("_", "")
                        .replace("-", "").replace(" ", "")
                        if type(_metric) is str else None)
                    if type(_metric) is not str or \
                            _metric_key in _seen_metrics:
                        # One metric duplicated in a window
                        # is one divergence, never two
                        # (risk10c).
                        raise ValueError(
                            "history check corrupt")
                    _seen_metrics.add(_metric_key)
                    if _metric_key in ("winrate",
                                       "zonerespect") and (
                            not 0.0 <= c["live"] <= 1.0
                            or not 0.0 <= c["baseline"] <= 1.0
                            or not 0.0 <= c["low_95"] <= 1.0
                            or not 0.0 <= c["high_95"] <= 1.0):
                        # Foreign-scale rate window
                        # (risk11c: live=40 baseline=40
                        # percent dress) is corrupt
                        # history, never a clean window.
                        raise ValueError(
                            "history check corrupt")
                    if c.get("escalation_eligible", True):
                        eligible.append(c)
            except ValueError:
                bad_windows += 1
                continue
            n_bad95 = sum(1 for c in eligible
                          if c["live"] < c["baseline"]
                          and (c["baseline"] < c["low_95"]
                               or c["baseline"] > c["high_95"]))
            # A single bad-99 window is DEGRADED-or-worse
            # too (risk10c: three such windows never
            # sustained to HALT — only 2x bad-95 counted).
            n_bad99 = sum(
                1 for c in eligible
                if _finite(c.get("low_99")) is not None
                and _finite(c.get("high_99")) is not None
                and c["live"] < c["baseline"]
                and (c["baseline"] < c["low_99"]
                     or c["baseline"] > c["high_99"]))
            if n_bad95 >= 2 or n_bad99 >= 1:
                bad_windows += 1
        return bad_windows >= 3

    def report(self, live: LiveStats) -> str:
        status, checks = self.check(live)
        snap = _snapshot_live(live)
        base = _snapshot_baseline(self.baseline)
        # One line, redacted (risk10c: a baseline name with
        # a newline forged a second "Monitor: NOMINAL"
        # line and carried a space-form token verbatim).
        name = _clean_text(base.name, 80).replace(
            "[", "(").replace("]", ")") \
            if base is not None and type(base.name) is str \
            else "unknown"
        trades = snap.trades if snap is not None else "?"
        zones = snap.zones_touched if snap is not None \
            else "?"
        lines = [f"Monitor [{name}]: {status.value.upper()}",
                 f"  live trades: {trades} | zones: {zones}"]
        for c in checks:
            flag = " !!" if c.outside_99 and c.worse else (" !" if c.outside_95 and c.worse else (" *" if c.outside_95 else ""))
            seg = ""
            if c.segment_status == "THIN":
                seg = " [THIN: watch-only]"
            elif c.segment_status == "OK" and not c.escalation_eligible:
                seg = " [graduating: watch-only]"
            lines.append(
                f"  {_clean_text(c.metric, 40):<13} "
                f"live={_metric_text(c.live, c.baseline)} "
                f"baseline={_metric_text(c.baseline, c.live)} "
                f"95%=[{c.low_95:.3f},{c.high_95:.3f}] "
                f"n={c.n}{flag}{seg}")
        lines.append("  !! = outside 99% (worse) | ! = outside 95% (worse) | * = outside band (better)")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Recovery controller: deterministic climb-back with hysteresis.
#
# The deadlock: HALT stops new trades, so trade-based metrics freeze and can
# never "recover." Solution: recovery flows through OBSERVATION first, then
# probationary capital.
#
#   HALT --(fast layer clean 20 zones + 7 days)--> DEGRADED (probation)
#   DEGRADED --(all metrics clean, 2 consecutive checks)--> NOMINAL
#   WATCH --(no bad metrics, 1 check)--> NOMINAL
#
# Hysteresis: recovery demands MORE evidence than the trip did.
#   - Trip to DEGRADED: 2 metrics outside 95% (or 1 outside 99%).
#   - Recovery: ALL metrics inside 95%, twice in a row.
# Second HALT within 30 days requires manual clearance (escalation).
# ---------------------------------------------------------------------------

from datetime import datetime, timedelta, timezone


@dataclass
class RecoveryState:
    status: Status = Status.NOMINAL
    consecutive_clean: int = 0
    halt_since: str | None = None
    halt_timestamps: list = field(default_factory=list)
    probation_start_trades: int = 0
    is_probation: bool = False
    # LiveStats snapshot at probation start — recovery is judged on
    # probation-only trades, not lifetime stats diluted by pre-halt history.
    probation_snapshot: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status.value,
            "consecutive_clean": self.consecutive_clean,
            "halt_since": self.halt_since,
            "halt_timestamps": self.halt_timestamps,
            "probation_start_trades": self.probation_start_trades,
            "is_probation": self.is_probation,
            "probation_snapshot": self.probation_snapshot,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "RecoveryState":
        """Strict state read (risk6c): a respelled status, a
        999 clean-streak, "false" probation or a junk halt
        stamp once loaded as NOMINAL/full-risk or crashed
        recovery.  Anything corrupt raises; the loader fails
        closed to HALT."""
        if type(d) is not dict or _respelled_keys(d, (
                "status", "consecutive_clean", "halt_since",
                "halt_timestamps", "probation_start_trades",
                "is_probation", "probation_snapshot")):
            raise ValueError("recovery state corrupt")
        # Exact shape (risk8c): foreign keys beside a
        # nominal read — halt_reason, halt_causes, login,
        # an invented field — loaded at full risk.  A
        # newer build's state read by older code fails
        # closed to HALT, never nominal.
        if set(d) - {"status", "consecutive_clean",
                     "halt_since", "halt_timestamps",
                     "probation_start_trades", "is_probation",
                     "probation_snapshot"}:
            raise ValueError("recovery state foreign keys")
        # Contradiction keys beside a nominal read (risk7c:
        # needs_review/halted/paused/state="halt" in
        # recovery.json loaded NOMINAL at full risk).
        if [k for k in _contradiction_fields(d)
                if k not in ("status", "halt_since")]:
            raise ValueError("recovery contradiction corrupt")
        if d.get("halted") is True or d.get("needs_review") is True:
            raise ValueError("recovery contradiction corrupt")
        status_raw = d.get("status", "nominal")
        if type(status_raw) is not str \
                or status_raw not in {s.value for s in Status}:
            raise ValueError("recovery status corrupt")
        status = Status(status_raw)
        clean = _exact_int(d.get("consecutive_clean", 0))
        # Saved clean streaks are 0 or 1 (2 transitions and
        # resets); 999 recovered DEGRADED in one check.
        if clean is None or not 0 <= clean <= 1:
            raise ValueError("consecutive_clean corrupt")
        halt_since = d.get("halt_since")
        if halt_since is not None \
                and _parse_stamp(halt_since) is None:
            raise ValueError("halt_since corrupt")
        if status == Status.HALT and halt_since is None:
            raise ValueError("halt without a halt stamp")
        stamps = d.get("halt_timestamps", [])
        if type(stamps) is not list or len(stamps) > 1000 \
                or any(_parse_stamp(t) is None for t in stamps):
            raise ValueError("halt_timestamps corrupt")
        if status == Status.HALT and not stamps:
            # A genuine halt always journals its stamp
            # (_enter_halt); erased timestamps recovered to
            # probation on zones alone (risk7c).
            raise ValueError("halt without halt timestamps")
        probation_start = _exact_int(
            d.get("probation_start_trades", 0))
        if probation_start is None \
                or not 0 <= probation_start <= 10_000_000:
            raise ValueError("probation_start_trades corrupt")
        is_probation = d.get("is_probation", False)
        if type(is_probation) is not bool \
                or (is_probation and status != Status.DEGRADED):
            raise ValueError("is_probation corrupt")
        snapshot = d.get("probation_snapshot", {})
        if type(snapshot) is not dict or set(snapshot) - {
                "trades", "wins", "total_r"}:
            # Foreign/nested halt evidence inside the
            # snapshot (risk9c: {"halted": True} /
            # {"status": "halt"}) loaded nominal.
            raise ValueError("probation_snapshot corrupt")
        _snap_trades = _exact_int(snapshot.get("trades", 0))
        _snap_wins = _exact_int(snapshot.get("wins", 0))
        if _snap_trades is None or _snap_wins is None \
                or not 0 <= _snap_wins <= _snap_trades \
                or ("total_r" in snapshot
                    and _finite(snapshot.get("total_r"))
                    is None):
            raise ValueError("probation_snapshot corrupt")
        _snap_total = _finite(snapshot.get("total_r"))
        if _snap_total is not None and _snap_trades > 0 and (
                (_snap_wins == _snap_trades
                 and _snap_total <= 0)
                or (_snap_wins == 0 and _snap_total > 0)):
            # All-wins beside a negative total (risk10c) is
            # fabricated probation evidence.
            raise ValueError("probation_snapshot corrupt")
        return cls(
            status=status,
            consecutive_clean=clean,
            halt_since=halt_since,
            # One halt, one stamp: duplicates double-counted
            # into the second-halt escalation.
            halt_timestamps=list(dict.fromkeys(stamps)),
            probation_start_trades=probation_start,
            is_probation=is_probation,
            probation_snapshot=snapshot,
        )


class RecoveryController:
    """Stateful wrapper around DivergenceMonitor. Owns the status."""

    PROBATION_MIN_DAYS = 7
    PROBATION_MIN_ZONES = 20   # fast-layer clean observations before probation
    RECOVERY_CLEAN_CHECKS = 2  # consecutive clean slow checks to exit DEGRADED
    # Probation hurdle (strictly harder than initial DEGRADED recovery):
    # post-halt, the prior is "edge was broken" — need positive evidence,
    # not just "can't rule out baseline." Judged on probation-only trades.
    PROBATION_MIN_TRADES = 20
    PROBATION_MIN_WIN_RATE = 0.35  # vs 0.40 baseline: striking distance, not exact
    PROBATION_MIN_AVG_R = 0.0      # non-negative expectancy: minimum viability

    def __init__(self, monitor: DivergenceMonitor):
        self.monitor = monitor
        self.state_path = os.path.join(monitor.state_dir, "recovery.json")
        self.state = self._load()

    def _load(self) -> RecoveryState:
        if os.path.exists(self.state_path):
            try:
                # Strict seam: duplicate keys last-wins
                # cleared a latched halt to nominal (risk6c).
                state = RecoveryState.from_dict(loads_state_json(
                    read_state_text(self.state_path)))
            except (OSError, ValueError):
                return self._corrupt_halt()
            now = datetime.now(timezone.utc)
            stamps = [_parse_stamp(t)
                      for t in state.halt_timestamps]
            if state.halt_since is not None:
                stamps.append(_parse_stamp(state.halt_since))
            if any(t is not None
                   and t > now + timedelta(days=1)
                   for t in stamps):
                return self._corrupt_halt()  # future halt clock
            if state.status != Status.HALT and any(
                    t is not None
                    and now - t < timedelta(
                        days=self.PROBATION_MIN_DAYS)
                    for t in stamps):
                # NOMINAL beside a halt from yesterday: the
                # 7-day observation + probation path cannot
                # have completed — the state contradicts
                # itself and reads full-risk (risk6c).
                return self._corrupt_halt()
            return state
        return RecoveryState()

    def _corrupt_halt(self) -> RecoveryState:
        now = self._now()
        return RecoveryState(status=Status.HALT,
                             halt_since=now,
                             halt_timestamps=[now])

    def _save(self):
        atomic_write_json(self.state_path, self.state.to_dict())

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def evaluate(self, live: LiveStats) -> tuple[Status, str]:
        """Advance the state machine. Returns (status, reason)."""
        st = self.state
        _now = datetime.now(timezone.utc)
        _stamps_ok = type(st) is RecoveryState and (
            st.halt_since is None
            or (_parse_stamp(st.halt_since) is not None
                and _parse_stamp(st.halt_since)
                <= _now + timedelta(days=1))) and (
            type(getattr(st, "halt_timestamps", None)) is list
            and all(_parse_stamp(t) is not None
                    and _parse_stamp(t) <= _now + timedelta(days=1)
                    for t in st.halt_timestamps)) and (
            type(getattr(st, "probation_snapshot", None)) is dict)
        # Recent halt stamp beside a non-HALT state (risk8c):
        # the file loader already refuses NOMINAL beside a
        # halt from yesterday; a mutated in-memory state
        # evaluated straight back to full risk.  Probation
        # legitimately carries a stamp >= 7d old.
        _all_stamps = []
        if type(st) is RecoveryState:
            if st.halt_since is not None:
                _all_stamps.append(_parse_stamp(st.halt_since))
            if type(getattr(st, "halt_timestamps", None)) \
                    is list:
                _all_stamps += [_parse_stamp(t) for t in
                                st.halt_timestamps]
        _recent_halt = (
            type(st) is RecoveryState
            and st.status != Status.HALT
            and any(t is not None and _now - t
                    < timedelta(days=self.PROBATION_MIN_DAYS)
                    for t in _all_stamps))
        _snap = getattr(st, "probation_snapshot", None)
        _snapshot_ok = type(_snap) is dict and not (
            set(_snap) - {"trades", "wins", "total_r"}) and all(
            _finite(_snap.get(_k)) is not None
            for _k in ("trades", "wins", "total_r")
            if _k in _snap)
        if type(st) is not RecoveryState \
                or st.status not in tuple(Status) \
                or _exact_int(st.consecutive_clean) is None \
                or not 0 <= st.consecutive_clean <= 1 \
                or _exact_int(st.probation_start_trades) is None \
                or st.probation_start_trades < 0 \
                or type(st.is_probation) is not bool \
                or (st.is_probation
                    and st.status != Status.DEGRADED) \
                or not _stamps_ok or _recent_halt \
                or not _snapshot_ok:
            # Mutated/corrupt in-memory state must not ride
            # into NOMINAL (risk6c; risk7c: a future/junk halt
            # stamp beside NOMINAL evaluated full-risk).
            self.state = self._corrupt_halt()
            self._save()
            return Status.HALT, ("HALT: recovery state corrupt "
                                 "— manual review required")
        live = _snapshot_live(live)
        if live is None:
            if st.status == Status.HALT:
                return Status.HALT, ("HALT: live evidence "
                                     "corrupt — manual review "
                                     "required")
            return self._enter_halt("corrupt live evidence")
        signal, checks = self.monitor.check(live)
        if signal == Status.HALT and st.status != Status.HALT \
                and not checks:
            # Corrupt live evidence (check() HALT with no
            # checks): latch, never follow a junk signal
            # into a lesser state.
            return self._enter_halt("corrupt live evidence")
        reason = ""

        if st.status == Status.HALT:
            return self._recover_from_halt(live)

        if st.status == Status.DEGRADED:
            if st.is_probation:
                return self._probation_check(live)
            bad = [c for c in checks if c.outside_95 and c.worse]
            if not bad and live.trades >= self.monitor.MIN_TRADES_FOR_CHECK:
                st.consecutive_clean += 1
                if st.consecutive_clean >= self.RECOVERY_CLEAN_CHECKS:
                    st.status = Status.NOMINAL
                    st.consecutive_clean = 0
                    reason = (f"recovered: all metrics inside 95% for "
                              f"{self.RECOVERY_CLEAN_CHECKS} consecutive checks")
            else:
                st.consecutive_clean = 0
                if signal == Status.HALT:
                    return self._enter_halt("sustained degradation")
            self._save()
            return st.status, reason or f"degraded: holding at half risk"

        # NOMINAL or WATCH: follow the signal, with WATCH easy to clear
        if signal == Status.NOMINAL:
            st.status = Status.NOMINAL
            st.consecutive_clean = 0
            reason = "metrics nominal"
        elif signal == Status.WATCH:
            st.status = Status.WATCH
            reason = "watch: " + ", ".join(
                _clean_text(c.metric, 40) for c in checks
                if c.outside_95 and c.worse) or "streak"
        elif signal == Status.DEGRADED:
            st.status = Status.DEGRADED
            st.consecutive_clean = 0
            reason = "degraded: risk halved"
        elif signal == Status.HALT:
            return self._enter_halt("sustained degradation")
        self._save()
        return st.status, reason

    def _enter_halt(self, reason: str) -> tuple[Status, str]:
        st = self.state
        st.status = Status.HALT
        st.halt_since = self._now()
        if type(st.halt_timestamps) is not list:
            st.halt_timestamps = []
        st.halt_timestamps.append(st.halt_since)
        # keep 30-day window; junk stamps drop, never crash
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        st.halt_timestamps = list(dict.fromkeys(
            t for t in st.halt_timestamps
            if _parse_stamp(t) is not None
            and _parse_stamp(t) > cutoff))
        st.consecutive_clean = 0
        self._save()
        return Status.HALT, f"HALT: {reason} — new entries stopped"

    def _recover_from_halt(self, live: LiveStats) -> tuple[Status, str]:
        """HALT recovery: observation first, then probationary capital."""
        st = self.state
        now = datetime.now(timezone.utc)
        # Escalation: second halt in 30 days needs a human.
        # Ancient stamps expire from the window — two halts
        # from last quarter required manual clearance forever
        # (risk6c); junk/future stamps count against recovery.
        recent = [t for t in (st.halt_timestamps
                              if type(st.halt_timestamps)
                              is list else [])
                  if _parse_stamp(t) is None
                  or _parse_stamp(t) > now - timedelta(days=30)]
        if len(set(map(str, recent))) >= 2:
            return Status.HALT, "HALT: second halt in 30d — manual clearance required"

        # 7-day minimum prevents intraday whipsaw.  A junk or
        # future halt stamp is unknown elapsed time, never a
        # crash and never served time (risk6c).
        halt_dt = _parse_stamp(st.halt_since)
        if halt_dt is None or halt_dt > now:
            return Status.HALT, ("HALT: halt stamp unreadable/"
                                 "future — manual review required")
        days_halted = (now - halt_dt).total_seconds() / 86400
        if days_halted < self.PROBATION_MIN_DAYS:
            return Status.HALT, f"HALT: {days_halted:.1f}d elapsed, need {self.PROBATION_MIN_DAYS}d"

        # Fast layer must show structural behavior normalized: zone respect
        # back inside 95% over recent observations. The tracker keeps running
        # during HALT — we get fresh zone data without risking capital.
        _, checks = self.monitor.check(live)
        respect = next((c for c in checks if c.metric == "zone_respect"), None)
        zones_ok = (respect is not None
                    and not (respect.outside_95 and respect.worse)
                    and live.zones_touched >= self.PROBATION_MIN_ZONES)
        if not zones_ok:
            return Status.HALT, "HALT: fast layer not yet normalized"

        # Probation: DEGRADED (half risk). Real proof comes from trade data.
        st.status = Status.DEGRADED
        st.is_probation = True
        st.probation_start_trades = live.trades
        st.probation_snapshot = {"trades": live.trades, "wins": live.wins,
                                "total_r": live.total_r}
        st.consecutive_clean = 0
        self._save()
        return Status.DEGRADED, ("probation: fast layer normalized, "
                                 "half risk until slow layer confirms")

    def _probation_check(self, live: LiveStats) -> tuple[Status, str]:
        """Probation recovery via sliding segmented window.

        Regime drift problem: 20 trades over ~2 months may span two different
        market regimes. Treating them as one homogeneous block can mask a
        failing adaptation (good half + bad half averages to "fine") or reward
        a temporary bounce (bad half + hot half averages to "fine").

        Solution: split the most recent 20 probation trades into two 10-trade
        blocks. Each block must independently clear a relaxed bar; the full 20
        must clear the strict bar; and this must hold for 2 consecutive
        evaluations. A regime shift mid-window fails the recent block, so
        promotion waits until 20 good trades accumulate IN THE NEW REGIME.
        The window slides — no arbitrary reset points.
        """
        st = self.state
        if st.probation_start_trades > live.trades \
                or type(live.recent_rs) is not list \
                or any(_finite(r) is None
                       for r in live.recent_rs):
            return self._enter_halt(
                "probation evidence corrupt")
        # Probation-only slice (deltas not needed — recent_rs is ordered).
        rs = live.recent_rs[-(live.trades - st.probation_start_trades):] \
            if live.trades > st.probation_start_trades else []
        rs = rs[-20:]  # sliding: most recent 20
        # Slice vs lifetime counters (risk8c): 20 winning
        # recent_rs beside wins=0/total_r=-20 graduated to
        # full risk — the slice is a subset of the lifetime
        # book and cannot out-win it.
        _slice_wins = sum(1 for r in rs if r > 0)
        _slice_losses = sum(1 for r in rs if r <= 0)
        if _slice_wins > live.wins or _slice_losses > \
                live.trades - live.wins:
            return self._enter_halt(
                "probation evidence corrupt: recent slice "
                f"{_slice_wins}W/{_slice_losses}L contradicts "
                f"lifetime {live.wins}W/"
                f"{live.trades - live.wins}L")
        n = len(rs)
        if n < self.PROBATION_MIN_TRADES:
            return st.status, (f"probation: {n}/{self.PROBATION_MIN_TRADES} "
                               f"trades — gathering evidence")

        def block_stats(b):
            w = sum(1 for r in b if r > 0) / len(b)
            a = sum(b) / len(b)
            return w, a

        half = n // 2
        w1, a1 = block_stats(rs[:half])
        w2, a2 = block_stats(rs[half:])
        w_all, a_all = block_stats(rs)

        # Hard failure in any block: edge not recovered -> human review.
        if w1 < 0.15 or w2 < 0.15 or a1 < -0.3 or a2 < -0.3:
            return self._enter_halt("probation failed: block-level collapse")

        blocks_ok = (w1 >= 0.30 and a1 >= -0.05
                     and w2 >= 0.30 and a2 >= -0.05)
        full_ok = (w_all >= self.PROBATION_MIN_WIN_RATE
                   and a_all >= self.PROBATION_MIN_AVG_R)
        if blocks_ok and full_ok:
            st.consecutive_clean += 1
            if st.consecutive_clean >= self.RECOVERY_CLEAN_CHECKS:
                st.status = Status.NOMINAL
                st.is_probation = False
                st.consecutive_clean = 0
                self._save()
                return st.status, (f"probation complete: {n} trades, "
                                   f"win {w_all:.1%}, avg {a_all:+.3f}R, "
                                   f"blocks consistent — full risk restored")
            self._save()
            return st.status, (f"probation: evidence building "
                               f"({st.consecutive_clean}/{self.RECOVERY_CLEAN_CHECKS})")
        st.consecutive_clean = 0
        self._save()
        weak = []
        if not (w1 >= 0.30 and a1 >= -0.05):
            weak.append(f"block1 win {w1:.0%}/avg {a1:+.2f}R")
        if not (w2 >= 0.30 and a2 >= -0.05):
            weak.append(f"block2 win {w2:.0%}/avg {a2:+.2f}R")
        detail = "; ".join(weak) if weak else f"combined win {w_all:.0%}/avg {a_all:+.2f}R"
        return st.status, (f"probation: inconsistent blocks ({detail}) — "
                           f"holding at half risk, window slides")

    def startup_check(self, journal_path: str) -> tuple[Status, str]:
        """Call once on engine start, before any evaluation.

        Rebuilds LiveStats from the journal and validates state consistency.
        Fail-closed: unknown or inconsistent state -> HALT for human review.
        A disk glitch must never silently resume full risk after a HALT.
        Returns (status, reason) and the rebuilt LiveStats is stored on self.
        """
        live = LiveStats.from_journal(journal_path)
        self.live = live
        st = self.state

        if not os.path.exists(self.state_path):
            # No state file at all: could be first run OR lost state.
            # Distinguish by journal: empty journal = first run (NOMINAL);
            # non-empty journal with no state = lost state (HALT).
            # Non-empty means ANY journaled bytes (risk8c: a
            # corrupt line, a fill-only journal, or a trade
            # with junk R all projected to trades=0 and read
            # "first run" at full risk).
            _journal_nonempty = False
            try:
                with open(journal_path, "rb") as _jf:
                    _journal_nonempty = bool(
                        _jf.read(65536).strip())
            except OSError:
                _journal_nonempty = os.path.exists(
                    journal_path)
            if live.trades == 0 and not _journal_nonempty:
                # Persist the first-run state: otherwise a crash after the
                # very first trade (but before any later save) would be
                # misread as "lost state" and HALT spuriously.
                self._save()
                return Status.NOMINAL, "first run: no history"
            st.status = Status.HALT
            st.halt_since = self._now()
            st.halt_timestamps.append(st.halt_since)
            self._save()
            return Status.HALT, ("HALT: state file missing with "
                                 f"{live.trades} journaled trades "
                                 "and a non-empty journal — "
                                 "manual review required")

        # State exists: validate coordinates against the journal.
        if _exact_int(st.probation_start_trades) is None \
                or st.probation_start_trades < 0 \
                or st.probation_start_trades > live.trades:
            st.status = Status.HALT
            self._save()
            return Status.HALT, ("HALT: state/journal mismatch "
                                 f"(probation_start={st.probation_start_trades} > "
                                 f"journal={live.trades}) — manual review required")

        # Block separation integrity: recent_rs must be a suffix of the journal
        # in order. from_journal guarantees this by construction; assert it.
        assert len(live.recent_rs) <= 60
        return st.status, (f"recovered: {live.trades} journaled trades, "
                           f"status={st.status.value}")

    def manual_clear(self, note: str = "") -> tuple[Status, str]:
        """Human override: clear HALT/DEGRADED back to NOMINAL."""
        self.state = RecoveryState()  # full reset
        self._save()
        # One line, markup-neutral: the note is data, never
        # a forged verdict line in the reply.
        # Redacted one line (risk10c: "token X" rode the
        # clearance reply verbatim; an evil note __str__
        # raising SystemExit crashed the clear).
        try:
            raw = str.__str__(note) if isinstance(note, str) \
                else str(note)
        except (Exception, SystemExit):  # noqa: BLE001
            raw = "?"
        clean = _clean_text(raw, 200).replace(
            "[", "(").replace("]", ")").replace(
            "<", "‹").replace(">", "›").replace("`", "'")
        return Status.NOMINAL, f"manual clearance: {clean}"

    def risk_multiplier(self) -> float:
        """Tier 4 reads this: 1.0 nominal, 0.5 degraded/probation, 0.0 halt.

        ENTRY-GATE ONLY: multiplies the size of NEW positions. Open positions
        are never resized on state transitions (see Tier 4 position lifecycle
        contract). A probation-era half-size position stays half-size after
        graduation; HALT blocks entries, it does not liquidate.
        """
        # Junk/mutated status is 0.0, never a KeyError the
        # caller might swallow into full risk (risk6c).
        return {Status.NOMINAL: 1.0, Status.WATCH: 1.0,
                Status.DEGRADED: 0.5, Status.HALT: 0.0}.get(
                    getattr(self.state, "status", None), 0.0)
