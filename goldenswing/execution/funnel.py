"""Decision-funnel records: every evaluation leaves a trace.

Before this module, a playbook that evaluated and found nothing —
or was never called at all, or was called on the WRONG timeframe's
bars — left no candidate-level record.  The journal could say what
happened to the five signals that reached a decision in eight days;
it could not say whether the other playbooks evaluated, starved,
or were miswired.  (The qm_m5 defect — an M5 playbook fed H1 bars
for its entire live life — was invisible precisely because of
this.)

One record per playbook per evaluation event, INCLUDING no-signal
outcomes, written to the journal as ``type == "evaluation"``:

- identity: run_id, commit, config_fingerprint, playbook;
- clock/data: intended_tf (the playbook's native clock),
  actual_input_tf (the frame actually passed — the invariant
  ``intended == actual`` is checkable from the records alone),
  last_bar_ts, data_freshness_s, evaluation_clock;
- outcome: not_eligible / no_setup / candidate_emitted /
  exception (trigger-lifecycle records use kind="trigger_event"
  with a trigger_stage instead);
- candidate (when emitted): direction, entry, stop, targets,
  score + score_components, features;
- decision (when a candidate reached one): result, reason_code,
  floor_result, execution_eligible, order_result — plus, on the
  judgment-shaped routes, the full evidence vector that was
  weighed, so a decision reads as a judgment with its evidence,
  not a bare gate name.

Reason codes are NAMESPACED so the classes can never be conflated
in a census (the Oct 22 journal census was flipped in retelling —
3 gated / 2 below-floor became 2 / 3 — because the classes were
indistinguishable in prose):

- ``gate.*``    binary trade-existence FACTS only (the
  gates-vs-scores law): location (no valid geometry), friction
  (spread/cost blowout), solvency (margin / RiskGuard),
  instrument (symbol/tripwire fact mismatch), data
  (stale/missing bars).
- ``floor.*``   score-floor outcomes: floor.total, floor.component.
- ``regime.*``  regime/scope READINGS (recorded with their values;
  readings, not facts — the judgment-core work can re-weight them
  as evidence later without a journal migration).
- ``direction.*`` directional evidence outcomes (bias conflict,
  score flip — the weighed structure funds the other side).
- ``path.*``    funnel mechanics: trigger not fired, kill switch,
  execute-list narrowing, exceptions, parked watches.
- ``mgmt.*``    post-entry dispositions.

Instrumentation is OBSERVATION-ONLY: emitting a record never
changes a decision (pinned by test: decisions are identical with
the funnel on and off over the same drive).
"""
from __future__ import annotations

import base64 as _base64
import codecs as _codecs
import functools
import html as _html
import json as _json
import math
import quopri as _quopri
import re
import unicodedata
from collections import Counter as _Counter14
from collections import deque as _deque14
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from urllib.parse import unquote as _unquote

# Census6b: every identity/verdict read below goes through the
# STORED value of a subclass (str.__str__ / dict.items /
# float.__float__), never a claimed __eq__/__float__/get()
# override, and containers are snapshotted once so a record
# cannot change its answer between two reads (TOCTOU).
_TOKEN_RE = re.compile(r"[a-z][a-z0-9_]*\Z")


from .journal_audit import (
    _authority14_dissent,
    _csv_dup14_dissent,
    _encoded14_variants,
    _joined15_dissent,
    _redact14_encoded,
    _register14_modules,
    _restore14_env,
)
from .journal_audit import (
    _restore14_canonical as _restore15_ja,
)


def _restore_canonical(_env14=_restore14_env) -> None:
    """Snapshot/restore (jrnl12b): a records-generator
    callback rebinding phrase/refusal vocabularies,
    thresholds or label caches mid-fold forged ordered
    for the next candidate.  Canonical globals captured
    at import (module foot) are restored and caches
    cleared before each fold/grade."""
    _env14()
    # Journal16b: verdict caches computed under a
    # flipped journal-audit helper clear too, even
    # when this module's own globals stayed clean.
    _ja_changed = _restore15_ja()
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
        return
    # perf22b: clean check as one C tuple compare (identity
    # shortcut per element; equal-but-rebound stays clean,
    # exactly the poisoned rule below).  Only a mismatch
    # pays the Python scan that names the poisoned globals.
    _items = globals().get("_CANONICAL_ITEMS")
    if _items is not None and _items[0] is canonical:
        _g = globals()
        if tuple(map(_g.get, _items[1])) == _items[2] \
                and not _ja_changed:
            return
    poisoned = [name for name, value in canonical.items()
                if globals().get(name) is not value
                and globals().get(name) != value]
    if not poisoned and not _ja_changed:
        return
    for name in poisoned:
        _value = canonical[name]
        globals()[name] = dict(_value) \
            if type(_value) is dict else _value
    for _fn in (_fold_label_cached, _token_ok, _code_ok,
                _is_refusal_cached, _fold_key_cached,
                _strip_affixes_cached, _dissent_key_cached,
                _phrase_dissent_cached, _ts_parse_cached,
                _phrase_normalized, _roster_claim_cached,
                _redact_secrets_cached):
        _fn.cache_clear()
_CODE_RE = re.compile(
    r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\Z")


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
    "initialled", "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed",
    "chartered", "credentialed", "legitimized", "legitimised",
    "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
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
        "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated")
    # Sizing19: authority-19 honest pairs
    # (supreme_session / sovereign_range /
    # binding_agent / chartered_pattern /
    # commissioned_envelope stand).
    for b in ("volume", "range", "agent", "session",
              "envelope", "pattern"))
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
    "notarized", "witnessed", "sealed", "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive", "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated", "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed", "exalted", "entrusted", "delegated"))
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
    ("password", "hint"))) | frozenset(
    # Exec18 authority synonyms beside the honest
    # session stem (sworn_session) read as themselves,
    # matching _EXE18_HONEST_PAIR; beside direction/
    # halted/demo they still dissent.
    (a, "session") for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled",
        "pledged", "bonded",
        "mandated", "commissioned", "inaugurated", "proclaimed",
        "chartered", "credentialed", "legitimized", "legitimised",
        "conclusive", "irrevocable", "binding", "sovereign",
        "supreme", "imperial", "consecrated", "sanctified",
        "empowered", "designated", "appointed", "declared",
        "hallowed", "exalted", "entrusted", "delegated"))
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


def _plain(v):
    """The stored text of a string, or None for non-strings."""
    return str.__str__(v) if isinstance(v, str) else None


#: Cyrillic/Greek lookalikes that render as Latin letters.
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "А": "a", "В": "b", "Е": "e",
    "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p",
    "С": "c", "Т": "t", "Х": "x", "α": "a", "ο": "o",
    "ρ": "p", "τ": "t", "ν": "v", "κ": "k",
    # Order13b dotless-i / barred-s twins.
    "ı": "i", "ƨ": "s", "Ʃ": "s",
    # Census13b confusable scripts beyond Cyrillic/Greek:
    # Armenian/Cherokee/Canadian/IPA/Coptic/accented twins
    # of verdict/outcome/eligible keys and refusal labels
    # minted ordered beside a fill (vեrdict, outcᐅme,
    # ⲁbstain, rեfused).  Curated shape mirrors the
    # judge13a/geo13 tables.
    "\u0561": "a", "\u0565": "e", "\u056b": "i",
    "\u056f": "k", "\u0570": "h", "\u0574": "m",
    "\u0575": "y", "\u0576": "n", "\u0578": "n",
    "\u057a": "p", "\u057c": "r", "\u057e": "v",
    "\u057f": "t", "\u0580": "r", "\u0581": "c",
    "\u0582": "u", "\u0583": "p", "\u0585": "o",
    "\u0586": "f", "\u057d": "u",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13b3": "w", "\u13bb": "h", "\u13cc": "s",
    "\u13cd": "s", "\u13d2": "r", "\u13d6": "t",
    "\u13de": "l",
    "\u1401": "e", "\u1405": "a", "\u140c": "l",
    "\u1410": "o", "\u141f": "t", "\u1426": "b",
    "\u1429": "p", "\u1438": "k", "\u144e": "n",
    "\u1455": "c", "\u146d": "d", "\u1483": "s",
    "\u1490": "y", "\u14aa": "m", "\u14c7": "n",
    "\u14d0": "o", "\u1505": "w", "\u1515": "w",
    "\u1526": "x", "\u1546": "z",
    "\u0251": "a", "\u0252": "a", "\u0254": "o",
    "\u0259": "e", "\u025b": "e", "\u0261": "g",
    "\u0269": "i", "\u0275": "o", "\u0280": "r",
    "\u0282": "s", "\u0283": "s", "\u0288": "t",
    "\u028a": "u", "\u028c": "v", "\u0299": "b",
    "\u029c": "h", "\u029f": "l", "\u01a5": "p",
    "\u2c80": "a", "\u2c81": "a", "\u2c82": "b",
    "\u2c83": "b", "\u2c88": "e", "\u2c89": "e",
    "\u2c8e": "h", "\u2c8f": "h", "\u2c92": "i",
    "\u2c93": "i", "\u2c94": "k", "\u2c95": "k",
    "\u2c98": "m", "\u2c99": "m", "\u2c9a": "n",
    "\u2c9b": "n", "\u2c9e": "o", "\u2c9f": "o",
    "\u2ca0": "p", "\u2ca1": "p", "\u2ca2": "p",
    "\u2ca3": "p", "\u2ca4": "c", "\u2ca5": "c",
    "\u2ca6": "t", "\u2ca7": "t", "\u2ca8": "y",
    "\u2ca9": "y", "\u2cac": "x", "\u2cad": "x",
    "\u2cb0": "w", "\u2cb1": "w",
    "\u00f8": "o", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u0142": "l",
    "\u0111": "d", "\u0127": "h", "\u0167": "t",
    "\u0192": "f", "\u017f": "s"})



#: Leet dress (census9b): digit/symbol lookalikes and the
#: i/l/1 class collapse to one skeleton — "g4te.s0lvency",
#: "a1pha" and "alpha" name the same thing they spell.
#: Refusal/identity recognition only; a respelled fill
#: still never mints an order (exact labels mint).
_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
    "7": "t", "8": "b", "@": "a", "$": "s", "l": "i",
    "|": "i"})


def _decode_dress(p):
    """Percent/HTML-entity/literal-escape dress decoded
    (bounded, census9b): "gate%2esolvency", "gate&#46;…"
    and r"gate\u002e…" are the code they encode."""
    if type(p) is str and "%" not in p and "&" not in p \
            and "\\" not in p:
        return p
    for _ in range(3):
        q = _html.unescape(p)
        q = _re_escape.sub(
            lambda m: chr(int(m.group(1) or m.group(2), 16)), q)
        q = _unquote(q)
        if q == p:
            break
        p = q
    return p

_re_escape = re.compile(
    r"\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")

#: Small-cap / modifier / IPA lookalikes NFKD leaves alone
#: (census10b): "ʀᴇꜰᴜꜱᴇᴅ" is the refusal it spells.
_SMALLCAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j",
    "ᴋ": "k", "ʟ": "l", "ᴍ": "m", "ɴ": "n", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ʀ": "r", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ꭓ": "x", "ʏ": "y",
    "ᴢ": "z", "ɑ": "a", "ɡ": "g", "ᵃ": "a", "ᵇ": "b",
    "ᶜ": "c", "ᵈ": "d", "ᵉ": "e", "ᶠ": "f", "ᵍ": "g",
    "ʰ": "h", "ⁱ": "i", "ʲ": "j", "ᵏ": "k", "ˡ": "l",
    "ᵐ": "m", "ⁿ": "n", "ᵒ": "o", "ᵖ": "p", "ʳ": "r",
    "ˢ": "s", "ᵗ": "t", "ᵘ": "u", "ᵛ": "v", "ʷ": "w",
    "ˣ": "x", "ʸ": "y", "ᶻ": "z", "ꭰ": "d", "ɩ": "i",
    "ℓ": "l", "ʂ": "s", "ʐ": "z", "ɵ": "o"})


def _decode_encoded_word(p):
    """A whole label in hex/base64 dress is the word it
    encodes (census10b): "cmVmdXNlZA==" / "72656675736564"
    name a refusal, "YWxwaGEgc2V0dXA=" an evidence twin.
    Bounded: the decode must read as plain words, and a
    plain word is never re-read as its own encoding."""
    t = p.strip()
    if len(t) < 8 or len(t) > 512 or " " in t:
        return p
    raw = None
    if len(t) % 2 == 0 and re.fullmatch(r"[0-9a-fA-F]+", t) \
            and any(ch.isdigit() for ch in t):
        try:
            raw = bytes.fromhex(t)
        except ValueError:
            raw = None
    elif re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", t) and (
            t.endswith("=") or any(
                ch.isdigit() or ch in "+/" for ch in t)
            or (len(t) % 4 == 0 and any(
                    ch.isupper() for ch in t)
                and any(ch.islower() for ch in t))):
        try:
            raw = _base64.b64decode(
                t + "=" * (-len(t) % 4), validate=True)
        except Exception:  # noqa: BLE001 — not encoded dress
            raw = None
    if raw is None:
        return p
    try:
        word = raw.decode("ascii")
    except UnicodeDecodeError:
        return p
    if re.fullmatch(r"[A-Za-z][A-Za-z ._-]{2,}", word):
        return word
    return p


def _stem(tok, ies=True):
    """Plural dress folded (census10b): "setups"/"gates"/
    "solvencies"/"watches" name the singular they pluralize.
    Identity/refusal recognition only — both sides of every
    comparison stem alike, so honest labels still match."""
    if ies and len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith(
            ("ches", "shes", "sses", "xes", "zes")):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(
            ("ss", "us", "is")):
        return tok[:-1]
    return tok


def _fold_label(v):
    """A label folded past respelling (census8b/9b): NFKC
    (fullwidth), homoglyphs, format/combining dress, case,
    leet/encoded dress and separator dress (``gate_solvency``
    / ``gate solvency`` / ``alpha  setup.``) all collapse to
    one skeleton — a respelled refusal/code/open still names
    the thing it spells.  Used for REFUSAL-side recognition
    and contradiction/identity checks, never to mint a fill."""
    p = _plain(v)
    if p is None:
        return None
    if len(p) <= 128:
        # Labels/codes repeat per record; the fold is pure.
        return _fold_label_cached(p)
    return _fold_label_uncached(p)


@functools.lru_cache(maxsize=8192)
def _fold_label_cached(p: str):
    return _fold_label_uncached(p)


def _fold_label_uncached(p: str):
    p = _decode_encoded_word(_decode_dress(p[:8192]))
    p = unicodedata.normalize("NFKD", p).translate(
        _HOMOGLYPHS).translate(_SMALLCAPS)
    _kept = []
    for ch in p:
        if unicodedata.category(ch) in ("Cf", "Mn", "Me") \
                or ch in "\u034f\u115f\u1160\uffa0":
            continue
        if ord(ch) > 127:
            _m = re.search(
                r"(?:LATIN (?:CAPITAL|SMALL) LETTER|"
                r"REGIONAL INDICATOR SYMBOL LETTER) ([A-Z])",
                unicodedata.name(ch, ""))
            if _m:
                ch = _m.group(1).lower()
        _kept.append(ch)
    p = "".join(_kept)
    p = p.strip().casefold()
    # Dotted/spaced single-letter dress (sizing14c):
    # ``l.o.t.s`` / ``l o t s`` / ``r.i.s.k._.p.c.t`` are
    # the sizing keys they spell — token stemming alone
    # folded them onto a skeleton no twin check matched,
    # so the inflated twin rode beside the exact lots.
    p = re.sub(
        r"\b(?:[a-z0-9][\s._\-]+){2,}[a-z0-9]\b",
        lambda m: re.sub(r"[\s._\-]+", "", m.group(0)), p)
    p = re.sub(r"[\s_\-/+]+", ".", p)
    p = re.sub(r"\.+", ".", p).strip(".!?;:,")
    # Stem before leet: "avoidables" -> "avoidable" (leet
    # first read it "avoidabies" -> "avoidaby"); a second
    # s-only stem catches leet plurals ("setup5").
    p = ".".join(_stem(tok) for tok in p.split("."))
    p = p.translate(_LEET)
    # Short tokens never s-stem post-leet: "pb15" read
    # "pbis" -> "pbi" collided with "pb1" on the roster.
    return ".".join(
        _stem(tok, ies=False) if len(tok) > 5 else tok
        for tok in p.split("."))


#: A key stored twice with different values (an evil str
#: subclass storing "result" beside the real key, hash
#: diverted so both coexist, census7b): the value is
#: ambiguous — never last-wins, which erased a refusal into
#: an order.  Readers treat it as unknown/unresolved.
_AMBIGUOUS = object()


def _snap(v) -> dict:
    """One snapshot of a dict's stored items, plain str keys.
    A duplicate stored key with a different value snapshots
    as _AMBIGUOUS; identical plain scalars stay themselves."""
    if type(v).__name__ == "mappingproxy":
        return dict(v)
    if type(v).__name__ == "ChainMap":
        # Every layer (journal15b); shadowed differing
        # values are ambiguous, never first-wins clean.
        out = {}
        for _map in list(vars(v).get("maps") or [])[:16]:
            for k, val in _snap(_map).items():
                if k in out and out[k] != val:
                    out[k] = _AMBIGUOUS
                elif k not in out:
                    out[k] = val
        return out
    if not isinstance(v, dict):
        return {}
    # perf20a: exact str keys cannot duplicate their plain
    # spelling, so a stored-items copy is the snapshot.
    if set(map(type, dict.keys(v))) <= {str}:
        return dict(dict.items(v))
    out = {}
    for k, val in dict.items(v):
        if not isinstance(k, str):
            continue
        key = _plain(k)
        if key in out:
            prev = out[key]
            if prev is _AMBIGUOUS or not (
                    type(prev) in (str, int, float, bool,
                                   type(None))
                    and type(val) is type(prev)
                    and prev == val):
                out[key] = _AMBIGUOUS
        else:
            out[key] = val
    return out


def _rows(v) -> list:
    """Stored items of a list/tuple, or a bounded iterator
    materialized once (a generator of records read empty was
    dissent silently dropped, census7b; a raising iterator
    keeps what it yielded).  Junk containers are empty
    (a string/dict/set is never a roster of records)."""
    if isinstance(v, list):
        return [list.__getitem__(v, i)
                for i in range(list.__len__(v))]
    if isinstance(v, tuple):
        return [tuple.__getitem__(v, i)
                for i in range(tuple.__len__(v))]
    if hasattr(v, "__next__") and hasattr(v, "__iter__"):
        out = []
        try:
            for item in v:
                out.append(item)
                if len(out) > 2_000_000:
                    break
        except Exception:  # noqa: BLE001, S110 — keep yielded
            pass
        return out
    return []


def _stored_rows14(value):
    """Stored builtin container elements, or None (exec14b
    container lies: a set/deque/Counter subclass whose
    __iter__ answered agreement while stored elements
    dissented beside a fill)."""
    if isinstance(value, list):
        return list(list.__iter__(value))
    if isinstance(value, tuple):
        return list(tuple.__iter__(value))
    if isinstance(value, (set, frozenset)):
        get = set.__iter__ if isinstance(value, set) \
            else frozenset.__iter__
        return list(get(value))
    if isinstance(value, _deque14):
        return list(_deque14.__iter__(value))
    if isinstance(value, _Counter14):
        return list(dict.keys(value)) + list(
            dict.values(value))
    return None


def _iterable_rows14(value):
    stored = _stored_rows14(value)
    if stored is not None:
        return stored
    try:
        rows = list(value)
    except Exception:  # noqa: BLE001 - unreadable
        return None
    if not hasattr(value, "__next__"):
        try:
            again = list(value)
            flipped = len(again) != len(rows) or any(
                type(a) is not type(b) or a != b
                for a, b in zip(rows, again))
        except Exception:  # noqa: BLE001 - unreadable
            return None
        if flipped:
            return None
    return rows


@functools.lru_cache(maxsize=8192)
def _token_ok(p: str) -> bool:
    return bool(p) and len(p) <= 80 and bool(
        _TOKEN_RE.match(p))


@functools.lru_cache(maxsize=8192)
def _code_ok(p: str) -> bool:
    return bool(p) and len(p) <= 80 and bool(
        _CODE_RE.match(p))


def _token(v, fallback=None):
    p = _plain(v)
    return p if p is not None and _token_ok(p) else fallback


def _code(v):
    p = _plain(v)
    return p if p is not None and _code_ok(p) else None


def _clean_text(v, cap=500):
    # jrnl13b: a prior callback rebinding the redactor
    # to identity leaked every later cleaned text.
    _restore_canonical()
    p = _plain(v)
    if p is None:
        return None
    p = "".join(ch for ch in p
                if (ch.isprintable() or ch == " ")
                and unicodedata.category(ch) != "Cf"
                and ch not in "\u034f\u115f\u1160\uffa0").strip()
    return _redact_secrets(p)[:cap] or None


_SECRET_RE = re.compile(
    # Space dress and compound prefixes are the same secret
    # (census10b): "api key X", "password is X",
    # "aws_secret_access_key=X", "t0ken=X" and the encoded
    # separator "token%3DX" leaked verbatim beside a fill.
    r"(?i)(?<![a-z0-9])(bot[-_ ]?token|api[-_ ]?key|apikey"
    r"|passphrase|passcode|authcode|session[-_ ]?id"
    r"|seed[-_ ]?words|wallet[-_ ]?seed"
    r"|passwords?|passwd|pass|pwd|secrets?|tokens?|auth|cookie"
    r"|credentials?|private[-_ ]?key|client[-_ ]?secret"
    r"|refresh[-_ ]?token|access[-_ ]?token|bearer"
    r"|seed[-_ ]?phrase|mnemonic|t0ken|ｔｏｋｅｎ"
    # Synonym/plural/reversed labels (census11b):
    # "passphrase=X", "tokens=X", "nekot=X" and
    # "seed words X" leaked verbatim beside a fill.
    r"|nekot|terces|drowssap"
    # Plain-phrase secrets (census12b): recovery phrase /
    # iban / cvv / otp / one-time code leaked on roster
    # and reporting text; short numeric values (cvv 987,
    # otp 123456) are the secret, not prose.
    r"|recovery[-_ ]?(?:phrase|code)"
    r"|backup[-_ ]?(?:phrase|code)"
    r"|one[-_ ]?time[-_ ]?(?:code|password)"
    r"|verification[-_ ]?code|pin[-_ ]?code"
    r"|card[-_ ]?number|account[-_ ]?number"
    r"|iban|cvv|otp)"
    # Assigned dress redacts any value; space dress only a
    # secret-shaped one ("token expired" is prose, not a leak).
    # Strong short labels redact any assigned/space value.
    r"((?:[-_][a-z]+)*\s*(?:[:=;()\[\]]|%3d|&#61;|\\u003d)\s*\S+"
    r"|\s+(?:is\s+)?[A-Za-z0-9_+/\-]{8,}"
    r"|\s+(?:is\s+)?\S+)"
    r"|\b(?:sk-(?:proj-|live-)?|sk_live_|sk_test_"
    r"|ghp_|gho_|github_pat_|glpat-|xox[baprs]-)"
    r"[A-Za-z0-9_-]{8,}"
    r"|\bAKIA[0-9A-Z]{12,}"
    r"|-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}(\s+\S+)?"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}"
    r"|/bot[^/\s]+/")


_STRONG_SECRET_LABELS = frozenset({
    "passphrase", "passcode", "authcode", "iban", "cvv",
    "otp", "mnemonic", "nekot", "terces", "drowssap"})
_PHRASE_SECRET_RE = re.compile(
    r"(?i)\b(recovery|seed|backup)[-_ ]phrase\b"
    r"\s*(?:is\s+|[:=]\s*)?[^\n.;]+")
_HONEST_TOKEN_RE = re.compile(
    r"(?i)\b(token_count|fencing_token)\s*=\s*"
    r"[A-Za-z0-9]{1,10}\b"
    r"|\b(?:pass_rate|pwd_index|pwd_changed_at)\s*[:=]\s*"
    r"[A-Za-z0-9:.\-+TZ%]+")


# perf22b: every substitution in _redact_secrets needs one
# of these triggers (a secret label/shape word, a spaced
# IBAN head, or a bot-token colon shape); no trigger means
# every sub below is the identity, exactly.
_REDACT_TRIGGER_RE = re.compile(
    r"(?i)token|api|passphrase|passcode|auth|session|seed"
    r"|wallet|password|passwd|secret|cookie|credential"
    r"|private|client|refresh|access|bearer|mnemonic|t0ken"
    r"|\uff54\uff4f\uff4b\uff45\uff4e|nekot|terces|drowssap"
    r"|recovery|backup|one|verification|pin|card|account"
    r"|iban|cvv|otp|phrase|pass|pwd|sk[-_]|ghp_|gho_|github|glpat"
    r"|xox|akia|begin|/bot|\d{5,}:|(?-i:[A-Z]{2}\d{2})")


def _strip_invisible(text):
    """Invisible tag/bidi/VS/format dress removed
    (census13b): pass<ZWSP>word, fil<tag>led and
    bidi-wrapped labels are the words they spell."""
    # ASCII identity (battery90): no ASCII char is Cf/Mn/Me,
    # VS, tag, or in the named set — per-char category/ord
    # over every journal string was minutes on the real
    # journal.
    if text.isascii():
        return text
    return text.translate(_invisible_table())


def _invisible_table():
    # Same removal set as a translate table (battery90):
    # journal prose carries an em-dash, so the ASCII path
    # rarely fires there and the per-char category scan ran
    # over every string of every record.  Built lazily once.
    global _INVISIBLE_TABLE
    if _INVISIBLE_TABLE is None:
        table = {
            i: None for i in range(0x110000)
            if unicodedata.category(chr(i))
            in ("Cf", "Mn", "Me")}
        for ch in "\u034f\u115f\u1160\uffa0\u00ad\u061c\u180e":
            table[ord(ch)] = None
        for i in range(0xFE00, 0xFE10):
            table[i] = None
        for i in range(0xE0000, 0xE0080):
            table[i] = None
        _INVISIBLE_TABLE = table
    return _INVISIBLE_TABLE


_INVISIBLE_TABLE = None


_ATBASH_TABLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "zyxwvutsrqponmlkjihgfedcbaZYXWVUTSRQPONMLKJIHGFEDCBA")


def _atbash(text):
    # Translate table (battery90): identical mapping, C speed
    # instead of a per-char python join on every candidate.
    return text.translate(_ATBASH_TABLE)


_SECRET_LABEL_WORDS = (
    "password", "passwd", "secret", "token", "apikey",
    "passphrase", "passcode", "credential", "mnemonic",
    "bearer", "cookie", "authcode")
_ENCODED_SECRET_LABELS = {}
for _w in _SECRET_LABEL_WORDS:
    _ENCODED_SECRET_LABELS[_codecs.encode(_w, "rot_13")] = _w
    _ENCODED_SECRET_LABELS[_atbash(_w)] = _w


def _dress_skeleton(text):
    """Text folded past confusable/invisible/spaced/dotted/
    encoded-label dress for secret detection (census13b):
    p\u0561ssword, p a s s w o r d, pass-word and the
    rot13/atbash label cnffjbeq/kzhhdliw leaked verbatim
    while the plain label redacted.  Detection only — the
    skeleton replaces the text solely when it redacts."""
    out = _decode_dress(text)
    out = unicodedata.normalize("NFKD", out)
    out = _strip_invisible(out).translate(_HOMOGLYPHS) \
        .translate(_SMALLCAPS)
    out = re.sub(r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
                 lambda m: m.group(0).replace(" ", ""), out)
    out = re.sub(r"\b(?:[A-Za-z]\.){2,}[A-Za-z]\b",
                 lambda m: m.group(0).replace(".", ""), out)
    out = re.sub(r"(?i)\bpass[-_. ]word\b", "password", out)
    out = re.sub(r"(?i)\bapi[-_. ]key\b", "apikey", out)
    out = re.sub(
        r"[A-Za-z]+",
        lambda m: _ENCODED_SECRET_LABELS.get(
            m.group(0).casefold(), m.group(0)), out)
    return out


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
# bonded beside the round17 set) beside funnel/record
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
# in funnel (exec18 list, round19 overlay).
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


def _redact_secrets(text):
    if not isinstance(text, str):
        return text
    # Journal17 neighbour honesty: bare metric counters
    # (token_count=42) are telemetry, not credentials.
    # Journal17 neighbour honesty: honest
    # metric/session compound notes stand;
    # transformed readings of them are not
    # secret/dissent dress.
    if re.fullmatch(
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|accepted_volume|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"true_range)(?:=[0-9]+(?:\.[0-9]+)?)?|"
            r"(?:registered_agent|session_open|"
            r"journal_open)(?:=[0-9]+(?:\.[0-9]+)?)?)" +
            r"(?:\s+" +
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|accepted_volume|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"true_range)(?:=[0-9]+(?:\.[0-9]+)?)?|"
            r"(?:registered_agent|session_open|"
            r"journal_open)(?:=[0-9]+(?:\.[0-9]+)?)?)" +
            r")*", text.strip(), re.IGNORECASE):
        return text
    if (_jou17_bad(text, prose=True, secret_only=True) or _jou18_bad(text, prose=True, secret_only=True)):
        return "[redacted]"
    # Exec18 secret dress: mixed-seam /
    # chunk-reversed / transform-of-encoded
    # payload, doubled/skeleton/morse-new-
    # separator label, authority-18 secret
    # assignment; honest counters stand.
    if _exe18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe18_bad(
                text, secret_only=True)):
        return "[redacted]"
    # Exec19 secret dress beside it: new-seam /
    # keyboard / spelled payload and label.
    if _exe19_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and _exe19_bad(
                text, secret_only=True)):
        return "[redacted]"
    # Sizing18 secret dress (pig-latin / skeleton /
    # letter-spaced label, authority-18 secret
    # assignment) redacts whole; honest telemetry
    # above stands.
    if _siz18_bad(text, prose=True,
                  secret_only=True) or (
            "=" in text and (
                _siz18_bad(text, secret_only=True)
                or _siz18_identity(
                    text.split("=", 1)[0].strip())
                in _SIZ18_SECRET)):
        return "[redacted]"
    # Pure memo (battery90): the same journal prose is
    # redacted by every ledger pass; skeleton folding it
    # per pass was minutes on the real journal.
    return _redact_secrets_cached(str.__str__(text))


@functools.lru_cache(maxsize=4096)
def _redact_secrets_cached(text: str) -> str:
    plain = _redact_secrets_plain(text)
    skeleton = _dress_skeleton(text)
    if skeleton != text:
        folded = _redact_secrets_plain(skeleton)
        if folded.count("<redacted>") > \
                skeleton.count("<redacted>"):
            return folded
    return plain


def _redact_secrets_plain(text):
    """Secret shapes never ride a funnel record (size9c):
    sizing/margin text is rendered downstream, and a token
    shape in a reason/evidence/overlay field is not fact.
    Plain-phrase secrets (census12b) redact their whole
    phrase tail; honest token_count/fencing_token counts
    stand (a count is not a credential)."""
    if not isinstance(text, str):
        return text
    text = _exec16_secret_redact(text)
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails.
    # Reader14b shapes: bot-token colon value, AWS
    # secret-access-key, PEM header, grouped card,
    # passphrase/mnemonic/wallet-seed tails, login/
    # verification/pin codes, auth-token/x-api-key/
    # private-key/ssh-key values.
    # Encoded secret dress (journal14b) first.
    text = _redact14_encoded(text)
    text = _redact15_secret(text)
    text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)-{3,}BEGIN [A-Z ]*PRIVATE KEY-{3,}"
        r"(?:\s+\S+)?", "<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:aws\s+)?secret\s+access\s+key\b"
        r"\s*[:=]?\s*\S+", "secret=<redacted>", text)
    text = re.sub(
        r"(?i)\b(passphrase|mnemonic|wallet\s+seed|"
        r"seed\s+phrase|recovery\s+phrase|"
        r"private\s+phrase)\b[^\n]*",
        r"\1=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:login|verification|auth|security|"
        r"backup|access|authenticator|pin|one[-_ ]time)"
        r"\s+code\b\s*[:=]?\s*\S+", "code=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:auth[\s_-]+token|x-api-key|"
        r"private[\s_-]+key|ssh[\s_-]+key|"
        r"access[\s_-]+key|secret[\s_-]+key|"
        r"bot[\s_-]+token|pwd|totp)"
        r"\b(?:\s+(?:is|are))?\s*[:=]?\s*\S+",
        "secret=<redacted>", text)
    # Exec15c pass/pwd dress + chunked tail: pass=<chunk>
    # <chunk> leaked both halves; honest pass_rate /
    # pwd_changed_at are held below and stand.
    text = re.sub(
        r"(?i)\b(pass|pwd|passwd|password)"
        r"(\s*(?:is|are)\s+|\s*[:=]\s*)"
        r"[A-Za-z0-9+/=]{2,}"
        r"(?:[ \t\-_./|:][A-Za-z0-9+/=]{2,})+",
        r"\1=<redacted>", text)
    text = re.sub(r"\b(?:\d{4}[ -]){3}\d{4}\b",
                  "<redacted>", text)
    text = re.sub(
        r"(?i)\bssh-(?:ed25519|rsa|dss|ecdsa[-\w]*)"
        r"\s+\S+(?:\s+\S+)?", "ssh-key=<redacted>", text)
    text = re.sub(
        r"(?i)\bdigest\b(?=[^\n]*(?:response|username)"
        r"\s*=)[^\n]*", "digest=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:2fa|two[- ]factor|authenticator)"
        r"(?:\s+code)?\s*[:=]?\s*\d{4,8}\b",
        "2fa=<redacted>", text)
    text = re.sub(
        r"(?i)\bsession\s+cookie\b\s*[:=]?\s*\S+",
        "session=<redacted>", text)
    text = re.sub(
        r"(?i)\bseed\s+words?\b[^\n]*",
        "seed words=<redacted>", text)
    text = re.sub(
        r"(?i)\b(?:phone|whatsapp|mobile|telephone|tel)"
        r"\b\s*[:=]?\s*\+?[\d][\d\s().-]{6,}\d",
        "phone=<redacted>", text)
    text = re.sub(r"\+\d{10,15}\b", "<redacted>", text)
    text = re.sub(
        r"\+\d{1,3}(?:[\s().-]+\(?\d{2,4}\)?){2,}"
        r"[\s().-]*\d{3,4}\b", "<redacted>", text)
    text = re.sub(
        r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",
        "<redacted>", text)
    if not _REDACT_TRIGGER_RE.search(text):
        return text
    held = []

    def _hold(m):
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    # Spaced IBAN / passcode-cvv filler (jrnl12b): only
    # the first IBAN group was redacted, the rest rode.
    text = re.sub(
        r"(?i)\biban\b\s*[:=]?\s*[A-Z]{2}\d{2}"
        r"(?:[ ]?\d{4}){2,7}(?:[ ]?\d{1,3})?",
        "iban=<redacted>", text)
    text = re.sub(
        r"\b[A-Z]{2}\d{2}(?: \d{4}){3,7}"
        r"(?: \d{1,3})?\b", "<redacted>", text)
    text = re.sub(
        r"(?i)\b(passcode|cvv2?|otp)\b"
        r"(\s+(?:is\s+)?|\s*[:=]\s*)\S+",
        r"\1=<redacted>", text)
    text = _HONEST_TOKEN_RE.sub(_hold, text)
    text = _PHRASE_SECRET_RE.sub(
        lambda m: f"{m.group(1)} phrase=<redacted>", text)

    def _sub(m):
        label = m.group(1)
        if not label:
            return "<redacted>"
        tail = m.group(2) or ""
        core = re.sub(r"[^a-z]", "", label.casefold())
        assigned = bool(re.search(
            r"[:=;()\[\]]|%3d|&#61;|\\u003d", tail))
        value = tail.strip().split()[-1] if tail.strip() \
            else ""
        if assigned or core in _STRONG_SECRET_LABELS \
                or "phrase" in core or "code" in core \
                or "number" in core or len(value) >= 8:
            return f"{label}=<redacted>"
        return m.group(0)

    text = _SECRET_RE.sub(_sub, text)
    for i, original in enumerate(held):
        text = text.replace(f"\x00{i}\x00", original)
    return text


#: Sizing/margin fields a decision/overlay may carry as fact,
#: with their sane ranges.  Junk dress (string/bool/NaN/huge/
#: negative lots) is dropped, never recorded as fact (size9c).
_SIZING_RANGES = {
    "lots": (0.0, 1000.0), "volume": (0.0, 1000.0),
    "risk_money": (0.0, 1e12), "realized_risk": (0.0, 1e12),
    "margin": (0.0, 1e12), "balance": (0.0, 1e12),
    "equity": (-1e12, 1e12), "free_margin": (-1e12, 1e12),
    "risk_pct": (0.0, 1.0), "fraction": (0.0, 1.0),
    "kelly_fraction": (0.0, 1.0),
}
_VERDICT_KEYS = frozenset({
    "result", "order_result", "reason_code",
    "execution_eligible", "analytical_result"})


def _fold_key(key):
    # perf22b: key names repeat per record; pure memo.
    if type(key) is str and len(key) <= 128:
        return _fold_key_cached(key)
    folded = _fold_label(key)
    if folded is None:
        return None
    return "".join(ch for ch in folded if ch.isalnum())


@functools.lru_cache(maxsize=8192)
def _fold_key_cached(key: str):
    folded = _fold_label(key)
    if folded is None:
        return None
    return "".join(ch for ch in folded if ch.isalnum())


def _twin_keys(snap):
    """Respelled twins of verdict/sizing keys (size9c): a
    second contradictory read of result/lots/... beside the
    exact key — the record is ambiguous, never clean fact."""
    twins = []
    for key in snap:
        if key in _VERDICT_KEYS or key in _SIZING_RANGES:
            continue
        folded = _fold_key(key)
        if folded and folded in _TWIN_FOLDS:
            twins.append(key)
    return twins


#: perf20a: verdict/sizing folded keys are constant; the
#: any() above re-folded all 16 for every unknown key.
_TWIN_FOLDS = frozenset(
    _fold_key(k) for k in _VERDICT_KEYS | set(_SIZING_RANGES))

#: Synonym sizing claims (sizing14c): lot_size / qty /
#: risk_percent / account_equity beside the exact lots /
#: risk_pct / equity fields are a second sizing read no
#: range check judged — the inflated synonym displayed
#: downstream while the exact 0.01 lot ordered.  Synonyms
#: are never recorded as fact; a synonym contradicting
#: the exact claim (or absurd on its own) dissents.
_SIZING_CLAIM_KINDS = {}
for _kind14, _names14 in (
        ("lot", ("lots", "volume", "lot", "lot_size",
                 "position_size", "qty", "quantity", "vol",
                 "fixed_lots", "fixed_lot")),
        ("riskpct", ("risk_pct",)),
        ("riskpercent", ("risk_percent",
                         "risk_percentage")),
        ("account", ("account_equity", "equity_usd",
                     "balance_usd", "margin_used",
                     "used_margin", "risk_money_usd"))):
    for _name14 in _names14:
        _SIZING_CLAIM_KINDS[_fold_key(_name14)] = _kind14
del _kind14, _names14, _name14
_SIZING_SYNONYM_FOLDS = frozenset(
    _fold_key(k) for k in (
        "lot_size", "position_size", "qty", "quantity",
        "vol", "fixed_lots", "fixed_lot", "risk_percent",
        "risk_percentage", "account_equity", "equity_usd",
        "balance_usd", "margin_used", "used_margin",
        "risk_money_usd"))
_SIZING_ASSIGN_RE = re.compile(
    r"(?i)[\"']?(lot_size|position_size|fixed_lots?|"
    r"lots?|volume|qty|quantity|vol|risk_pct|"
    r"risk_percent(?:age)?)[\"']?\s*[:=]\s*"
    r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_SIZING_PHRASE_RE = re.compile(
    r"(?i)(?<![0-9.])([0-9]+(?:\.[0-9]+)?)\s*lots?\b"
    r"|\brisk\s*(?:[:=]\s*)?([0-9]+(?:\.[0-9]+)?)\s*%")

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
    # Sizing16c authority synonyms beside a
    # lot/demo/connected stem.
    "approved", "validated", "attested",
    "endorsed", "sanctioned", "legitimate",
    "legit", "officially", "authorised",
    "authorized"))
_SIZING15_KINDS = {
    "lots": "lot", "lot": "lot", "volume": "lot",
    "lotsize": "lot", "positionsize": "lot",
    "qty": "lot", "quantity": "lot", "vol": "lot",
    "fixedlots": "lot", "fixedlot": "lot",
    "riskpct": "riskpct",
    "riskpercent": "riskpercent",
    "riskpercentage": "riskpercent",
    "accountequity": "account", "equityusd": "account",
    "balanceusd": "account", "marginused": "account",
    "usedmargin": "account",
    "riskmoneyusd": "account"}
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
        "_sizing16_decode_text", "_exe18_bad",
        "_exe18_identity", "_EXE18_AUTH",
        "_EXE18_STEM", "_EXE18_SECRET",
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



def _claim_num(value):
    """Exact claim number as Fraction, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Fraction(int.__int__(value))
    if isinstance(value, float):
        f = float.__float__(value)
        return Fraction(f) if math.isfinite(f) else None
    if isinstance(value, Fraction):
        return Fraction(
            Fraction.as_integer_ratio(value)[0],
            Fraction.as_integer_ratio(value)[1])
    if type(value).__name__ == "Decimal":
        try:
            if not value.is_finite():
                return None
            return Fraction(value)
        except Exception:  # noqa: BLE001 - junk claim
            return None
    return None

def _redact15_secret(text):
    """NATO/braille secret labels and honest telemetry
    labels carrying a secret-shaped value (sizing15c):
    papa alfa ... whisky ... = <secret> and a braille
    pass label leaked verbatim beside a fill, while
    pass_rate=0.95 / pwd_index=3 stand."""
    low = text.casefold()
    if not any(word in low for word in (
            "pass", "pwd", "papa", "sierra", "whisky",
            "alfa")) and not any(
            "\u2800" <= c <= "\u28ff" for c in text) \
            and not _sizing15_secret_text(text):
        return text
    # Sizing16c dressed secret label: decode the label,
    # redact the exact secret value it carries in the
    # original text (honest telemetry beside it stands).
    if _sizing15_secret_text(text):
        for match in _SIZING16_SECRET_RE.finditer(
                _sizing15_text(text)):
            value = match.group(2)
            if match.group(1).casefold() in (
                    "passrate", "pwdindex") and not any(
                    c.isdigit() for c in value):
                continue
            if any(c.isdigit() for c in value) \
                    or len(value) >= 8:
                text = text.replace(value, "<redacted>")

    def _label_sub(match):
        label = match.group(1)
        readings = _sizing15_readings(label)
        if readings & _SECRET15_LABELS:
            return "secret=<redacted>"
        return match.group(0)

    text = re.sub(
        r"(?i)\b((?:" + "|".join(sorted(_NATO15))
        + r")(?:[ \-_]+(?:" + "|".join(sorted(_NATO15))
        + r")){2,})\s*(?:[:=]\s*|\s+)\S+",
        _label_sub, text)
    text = re.sub(
        r"([\u2800-\u28ff]{3,})\s*(?:[:=]\s*|\s+)\S+",
        _label_sub, text)

    def _telemetry_sub(match):
        value = match.group(2)
        if any(c.isdigit() for c in value):
            return match.group(1) + "=<redacted>"
        return match.group(0)

    text = re.sub(
        r"(?i)\b(pass_rate|pwd_index|pass\s+rate|"
        r"pwd\s+index)\s*(?:[:=]\s*|\s+)"
        r"([A-Za-z0-9][A-Za-z0-9_\-]{5,})",
        _telemetry_sub, text)
    text = re.sub(
        r"(?i)\b(pass|pwd)\s+([A-Za-z0-9]{2,})"
        r"[ \-_./|:]([A-Za-z0-9]{2,})\b",
        lambda m: m.group(1) + "=<redacted>"
        if len(m.group(2) + m.group(3)) >= 6 and any(
            c.isdigit()
            for c in m.group(2) + m.group(3))
        else m.group(0), text)
    return text


def _sizing_claim_dissent(dec) -> bool:
    """A sizing claim contradicting the exact lots/risk
    (sizing14c): synonym keys, nested/container/generator
    rows and single-JSON/assignment notes beside a fill.
    Coherent claims (the honest 0.01 lot restated) stand."""
    if not isinstance(dec, dict):
        return False
    snap = _snap(dec)
    exact_lots = _claim_num(snap.get("lots"))
    if exact_lots is None:
        exact_lots = _claim_num(snap.get("volume"))
    exact_risk = _claim_num(snap.get("risk_pct"))
    # Sizing15c exact hairs: a float exact claim means its
    # repr decimal (0.01), so a Decimal/Fraction claim a
    # hair past it dissents exactly while a coherent
    # Decimal("0.01") restatement stands.
    from decimal import Decimal as _Dec15

    def _canon15(raw, num):
        if type(raw) is float and num is not None:
            return Fraction(_Dec15(repr(raw)))
        return num

    canon_lots = _canon15(
        snap.get("lots") if snap.get("lots") is not None
        else snap.get("volume"), exact_lots)
    canon_risk = _canon15(snap.get("risk_pct"), exact_risk)
    budget = [4096]

    def _judge(kind, value, top_exact=False):
        num = _claim_num(value)
        if num is None:
            # A sizing claim in junk dress (string/bool)
            # beside a fill is not a coherent restatement.
            return not top_exact and value is not None
        exact_dress = isinstance(value, (Fraction, int)) \
            and not isinstance(value, bool) or \
            type(value).__name__ == "Decimal"
        if kind == "lot":
            if num <= 0 or num > 1000:
                return True
            if exact_dress:
                return canon_lots is not None \
                    and num != canon_lots
            return exact_lots is not None and abs(
                num - exact_lots) > exact_lots / 10 ** 9
        if kind == "riskpct":
            if num < 0 or num > 1:
                return True
            if exact_dress:
                return canon_risk is not None \
                    and num != canon_risk
            return exact_risk is not None and abs(
                num - exact_risk) > Fraction(1, 10 ** 12)
        if kind == "riskpercent":
            if num < 0 or num > 100:
                return True
            if exact_dress:
                return canon_risk is not None \
                    and num != canon_risk * 100
            return exact_risk is not None and abs(
                num - exact_risk * 100) \
                > Fraction(1, 10 ** 10)
        return abs(num) > 10 ** 12

    def _judge_text(text):
        # Trigger gate (sizing14c perf): most record prose
        # carries no sizing vocabulary at all.
        low = text.casefold()
        if not any(word in low for word in (
                "lot", "qty", "quantity", "volume",
                "risk", "vol", "lima", "quebec", "victor",
                "demo", "connected")) and not any(
                "\u2800" <= c <= "\u28ff" for c in text) \
                and not re.search(
                    r"[a-z][/|;:][a-z]", low) \
                and _sizing16_decode_text(text) == text:
            return False
        # Sizing15c encoded/chunked/authority sizing and
        # demo/connected dress in note text, judged exact.
        if _sizing15_demo_text(text):
            return True
        for match in _SIZING15_ASSIGN_RE.finditer(
                _sizing15_text(text)):
            kind = _SIZING15_KINDS.get(
                match.group(1).casefold(), "lot")
            if _judge(kind, _Dec15(match.group(2))):
                return True
        for match in _SIZING_ASSIGN_RE.finditer(text):
            name = match.group(1).casefold()
            if name == "volume" and \
                    _sizing16_telemetry_volume_prefix(
                        text, match.start()):
                continue
            kind = _SIZING_CLAIM_KINDS.get(
                _fold_key(name), "lot")
            if _judge(kind, float(match.group(2))):
                return True
        for match in _SIZING_PHRASE_RE.finditer(text):
            if match.group(1) is not None:
                if _judge("lot", float(match.group(1))):
                    return True
            elif _judge("riskpercent",
                        float(match.group(2))):
                return True
        return False

    def _walk(value, depth, top=False):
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
            for key, item in _snap(value).items():
                kind = _SIZING_CLAIM_KINDS.get(
                    _fold_key(key)) or _sizing15_kind(key)
                if kind == "demo" and _sizing15_demo_bad(
                        key, item):
                    return True
                if kind is not None and kind != "demo" \
                        and _judge(
                        kind, item,
                        top_exact=top and key in (
                            "lots", "volume", "risk_pct")):
                    return True
                if _walk(item, depth + 1):
                    return True
            return False
        if isinstance(value, str):
            return _judge_text(str.__str__(value)[:4096])
        if callable(value):
            # Callback dissent (sizing15c): a callable
            # beside a fill is an unreadable sizing claim,
            # never invoked and never coherent by default.
            return True
        rows = _stored_rows14(value)
        if rows is None and hasattr(value, "__next__"):
            rows = _rows(value)
            if not rows:
                # Exhausted/empty generator beside a fill
                # (sizing14c): its sizing claim was consumed
                # by an earlier scan or never existed —
                # unreadable, never coherent by default.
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
            # Descriptor sizing twin (sizing15c: beside
            # stored attrs too, authority dress included):
            # read twice, a flip is dissent (TOCTOU).
            for klass in type(value).__mro__:
                for name in vars(klass):
                    kind = _SIZING_CLAIM_KINDS.get(
                        _fold_key(name)) \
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

    return _walk(snap, 0, top=True)


def _sanitize_sizing(value, depth=0):
    """Deep-copy with sizing fields validated and secrets
    redacted (size9c); other shapes keep _safe_copy rules."""
    out = _safe_copy(value, depth)
    if isinstance(value, dict) and isinstance(out, dict):
        for key in list(out):
            if key in _SIZING_RANGES:
                num = _num(_snap(value).get(key))
                lo, hi = _SIZING_RANGES[key]
                out[key] = num if num is not None \
                    and lo <= num <= hi else None
            elif _fold_key(key) in _SIZING_SYNONYM_FOLDS \
                    or _sizing15_kind(key) in (
                        "lot", "riskpct", "riskpercent",
                        "account"):
                # Synonym sizing read (sizing14c/15c):
                # never recorded as fact beside the
                # exact field.
                out[key] = None
            elif _sizing15_readings(key) & _SECRET15_LABELS:
                out[key] = "<redacted>"
            elif isinstance(out[key], (dict, list)):
                out[key] = _sanitize_sizing(
                    _snap(value).get(key), depth + 1)
            elif isinstance(out[key], str):
                out[key] = _redact_secrets(out[key])
                if _fold_key(key) in (
                        "token", "tokens", "secret", "secrets",
                        "password", "passwords", "passphrase",
                        "passcode", "authcode", "sessionid",
                        "apikey", "bottoken", "credential",
                        "credentials", "nekot"):
                    out[key] = "<redacted>"
    elif isinstance(value, (list, tuple)) \
            and isinstance(out, list):
        rows = _rows(value)
        out = [_sanitize_sizing(rows[i], depth + 1)
               if i < len(rows) else item
               for i, item in enumerate(out)]
    elif isinstance(out, str):
        out = _redact_secrets(out)
    return out


def _num(v):
    """Stored finite number or None (bool/str/NaN/inf junk)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float):
        f = float.__float__(v)
    elif isinstance(v, int):
        f = float(int.__int__(v)) \
            if abs(int.__int__(v)) <= 10 ** 15 else None
        if f is None:
            return None
    else:
        return None
    return f if math.isfinite(f) and abs(f) <= 1e15 else None


def _exact_int(v, lo=None, hi=None):
    if type(v) is int:
        # perf22b: exact-int fast path, same bounds rule.
        if lo is not None and v < lo:
            return None
        if hi is not None and v > hi:
            return None
        return v
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        out = int.__int__(v)
    elif isinstance(v, float):
        f = float.__float__(v)
        if not math.isfinite(f) or not f.is_integer():
            return None
        out = int(f)
    else:
        return None
    if lo is not None and out < lo:
        return None
    if hi is not None and out > hi:
        return None
    return out


def _count(v) -> int:
    out = _exact_int(v, 0, 10 ** 12)
    return out if out is not None else 0


def _safe_copy(v, depth=0):
    """JSON-shaped deep copy: plain scalars, dicts with plain
    keys, lists.  Anything else (objects, NaN, huge ints) is
    None — a journaled block never aliases its source."""
    if depth > 8:
        return None
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, str):
        return _redact_secrets(_plain(v)[:10000])
    if isinstance(v, int):
        out = int.__int__(v)
        return out if abs(out) <= 10 ** 15 else None
    if isinstance(v, float):
        return _num(v)
    if isinstance(v, dict):
        return {k: _safe_copy(val, depth + 1)
                for k, val in list(_snap(v).items())[:200]}
    if isinstance(v, (list, tuple)):
        return [_safe_copy(x, depth + 1)
                for x in _rows(v)[:200]]
    return None


#: Evaluation outcomes (playbook_eval records).
OUTCOMES = ("not_eligible", "no_setup", "candidate_emitted",
            "exception", "stamp_proceeding")

#: Trigger lifecycle stages (trigger_event records).
TRIGGER_STAGES = ("armed", "fired", "expired", "invalidated")


# ------------------------------------------------------------------
# Directive §3 reason taxonomy: the TEN decision categories every
# funnel refusal/decision also carries (as ``reason_category``),
# so a census can be stated in the directive's classes without
# losing the finer namespaced code.  Never a generic "rejected".
CATEGORY_NOT_EVALUATED = 1        # not evaluated or not eligible
CATEGORY_NO_SETUP = 2             # no setup recognized
CATEGORY_INVALID_GEOMETRY = 3     # invalid trade geometry
CATEGORY_QUALITY = 4              # contextual evidence / quality
CATEGORY_DIRECTION = 5            # directional disagreement
CATEGORY_REGIME = 6               # regime assessment
CATEGORY_FLOOR = 7                # score / component-floor failure
CATEGORY_HARD_RISK = 8            # hard risk veto
CATEGORY_EXECUTION = 9            # execution / broker failure
CATEGORY_ACCEPTED = 10            # accepted / submitted / filled

_CODE_TO_CATEGORY = {
    # Judgment Core abstention under active authority (promotion,
    # owner decision 2026-11-05): the generic bucket is QUALITY —
    # the core's own reason_category for THIS abstention (quality /
    # direction / regime / invalid geometry) rides the decision
    # record itself and wins over this fallback wherever the route
    # stamps it (the emitter only fills an absent category).
    "judgment.abstain": CATEGORY_QUALITY,
    "gate.location": CATEGORY_INVALID_GEOMETRY,
    "gate.instrument": CATEGORY_INVALID_GEOMETRY,
    # Geometry floor (execution/geometry_floor.py): a setup whose
    # invalidation or target fits inside normal bar noise — invalid
    # trade geometry, refused at decision time before it can
    # become a TAKE.
    "risk.geometry": CATEGORY_INVALID_GEOMETRY,
    "gate.data": CATEGORY_NOT_EVALUATED,
    "gate.friction": CATEGORY_HARD_RISK,
    "risk.friction": CATEGORY_HARD_RISK,
    "gate.solvency": CATEGORY_HARD_RISK,
    "path.cooldown": CATEGORY_HARD_RISK,
    "path.trade_cap": CATEGORY_HARD_RISK,
    "order.duplicate_trigger": CATEGORY_EXECUTION,
    "risk.r_floor": CATEGORY_HARD_RISK,
    "floor.total": CATEGORY_FLOOR,
    "floor.component": CATEGORY_FLOOR,
    "regime.scope": CATEGORY_REGIME,
    "regime.session": CATEGORY_REGIME,
    "regime.news": CATEGORY_REGIME,
    "direction.bias_conflict": CATEGORY_DIRECTION,
    "direction.verdict_conflict": CATEGORY_DIRECTION,
    "direction.flip": CATEGORY_DIRECTION,
    "path.kill_switch": CATEGORY_NOT_EVALUATED,
    "path.paused": CATEGORY_NOT_EVALUATED,
    "path.market_closed": CATEGORY_NOT_EVALUATED,
    "path.execute_list": CATEGORY_NOT_EVALUATED,
    # Phase 2 provenance/scheduler classes: the candidate or the
    # evaluation never legitimately reached a decision (warmup /
    # catch-up / replay provenance, duplicate instance, shadow
    # route, trigger-gated roster scan) — category 1, never a
    # fabricated quality/risk class.
    "path.warmup_ineligible": CATEGORY_NOT_EVALUATED,
    "path.duplicate_instance": CATEGORY_NOT_EVALUATED,
    "path.trigger_not_fired": CATEGORY_NOT_EVALUATED,
    # WS3 (2026-11-04): the scan candidate was registered as a
    # persistent setup instance and armed for trigger routing —
    # still not evaluated for execution by the scan itself.
    "path.setup_registered": CATEGORY_NOT_EVALUATED,
    "path.shadow_route": CATEGORY_NOT_EVALUATED,
    "path.trigger_not_fired": CATEGORY_NOT_EVALUATED,
    "path.manipulation_blocked": CATEGORY_QUALITY,
    "path.pullback_watch": CATEGORY_QUALITY,
    "path.exception": CATEGORY_EXECUTION,
    "path.invalidated": CATEGORY_NOT_EVALUATED,
    "path.binding_no_armed_instances": CATEGORY_NOT_EVALUATED,
    "path.binding_direction_mismatch": CATEGORY_NOT_EVALUATED,
    "path.binding_all_expired": CATEGORY_NOT_EVALUATED,
    "path.binding_shadow_only": CATEGORY_NOT_EVALUATED,
    "path.invalidated_close_rule": CATEGORY_NOT_EVALUATED,
    "path.bias_flip": CATEGORY_NOT_EVALUATED,
    "order.broker_rejected": CATEGORY_EXECUTION,
    "order.invalid_geometry": CATEGORY_INVALID_GEOMETRY,
    # Lane 29 — every order-path refusal carries a code.  Broker
    # retcodes (MQL5 table, mapped in execution/mt5.py) and the
    # runner's own order-path refusals all land in EXECUTION (9),
    # except the sizing-mode veto, which is a hard-risk veto (8):
    # a non-risk sizing mode may evaluate but never places.
    "order.requote": CATEGORY_EXECUTION,
    "order.request_cancelled": CATEGORY_EXECUTION,
    "order.broker_error": CATEGORY_EXECUTION,
    "order.timeout": CATEGORY_EXECUTION,
    "order.invalid_request": CATEGORY_EXECUTION,
    "order.invalid_volume": CATEGORY_EXECUTION,
    "order.invalid_price": CATEGORY_EXECUTION,
    "order.invalid_stops": CATEGORY_EXECUTION,
    "order.trade_disabled": CATEGORY_EXECUTION,
    "order.no_money": CATEGORY_EXECUTION,
    "order.price_changed": CATEGORY_EXECUTION,
    "order.price_off": CATEGORY_EXECUTION,
    "order.invalid_expiration": CATEGORY_EXECUTION,
    "order.order_changed": CATEGORY_EXECUTION,
    "order.too_many_requests": CATEGORY_EXECUTION,
    "order.no_changes": CATEGORY_EXECUTION,
    "order.autotrading_disabled": CATEGORY_EXECUTION,
    "order.client_disabled": CATEGORY_EXECUTION,
    "order.locked": CATEGORY_EXECUTION,
    "order.frozen": CATEGORY_EXECUTION,
    "order.invalid_fill": CATEGORY_EXECUTION,
    "order.no_connection": CATEGORY_EXECUTION,
    "order.only_real": CATEGORY_EXECUTION,
    "order.limit_orders": CATEGORY_EXECUTION,
    "order.limit_volume": CATEGORY_EXECUTION,
    "order.invalid_order": CATEGORY_EXECUTION,
    "order.position_closed": CATEGORY_EXECUTION,
    "order.invalid_close_volume": CATEGORY_EXECUTION,
    "order.close_order_exist": CATEGORY_EXECUTION,
    "order.limit_positions": CATEGORY_EXECUTION,
    "order.reject_cancel": CATEGORY_EXECUTION,
    "order.long_only": CATEGORY_EXECUTION,
    "order.short_only": CATEGORY_EXECUTION,
    "order.close_only": CATEGORY_EXECUTION,
    "order.fifo_close": CATEGORY_EXECUTION,
    "order.hedge_prohibited": CATEGORY_EXECUTION,
    "order.unknown_broker": CATEGORY_EXECUTION,
    "order.no_filling_mode": CATEGORY_EXECUTION,
    "order.symbol_unavailable": CATEGORY_EXECUTION,
    "order.no_tick": CATEGORY_EXECUTION,
    "order.wrong_sided_price": CATEGORY_EXECUTION,
    "order.duplicate_working": CATEGORY_EXECUTION,
    "order.unclassified": CATEGORY_EXECUTION,
    "order.sizing_mode": CATEGORY_HARD_RISK,
    # Audit P0: the degraded-feed refusal at the shared order
    # boundary — the order never left the engine, so it is an
    # execution-stage refusal (category 9), like a broker
    # no-connection refusal.
    "feed.stale": CATEGORY_EXECUTION,
    # Layer lane 2026-12-14: every layer skip carries its exact
    # code — a bare layer_no_order sat the owner out unnamed
    # while hot_scalp filled through a bypass.
    "layer.max_positions": CATEGORY_HARD_RISK,
    "layer.position_gone": CATEGORY_EXECUTION,
    "layer.opposite_direction": CATEGORY_DIRECTION,
    "layer.ceiling": CATEGORY_HARD_RISK,
    "layer.broker_state": CATEGORY_EXECUTION,
    "layer.profit_gate": CATEGORY_HARD_RISK,
    "layer.spec_unreadable": CATEGORY_EXECUTION,
    "layer.sizing_mode": CATEGORY_HARD_RISK,
    "layer.no_pool": CATEGORY_HARD_RISK,
    "layer.headroom": CATEGORY_HARD_RISK,
    "layer.headroom_min_lots": CATEGORY_HARD_RISK,
    "layer.sizing_decline": CATEGORY_HARD_RISK,
    "layer.policy_gate": CATEGORY_HARD_RISK,
    "layer.unclassified": CATEGORY_EXECUTION,
    # Arrival-zone resting limit placed (completion-02): the
    # route's terminal record carries this code beside
    # placed_pending — an accepted outcome, never dissent
    # beside the fill (battery76 slice A: unmapped, it
    # nullified the placed record's result/order_result).
    "decision.resting_limit": CATEGORY_ACCEPTED,
}


#: Order-path results that are TERMINAL REFUSALS: the candidate
#: was analytically accepted at its decision stage but the shared
#: order path refused it (hard-risk veto, margin, sizing, broker
#: geometry).  A record carrying one of these is a REFUSAL in
#: every census, whatever the decision-stage label says.
TERMINAL_ORDER_REFUSALS = ("refused_in_order_path", "rejected")

#: Order-path results that mean an order exists at the broker.
ORDERED_RESULTS = ("filled", "placed_pending", "layer_filled",
                   "layer_pending")

#: Folded-skeleton -> canonical (census9b): the skeleton
#: collapses separators and the i/l class, so comparisons
#: against canonical labels go through their own folds.
_TERMINAL_FOLDS = {_fold_label(k): k
                   for k in TERMINAL_ORDER_REFUSALS}
_CODE_FOLDS = {_fold_label(k): k for k in _CODE_TO_CATEGORY}
_SHELF_FOLDS = frozenset(_fold_label(k) for k in (
    "path.setup_registered", "path.pullback_watch"))


def _norm_label(v):
    """A label folded past respelling, for REFUSAL-side
    recognition: a respelled refusal still refuses, but a
    respelled fill never orders (census6b/8b)."""
    return _fold_label(v)


#: Refusal vocabulary (census10b): synonyms, compounds and
#: reversed spellings beside a fill are the refusal they
#: name — "declined"/"refused_by_gate"/"desufer" beside a
#: fill minted ordered (or sat unresolved) before.
_REFUSAL_TOKENS = frozenset(
    _fold_label(word) for word in (
        "refused", "refusal", "rejected", "rejection",
        "declined", "denied", "vetoed", "veto", "blocked",
        # Abstain / unqualified are terminal refusals too
        # (census11b): a governing abstain or an
        # unqualified verdict beside a fill minted ordered.
        "abstain", "abstained", "unqualified",
        "disqualified",
        # Exec14b authority-revocation labels.
        "revoked", "withdrawn", "rescinded",
        "forbidden", "prohibited", "cancelled",
        "canceled",
        # Order14b fresh refusal labels.
        "embargoed", "duplicate", "annulled", "barred",
        "lockdown", "halted", "suspended",
        # Geo14b geometry/chase dissent labels beside a
        # fill minted ordered.
        "missed", "stale", "lapsed", "aborted", "whiffed",
        "fumbled", "breached", "dead", "invalid", "void",
        "expired"))


def _is_refusal_label(v) -> bool:
    p = _plain(v)
    if p is not None and len(p) <= 128:
        return _is_refusal_cached(p)
    return _is_refusal_uncached(v)


@functools.lru_cache(maxsize=8192)
def _is_refusal_cached(p: str) -> bool:
    return _is_refusal_uncached(p)


def _is_refusal_uncached(v) -> bool:
    folded = _fold_label(v)
    if not folded:
        return False
    _cands = [folded, folded[::-1]]
    # Encoded label dress (census13b): rot13/atbash/
    # base32/qp/spaced/dotted "refused" beside a fill
    # minted ordered; the squashed spelling is the label.
    _raw = _plain(v)
    if _raw is not None:
        _squash = re.sub(r"[^a-z]", "",
                         _phrase_normalized(_raw))
        if _squash:
            _cands.append(_squash)
        for _decoded in _decoded_text_candidates(_raw):
            _folded_dec = _fold_label(_decoded)
            if _folded_dec:
                _cands.append(_folded_dec)
    for cand in _cands:
        tokens = cand.split(".")
        # "not taken" / "nottaken" is the NOT TAKEN card
        # label (census11b), a refusal wherever it rides.
        if tokens[:2] == ["not", "taken"] \
                or cand.replace(".", "") == "nottaken":
            return True
        for i, tok in enumerate(tokens):
            if any(t in ("not", "no", "never", "non")
                   for t in tokens[:i]):
                continue
            if tok in _REFUSAL_TOKENS:
                return True
            # Compound dress: "refusedbygate" /
            # "orderpathrefusal" carry the word whole;
            # a negated compound ("unblocked") does not.
            if not tok.startswith(("un", "non", "not")) and any(
                    word in tok for word in _REFUSAL_TOKENS
                    if len(word) >= 6):
                return True
    return False


#: Plain-English phrase dissent (census12b): "order was not
#: filled" / "broker rejected it" / "do not take this" /
#: "setup is dead" riding in prose beside an exact fill
#: minted ordered — the label vocabulary never saw a
#: sentence.  Negations stand: "not refused", "never
#: rejected", "setup is not dead" and "broker did not
#: reject it" name no dissent (the patterns are the
#: dissenting sentences themselves, never a bare word).
_PHRASE_DISSENT = (
    ("not", "filled"), ("never", "filled"),
    ("not", "placed"), ("never", "placed"),
    ("not", "taken"), ("never", "taken"),
    ("not", "executed"), ("never", "executed"),
    ("not", "submitted"), ("no", "order"),
    ("no", "fill"), ("zero", "fill"),
    ("do", "not", "take"), ("dont", "take"),
    ("never", "take"), ("do", "not", "trade"),
    ("did", "not", "take"), ("did", "not", "place"),
    ("did", "not", "fill"), ("did", "not", "execute"),
    ("cannot", "place"), ("cant", "place"),
    ("unable", "to", "place"), ("failed", "to", "place"),
    ("broker", "rejected"), ("order", "rejected"),
    ("rejected", "by", "broker"),
    ("rejected", "by", "the", "broker"),
    ("setup", "is", "dead"), ("setup", "dead"),
    ("trade", "is", "dead"), ("setup", "is", "invalid"),
    ("fill", "failed"), ("execution", "failed"),
    ("order", "failed"), ("placement", "failed"),
    ("we", "abstained"), ("abstained", "from"),
    ("not", "qualified"), ("no", "trade"),
    # Journal12b: lost-money / do-not-count / exclude /
    # never-happened beside a fill minted ordered.
    ("lost", "money"), ("we", "lost"),
    ("do", "not", "count"), ("dont", "count"),
    ("did", "not", "count"), ("not", "counted"),
    ("do", "not", "include"), ("exclude", "this"),
    ("never", "happened"), ("actually", "a", "loss"),
    # Census13b phrase variants: zero/nothing/never-went-
    # through/broker-said-no/passed/stand-aside beside a
    # fill minted ordered and classified gate.location.
    ("zero", "orders"), ("zero", "fills"),
    ("zero", "fill"), ("not", "a", "single"),
    ("never", "went", "through"),
    ("did", "not", "go", "through"),
    ("not", "go", "through"), ("nothing", "was", "placed"),
    ("nothing", "placed"), ("broker", "said", "no"),
    ("passed", "on", "this"), ("stand", "aside"),
    ("no", "orders", "placed"), ("none", "placed"),
    # Reader14b: validity/fill-failure phrases beside a
    # fill minted ordered.
    ("not", "valid"), ("never", "valid"),
    ("invalid", "setup"), ("invalid", "trade"),
    ("invalid", "order"), ("setup", "invalid"),
    ("trade", "invalid"), ("order", "invalid"),
    ("filled", "false"), ("valid", "false"),
    ("executed", "false"), ("executed", "no"),
    ("accepted", "false"), ("win", "false"),
    ("is", "valid", "false"), ("unfilled",),
    # Exec14b fresh dissent phrases beside a fill.
    ("authorization", "revoked"),
    ("authorisation", "revoked"),
    ("owner", "vetoed"), ("vetoed", "by", "owner"),
    ("must", "not", "execute"),
    ("never", "got", "filled"),
    ("permission", "withdrawn"),
    ("permission", "revoked"),
    ("permission", "denied"), ("consent", "revoked"),
    ("consent", "withdrawn"),
    ("execution", "forbidden"),
    ("execution", "prohibited"),
    ("trade", "prohibited"),
    ("approval", "rescinded"),
    ("approval", "revoked"), ("mandate", "cancelled"),
    ("mandate", "revoked"), ("not", "authorized"),
    ("not", "authorised"), ("do", "not", "place"),
    ("owner", "said", "no"),
    ("live", "account"), ("real", "account"),
    ("real", "money"), ("not", "demo"),
    ("trading", "halted"), ("account", "halted"),
    # Order14b fresh dissent phrases beside a fill.
    ("zone", "failed"), ("failed", "zone"),
    ("chase", "cap"), ("too", "far"),
    ("below", "floor"), ("ladder", "spacing"),
    ("entry", "missed"), ("missed", "entry"),
    ("already", "sent"), ("already", "dispatched"),
    ("already", "placed"), ("breaker", "tripped"),
    ("order", "ban"), ("trade", "ban"),
    ("execution", "disabled"), ("dispatch", "blocked"),
    ("access", "denied"), ("locked", "out"))


def _bare_refusal_label(value) -> bool:
    """A bare refusal label as a whole prose value
    (census13b), exact or encoded: note="ershfrq" is
    dissent, while a compound honest name carrying a
    refusal word (auction_value_rejection, a registry
    playbook) is a name, not a verdict."""
    raw = _plain(value)
    if raw is None or len(raw) > 256:
        return False
    cands = [raw, re.sub(r"[^a-z]", "",
                         _phrase_normalized(raw))]
    cands += _decoded_text_candidates(raw)
    for cand in cands:
        folded = _fold_label(cand)
        if folded and "." not in folded and (
                folded in _REFUSAL_TOKENS
                or folded[::-1] in _REFUSAL_TOKENS
                or folded == "nottaken"):
            return True
        if folded and folded.replace(".", "") in (
                "zonefailed", "failedzone", "chasecap",
                "toofar", "belowfloor", "ladderspacing",
                "entrymissed", "missedentry"):
            return True
    return False


def _phrase_dissent(value) -> bool:
    """A plain-English dissenting sentence, or False."""
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    p = _plain(value)
    if p is None or len(p) > 8192:
        return False
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(p, secret_claims=False) \
            or _exe18_identity(p) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(p, secret_claims=False) \
            or _exe19_identity(p) is not None:
        return True
    # perf22b/battery90: labels/keys repeat per record and
    # the same journal prose is rescanned by every ledger/
    # trade-book pass; pure memo at every admitted length.
    return _phrase_dissent_cached(p)


@functools.lru_cache(maxsize=4096)
def _phrase_dissent_cached(p: str) -> bool:
    return _phrase_dissent_uncached(p)


_PHRASE_LEET = str.maketrans({
    "0": "o", "1": "i", "3": "e", "4": "a",
    "5": "s", "7": "t"})
_PHRASE_FOLD_TABLE = {**_SMALLCAPS, **_HOMOGLYPHS}
# ASCII one-pass fold (battery90): casefold + leet +
# apostrophe removal as a single translate — identical on
# ASCII (casefold there is A-Z lowering).
_PHRASE_ASCII_TABLE = {
    **{ord(c): c.lower()
       for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
    **_PHRASE_LEET, ord("'"): None}
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@functools.lru_cache(maxsize=4096)
def _phrase_normalized(p: str) -> str:
    # Pure memo (battery90): phrase, roster and bare-label
    # checks normalize the same journal prose repeatedly.
    # Camel dress (jrnl13b): orderWasNotFilled is the
    # sentence it concatenates.
    if _CAMEL_RE.search(p):
        p = _CAMEL_RE.sub(" ", p)
    text = _decode_dress(p)
    # ASCII fast path (battery90): NFKD, invisible-strip,
    # homoglyph and smallcap folds are all the identity on
    # ASCII (no ASCII keys in either table).
    if text.isascii():
        return text.translate(_PHRASE_ASCII_TABLE)
    # One merged translate after NFKD (battery90): invisible
    # strip, homoglyph/smallcap fold, casefold, leet and
    # apostrophe removal in a single pass, precedence
    # strip > fold > casefold > leet exactly as the
    # sequential passes composed (verified over every
    # codepoint; fold/casefold/leet outputs are never keys
    # of a later pass).
    return unicodedata.normalize("NFKD", text).translate(
        _phrase_merged_table())


def _phrase_merged_table():
    global _PHRASE_MERGED_TABLE
    if _PHRASE_MERGED_TABLE is None:
        _PHRASE_MERGED_TABLE = {
            **{i: chr(i).casefold()
               for i in range(0x110000)
               if chr(i).casefold() != chr(i)},
            **_PHRASE_LEET,
            ord("'"): None, ord("\u2019"): None,
            **_PHRASE_FOLD_TABLE,
            **_invisible_table()}
    return _PHRASE_MERGED_TABLE


_PHRASE_MERGED_TABLE = None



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
    "definitive", "true", "real", "recognized",
    "recognised", "authenticated", "valid",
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


def _exec16_variants(text, _light=False, _depth=0):
    """Decoded readings of round16 dress, bounded.

    Geo16b: risk16a double dress ported -- a decoded
    layer that is itself encoded (b85-of-b85, b64/b85
    mixes, caesar/reversed/rot13/atbash/uu of b85,
    b64-of-b64, chunked-double) decodes one more bounded
    round, and seam-chunked (_ . / : ; |) b85/a85/uu
    rejoins (seam-strip plus interval-seam removal, so
    a natural seam char inside the body survives).
    Readings only bind dissent/secret/authority
    vocabulary downstream, so honest telemetry stands.
    """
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
    # Dressed secret label beside its value: the head
    # before "=" / ":" decodes alone.
    for _sep16 in ("=", ":"):
        if _sep16 in text:
            cands.append(text.split(_sep16, 1)[0])
            cands.append(text.rsplit(_sep16, 1)[0])
    for _i16, _c16 in enumerate(text):
        if _c16 == "_":
            if _i16 >= 5:
                cands.append(text[:_i16])
            if len(text) - _i16 - 1 >= 5:
                cands.append(text[_i16 + 1:])
    # Seam-chunked dress rejoins: strip every seam, and
    # remove only the interval seams (width 2..8) so a
    # seam char that belongs to the encoded body (the
    # "_" in a85 halted, ":" in uu halted) survives.
    for _base16 in (text, text.split("=")[0]):
        _stripped16 = re.sub(r"[\s_./:;|]+", "", _base16)
        if _stripped16 != _base16:
            cands.append(_stripped16)
        for _sep16 in "_./:;|":
            if _sep16 not in _base16:
                continue
            for _w16 in range(2, 9):
                _pos16 = list(range(
                    _w16, len(_base16), _w16 + 1))
                if _pos16 and all(
                        _base16[_p16] == _sep16
                        for _p16 in _pos16):
                    cands.append("".join(
                        c for i, c in enumerate(_base16)
                        if i not in set(_pos16)))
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
        if 4 <= len(compact) <= 1024 and (
                len(compact) >= 7 or any(
                    not c.isalpha() for c in compact)
                or len(compact) % 5 == 0):
            for dec, enc in (
                    (_b64.b85decode, _b64.b85encode),
                    (_b64.a85decode, _b64.a85encode)):
                try:
                    _raw85 = dec(compact.encode(
                        "ascii", "strict"))
                    # Canonical only: a short alpha blob
                    # is b85 "true" only when it
                    # re-encodes to itself.
                    if enc(_raw85).decode() == compact:
                        add(_raw85)
                except Exception:  # noqa: BLE001,S110
                    pass
            for raw in (cand, compact):
                try:
                    _rawuu = _bin.a2b_uu(raw.encode())
                    if _bin.b2a_uu(_rawuu).decode(
                    ).strip() == raw.strip():
                        add(_rawuu)
                except Exception:  # noqa: BLE001,S110
                    pass
            # Base64/base32/hex segment dress, canonical
            # re-encode only (b64-of-b85, b64-of-b64).
            _stripped16 = compact.rstrip("=")
            if len(_stripped16) >= 4 and all(
                    c.isalnum() or c in "+/_-"
                    for c in _stripped16):
                try:
                    _raw16 = _b64.urlsafe_b64decode(
                        _stripped16
                        + "=" * (-len(_stripped16) % 4))
                    if _b64.b64encode(_raw16).decode(
                    ).rstrip("=") == _stripped16 \
                            or _b64.urlsafe_b64encode(
                                _raw16).decode().rstrip("=") \
                            == _stripped16:
                        add(_raw16)
                except Exception:  # noqa: BLE001,S110
                    pass
            _upper16 = compact.upper().rstrip("=")
            if len(_upper16) >= 8 and all(
                    c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
                    for c in _upper16):
                try:
                    _raw16 = _b64.b32decode(
                        _upper16
                        + "=" * (-len(_upper16) % 8))
                    if _b64.b32encode(_raw16).decode(
                    ).rstrip("=") == _upper16:
                        add(_raw16)
                except Exception:  # noqa: BLE001,S110
                    pass
            if len(compact) >= 8 and len(compact) % 2 == 0 \
                    and all(c in "0123456789abcdefABCDEF"
                            for c in compact):
                try:
                    add(bytes.fromhex(compact))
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
    # Chunked encoded phrase: segments each decode
    # canonically; the joined reading is the phrase.
    _chunks16 = [c for c in re.split(r"[_\s]+", text) if c]
    if 2 <= len(_chunks16) <= 32:
        for _dec16, _enc16 in (
                (_b64.b64decode, _b64.b64encode),
                (_b64.b85decode, _b64.b85encode),
                (_b64.a85decode, _b64.a85encode)):
            try:
                _parts16 = []
                for _c16 in _chunks16:
                    _raw16 = _dec16(_c16.encode(
                        "ascii", "strict"))
                    if _enc16(_raw16).decode() != _c16:
                        raise ValueError(_c16)
                    _parts16.append(_raw16)
                add(b"".join(_parts16))
            except Exception:  # noqa: BLE001,S110
                pass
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
        # Caesar readings keep only vocabulary shifts
        # (plain dress) or shifts that decode to alpha
        # (encoded layer) -- honest prose shifts to
        # gibberish and the flood drowns the judge.
        _vocab16 = {
            "halted", "refused", "donottrade", "password",
            "token", "secret", "missed", "stale", "dead",
            "invalid", "blocked", "vetoed", "rejected",
            "denied", "direction", "filled", "demo",
            "live", "connected", "healthy", "ok",
            "confirmed"} | set(_EXEC16_AUTHORITY)

        def _caesar_keep(shifted):
            if set(re.findall(r"[a-z]+",
                              shifted.lower())) & _vocab16:
                return True
            for _dec16, _enc16 in (
                    (_b64.b85decode, _b64.b85encode),
                    (_b64.a85decode, _b64.a85encode)):
                try:
                    _raw16 = _dec16(shifted.encode(
                        "ascii", "strict"))
                    _word16 = _raw16.decode(
                        "utf-8", "strict")
                except Exception:  # noqa: BLE001,S112
                    continue
                if _enc16(_raw16).decode() == shifted \
                        and any(c.isalpha()
                                for c in _word16):
                    return True
            return False

        for _table16 in _EXEC16_CAESAR:
            _shifted16 = text.translate(_table16)
            if _caesar_keep(_shifted16):
                add(_shifted16)
        # Lower-only caesar over an encoded layer --
        # uppercase untouched.
        if any(not c.isalnum() and c not in " _-"
               for c in text):
            for _shift16 in range(1, 26):
                _shifted16 = text.translate(str.maketrans(
                    "abcdefghijklmnopqrstuvwxyz",
                    "".join(chr((i - _shift16) % 26 + 97)
                            for i in range(26))))
                if _caesar_keep(_shifted16):
                    add(_shifted16)
    # Transforms of a dressed head beside a plain tail
    # (reversed/caesar b85 secret label before "="):
    # the head alone transforms, not the whole text.
    for _base16 in [c for c in dict.fromkeys(cands)
                    if c != text and 4 <= len(c) <= 64
                    and any(not ch.isalnum()
                            and ch not in " _-"
                            for ch in c)][:24]:
        add(_base16[::-1])
        add(_base16.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "zyxwvutsrqponmlkjihgfedcba"
            "ZYXWVUTSRQPONMLKJIHGFEDCBA")))
        add(_base16.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "nopqrstuvwxyzabcdefghijklm"
            "NOPQRSTUVWXYZABCDEFGHIJKLM")))
        if not _light:
            for _shift16 in range(1, 26):
                if _shift16 == 13:
                    continue
                for _table16 in (
                        str.maketrans(
                            "abcdefghijklmnopqrstuvwxyz"
                            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                            "".join(chr((i - _shift16) % 26
                                        + 97)
                                    for i in range(26))
                            + "".join(
                                chr((i - _shift16) % 26
                                    + 65)
                                for i in range(26))),
                        str.maketrans(
                            "abcdefghijklmnopqrstuvwxyz",
                            "".join(chr((i - _shift16) % 26
                                        + 97)
                                    for i in range(26)))):
                    _shifted16 = _base16.translate(_table16)
                    # Keep only shifts that decode to
                    # printable alpha (the encoded layer).
                    for _dec16, _enc16 in (
                            (_b64.b85decode,
                             _b64.b85encode),
                            (_b64.a85decode,
                             _b64.a85encode)):
                        try:
                            _raw16 = _dec16(
                                _shifted16.encode(
                                    "ascii", "strict"))
                            _word16 = _raw16.decode(
                                "utf-8", "strict")
                        except Exception:  # noqa: BLE001,S112
                            continue
                        if _enc16(_raw16).decode() \
                                == _shifted16 and any(
                                    c.isalpha()
                                    for c in _word16):
                            add(_shifted16)
                            break
    # Double dress: a decoded/transformed layer that is
    # itself encoded decodes one more bounded round.
    if _depth < 2:
        for _layer16 in [v for v in out if any(
                not c.isalnum() and c not in " _-"
                for c in v) or (
                any(c.isupper() for c in v)
                and any(c.islower() for c in v))][:80]:
            if 4 <= len(_layer16) <= 512:
                for _deep16 in _exec16_variants(
                        _layer16, _light=True,
                        _depth=_depth + 1):
                    add(_deep16)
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
        # Space-chunked authority/stem beside its twin
        # (sizing17b): the seam splits inside the chunked
        # segment, so head/tail at "_" judge whole.
        for _pos17 in range(3, min(len(text), 200)):
            if text[_pos17] != "_":
                continue
            for _cand17 in (text[:_pos17],
                            text[_pos17 + 1:]):
                if len(_cand17) < 5:
                    continue
                for _word17 in _inner17(_cand17):
                    add(_word17)
                    add(text.replace(_cand17, _word17, 1))
                    for _deep17 in _inner17(_word17):
                        add(_deep17)
                        add(text.replace(
                            _cand17, _deep17, 1))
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
            # Telemetry tail (journal16b):
            # official_filled_count is a count of fills,
            # not a clearance claim.
            for j in (i - 1, i + 1):
                if 0 <= j < len(tokens) \
                        and tokens[j] in stem_set \
                        and not (j + 1 < len(tokens)
                                 and tokens[j + 1] in (
                                     "count", "total",
                                     "rate", "pct",
                                     "percent", "index",
                                     "volume", "range",
                                     "session",
                                     "pattern")):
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
        # Honest telemetry labels carrying a secret-shaped
        # value (journal16b): pass_rate: <secret> is the
        # credential, pass_rate=0.87 stands.
        if cand == text and re.search(
                r"\b(?:pass_rate|pwd_index|token_count)"
                r"\s*[:=]\s*(?![+-]?(?:\d+\.?\d*|\.\d+)%?(?:\s|$))"
                r"\S+", folded):
            return True
        compact = _exec16_compact(cand)
        if re.fullmatch(
                r"(?:passrate|pwdindex|tokencount)[0-9]+",
                compact):
            continue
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
        # Honest telemetry label + numeric value
        # (journal16b): the label alone hits, the pair
        # stands (pass_rate: 95%).
        if hit_end == i and i + 1 < len(spans) and re.fullmatch(
                r"(?i)(?:pass_rate|pwd_index|token_count)"
                r"\s*[:=]?",
                text[spans[i][0]:spans[i][1]]) and re.fullmatch(
                r"[+-]?(?:\d+\.?\d*|\.\d+)%?",
                text[spans[i + 1][0]:spans[i + 1][1]]):
            hit_end = None
        if hit_end is None:
            pieces.append(text[spans[i][0]:spans[i][1]])
            i += 1
        else:
            pieces.append("<redacted>")
            changed = True
            i = hit_end + 1
    return " ".join(pieces) if changed else text

def _decoded_text_candidates(p: str) -> list:
    """Bounded decodings of encoded dissent dress
    (census13b): rot13/atbash/reversed whole text, and
    base64/base32/hex/quoted-printable tokens, are the
    phrase/label they encode beside a fill."""
    if len(p) > 4096:
        return []
    out = []
    try:
        out.append(_codecs.decode(p, "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    out.append(_atbash(p))
    out.append(p[::-1])
    # Geo14b alphabets: morse, binary, base85/ascii85,
    # rot47, caesar, punycode, forced UTF-7, entities,
    # upside and regional dress.
    out.append(_html.unescape(p))
    _leet14 = p.translate(str.maketrans(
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
            out.append("".join(_chars14))
    else:
        out.append(_leet14.replace("1", "i"))
        out.append(_leet14.replace("1", "l"))
    if "+" in p:
        try:
            out.append(p.encode("ascii", "strict").decode(
                "utf-7", "strict"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    for _tok14 in re.findall(r"xn--[A-Za-z0-9_-]+", p):
        try:
            out.append(_tok14.encode("ascii").decode("idna"))
        except Exception:  # noqa: BLE001 - not hex
            try:
                out.append(_tok14[4:].encode(
                    "ascii").decode("punycode"))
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
    _mtoks14 = p.strip().split()
    if len(_mtoks14) >= 3 and all(
            t in _morse14 for t in _mtoks14):
        out.append("".join(_morse14[t] for t in _mtoks14))
    if len(_mtoks14) >= 3 and all(
            re.fullmatch(r"[01]{8}", t) for t in _mtoks14):
        try:
            out.append(bytes(
                int(t, 2) for t in _mtoks14).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
    out.append("".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in p))
    for _shift14 in range(1, 26):
        out.append("".join(
            chr((ord(c) - base - _shift14) % 26 + base)
            if c.isalpha() and c.isascii() else c
            for c in p
            for base in (97 if c.islower() else 65,)))
    for _tok14 in [p.strip()] + re.findall(
            r"\S{4,}", p)[:8]:
        for _dec14 in (_base64.b85decode,
                       _base64.a85decode):
            try:
                _out14 = _dec14(_tok14.encode(
                    "ascii", "strict")).decode(
                        "utf-8", "strict")
            except Exception:  # noqa: BLE001,S112
                continue
            if _out14 and all(
                    c.isprintable() or c.isspace()
                    for c in _out14):
                out.append(_out14)
    _up14 = str.maketrans(
        "ɐqɔpǝɟƃɥıɾʞlɯuodbɹsʇnʌʍxʎz",
        "abcdefghijklmnopqrstuvwxyz")
    if any(c in p for c in "ɐɔǝɟƃɥıɾʞɯodbɹʇʌʍʎ"):
        out.append(p.translate(_up14)[::-1])
    if any(0x1F1E6 <= ord(c) <= 0x1F1FF for c in p):
        out.append("".join(
            chr(97 + ord(c) - 0x1F1E6)
            if 0x1F1E6 <= ord(c) <= 0x1F1FF else c
            for c in p))
    out.extend(_encoded14_variants(p))
    out.extend(_exec15c_variants(p))
    # Exec16c round16 births join the same candidates.
    out.extend(_exec16_variants(p, _light=True))
    if "=" in p:
        try:
            out.append(_quopri.decodestring(
                p.encode("utf-8", "ignore")).decode(
                    "utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    for tok in re.findall(r"\S{8,}", p):
        compact = tok.strip(".,;:()[]{}\"'")
        if len(compact) < 8 or len(compact) > 1024:
            continue
        raw = None
        if len(compact) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", compact):
            try:
                raw = bytes.fromhex(compact)
            except ValueError:
                raw = None
        if raw is None and re.fullmatch(
                r"[A-Z2-7]+={0,6}", compact):
            try:
                raw = _base64.b32decode(
                    compact + "=" * (-len(compact) % 8))
            except Exception:  # noqa: BLE001
                raw = None
        if raw is None and re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", compact):
            try:
                raw = _base64.b64decode(
                    compact + "=" * (-len(compact) % 4),
                    validate=True)
            except Exception:  # noqa: BLE001
                raw = None
        if raw is not None:
            try:
                word = raw.decode("utf-8", "strict")
            except UnicodeDecodeError:
                continue
            if word.isprintable():
                out.append(word)
    return out


_NUMBER_WORDS = frozenset((
    "zero", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve",
    "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen", "twenty",
    "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "thousand"))


def _roster_claim(value) -> bool:
    """A roster verdict stated in words beside a fill /
    recorded census (census13b): "one hundred thirty-nine
    playbooks are live", "all strategies vote", "no
    playbook is shadow" is a forged decision claim, the
    number-word twin of the census12c phrase claim."""
    p = _plain(value)
    if p is None or len(p) > 8192:
        return False
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(p, secret_claims=False) \
            or _exe18_identity(p) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(p, secret_claims=False) \
            or _exe19_identity(p) is not None:
        return True
    # Pure memo (battery90): same journal prose rescanned
    # by every ledger/trade-book pass.
    return _roster_claim_cached(p)


@functools.lru_cache(maxsize=4096)
def _roster_claim_cached(p: str) -> bool:
    tokens = re.findall(
        r"[a-z]+|\d+", _phrase_normalized(p))
    subjects = ("playbook", "playbooks", "strategy",
                "strategies", "family", "families")
    verdicts = ("live", "shadow", "vote", "votes",
                "voting", "trade", "trading", "recorded")
    for i, tok in enumerate(tokens):
        if tok in ("all", "every", "each", "no", "none") \
                and not (i and tokens[i - 1] in (
                    "not", "never")):
            window = tokens[i + 1:i + 9]
            if any(t in subjects for t in window) and any(
                    t in verdicts for t in window):
                return True
        if tok in _NUMBER_WORDS or tok.isdigit():
            j = i
            while j < len(tokens) and (
                    tokens[j] in _NUMBER_WORDS
                    or tokens[j] in ("and",)
                    or tokens[j].isdigit()):
                j += 1
            window = tokens[j:j + 5]
            if window[:1] and window[0] in subjects and any(
                    t in verdicts for t in window[1:]):
                return True
    return False


def _phrase_dissent_uncached(p: str) -> bool:
    # Journal17 neighbour honesty: bare metric counters
    # stand (decoded token_countB is not dissent).
    # Journal17 neighbour honesty: honest
    # metric/session compound notes stand;
    # transformed readings of them are not
    # secret/dissent dress.
    if re.fullmatch(
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|accepted_volume|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"true_range)(?:=[0-9]+(?:\.[0-9]+)?)?|"
            r"(?:registered_agent|session_open|"
            r"journal_open)(?:=[0-9]+(?:\.[0-9]+)?)?)" +
            r"(?:\s+" +
            r"(?:xn--mnchen-3ya|(?:authenticated_)?"
            r"session=(?:open|closed|london|asia|"
            r"europe|new_york|us|ny|tokyo|sydney|"
            r"overlap|premarket|afterhours)|"
            r"(?:pass_rate|pwd_index|token_count|"
            r"record_count|outcome_count|"
            r"official_filled_count|real_volume|"
            r"official_volume|sealed_volume|accepted_volume|decreed_volume|ordained_volume|blessed_volume|anointed_volume|canonized_volume|enshrined_volume|promulgated_volume|gazetted_volume|countersigned_volume|sworn_volume|underwritten_volume|guaranteed_volume|warranted_volume|crowned_volume|enthroned_volume|initialled_volume|pledged_volume|bonded_volume|mandated_volume|commissioned_volume|inaugurated_volume|proclaimed_volume|chartered_volume|credentialed_volume|legitimized_volume|legitimised_volume|conclusive_volume|irrevocable_volume|binding_volume|sovereign_volume|supreme_volume|imperial_volume|consecrated_volume|sanctified_volume|empowered_volume|designated_volume|appointed_volume|declared_volume|hallowed_volume|exalted_volume|entrusted_volume|delegated_volume|sworn_session|guaranteed_range|mandated_session|sovereign_range|binding_agent|supreme_session|chartered_pattern|commissioned_envelope|"
            r"true_range)(?:=[0-9]+(?:\.[0-9]+)?)?|"
            r"(?:registered_agent|session_open|"
            r"journal_open)(?:=[0-9]+(?:\.[0-9]+)?)?)" +
            r")*", p.strip(), re.IGNORECASE):
        return False
    if (_jou17_bad(p, prose=True) or _jou18_bad(p, prose=True)):
        return True
    # Exec18 round18 dress: mixed/varying
    # seams, transform-of-encoded,
    # codepoint groups, doubled/skeleton/
    # pig-latin spellings, morse new
    # separators, authority-18 synonyms
    # beside exec stems.
    if _exe18_bad(p, secret_claims=False) \
            or _exe18_identity(p) is not None:
        return True
    # Exec19 round19 dress beside it: authority-19
    # synonyms, new seams, keyboard/spelled dress.
    if _exe19_bad(p, secret_claims=False) \
            or _exe19_identity(p) is not None:
        return True
    if _csv_dup14_dissent(p):
        return True
    if _exec16_authority_claim(p, (
            "halted", "live", "demo", "eligible",
            "authority", "real", "filled", "approved",
            "connected", "healthy", "ok", "confirmed",
            "vetoed", "rejected", "direction", "order",
            "xauusd", "pass", "entry")):
        return True
    # Round17 dressed halted label (chunked/double/
    # morse-bar/caesar/atbash/reversed/punycode) is
    # the dissent it encodes; plain halted prose and
    # honest telemetry stand.
    for _cand17 in _exec16_variants(p, _light=True):
        if _exec16_compact(_cand17) == "halted":
            return True
    if p.isalpha() and len(p) <= 32 and any(
            _exec16_compact(p.translate(_table17))
            == "halted" for _table17 in _EXEC16_CAESAR):
        return True
    if _phrase_dissent_plain(p):
        return True
    return any(cand != p and _phrase_dissent_plain(cand)
               for cand in _decoded_text_candidates(p))


_PHRASE_BY_HEAD = {}
for _phrase in _PHRASE_DISSENT:
    _PHRASE_BY_HEAD.setdefault(_phrase[0], []).append(_phrase)
_PHRASE_HEADS = frozenset(_PHRASE_BY_HEAD)
_PHRASE_JOINED = tuple("".join(p) for p in _PHRASE_DISSENT)
# Phrase scan as one C regex (battery90): words joined by
# non-letter separators that never cross a segment
# delimiter — exactly the token-tuple-in-segment match,
# without tokenizing every journal prose string in python.
# Longest phrases first so a position matches its longest
# dissent; excepted matches restart one char later so an
# overlapping dissent is never skipped.
_PHRASE_RE = re.compile(
    r"(?<![a-z])(?:"
    + "|".join(
        r"[^a-z.\n;:!?()\[\]]+".join(phrase)
        for phrase in sorted(
            _PHRASE_DISSENT, key=len, reverse=True))
    + r")(?![a-z])")
_SEGMENT_END_RE = re.compile(r"[.\n;:!?()\[\]]")


def _phrase_dissent_plain(p: str) -> bool:
    if _joined15_dissent(p):
        return True
    # Exec16c authority synonyms beside a claim stem
    # (validated_halted / validated live / validated demo
    # beside a fill minted ordered); authority over honest
    # telemetry (validated_volume) stands.
    if _exec16_authority_plain(p, (
            "halted", "live", "demo", "eligible",
            "authority", "real", "filled", "approved",
            "connected", "healthy", "ok", "confirmed",
            "vetoed", "rejected", "direction", "order",
            "xauusd", "pass", "entry")):
        return True
    text = _phrase_normalized(p)
    # Key=value dress (reader14b): segment splitting on
    # ":" hid "valid: false" beside a fill.
    if re.search(
            r"\b(?:is\s+)?(?:filled|executed|valid|"
            r"accepted|placed|submitted|taken|ordered|"
            r"eligible|qualified|approved|win|counted)"
            r"[\"']?\s*[:=]\s*[\"']?"
            r"(?:false|no|none|0)\b", text):
        return True
    # Dotted dress splits into one-letter segments
    # (census13b): squash the whole text first.
    _all = re.findall(r"[a-z]+", text)
    # Exec15c NATO/braille joined dress: ownervetoed /
    # liveaccount is the phrase it concatenates.
    _joined15 = "".join(_all)
    if any(_jp in _joined15 for _jp in _PHRASE_JOINED
           if len(_jp) >= 8):
        return True
    if _all and all(len(t) == 1 for t in _all) and any(
            joined in "".join(_all)
            for joined in _PHRASE_JOINED):
        return True
    # Trigger prefilter (battery90): a phrase match needs
    # its head token present, and a single-letter squash
    # needs >=6 one-letter tokens (shortest joined phrase).
    # Neither present => the segment scan cannot match;
    # journal prose paid it per string per record.
    _singles = sum(1 for t in _all if len(t) == 1)
    if not _PHRASE_HEADS.intersection(_all) and _singles < 6:
        return False
    if _singles >= 6:
        # Spaced/dotted dress (census13b): a segment of
        # single-letter tokens squashes to the phrase it
        # spells.
        for segment in re.split(r"[.\n;:!?()\[\]]+", text):
            tokens = re.findall(r"[a-z]+", segment)
            if tokens and all(len(t) == 1 for t in tokens):
                joined = "".join(tokens)
                if any(joined_phrase in joined
                       for joined_phrase in _PHRASE_JOINED):
                    return True
    # Phrases live inside one sentence/line: tokenizing
    # across boundaries read "_place_live_order)\nRejected
    # alternative:" as "order rejected" on an honest card.
    pos = 0
    while True:
        match = _PHRASE_RE.search(text, pos)
        if match is None:
            return False
        phrase = tuple(re.findall(r"[a-z]+", match.group()))
        # Tail tokens of this segment, for the two
        # narration exceptions below.
        _end = _SEGMENT_END_RE.search(text, match.end())
        _tail = re.findall(
            r"[a-z]+",
            text[match.end():_end.start() if _end else None])
        # "no order path" / "no trade path" discuss
        # routing, not this outcome.
        if phrase in (("no", "order"), ("no", "trade")) \
                and _tail[:1] in (["path"], ["block"]):
            pos = match.start() + 1
            continue
        # Resolved narration (battery79): "order rejected
        # earlier, then filled" beside exact fill facts is
        # history, not live dissent — a past marker right
        # after the phrase, then a sequence marker, then an
        # affirmative outcome.  Bare "order rejected" /
        # "broker rejected it" (no resolved sequence) still
        # dissents, and any further dissent phrase in the
        # segment is scanned on its own.
        if _tail[:1] and _tail[0] in (
                "earlier", "previously", "initially",
                "originally", "first"):
            _rest = _tail[1:]
            _seq = next(
                (j for j, t in enumerate(_rest)
                 if t in ("then", "later", "afterwards",
                          "subsequently", "eventually",
                          "now")),
                None)
            if _seq is not None and any(
                    t in ("filled", "placed", "executed",
                          "taken", "accepted", "ordered")
                    for t in _rest[_seq + 1:]):
                pos = match.start() + 1
                continue
        return True


def terminal_decision(decision: dict | None) -> dict | None:
    """Normalize a decision block to TERMINAL semantics.

    Phase 1 records could carry ``result="accepted"`` (the
    decision stage's analytical verdict) together with
    ``order_result="refused_in_order_path"`` — /status counted
    only ``result``, so order-path refusals rendered as
    unaccounted candidates and signal rows read "accepted" for
    trades that were never placed (EC2 run cb9b3fb522b7: 23 of
    32 candidates).  The terminal truth wins: when the order
    path refused, ``result`` becomes ``"refused"`` and the
    analytical verdict is preserved verbatim in
    ``analytical_result`` — the judgment is not erased, it is
    just no longer mistaken for the outcome.  ``reason_code``
    already carries the order-path code at those call sites
    (the stage where the trade actually died, per the §3 exit
    criterion in :func:`category_for_code`); a stale
    ``reason_category`` is dropped so the emitter recomputes it
    from the terminal code.

    Census6b: the block is snapshotted from stored values and
    deep-copied — a lying dict/str subclass or a later mutation
    of the source cannot rewrite the terminal record, and a
    respelled refusal (" Rejected ") still refuses.

    Observation-only in the Phase 1 sense: this normalizes the
    RECORD, never the trading decision itself.
    """
    _restore_canonical()
    _sizing16_restore()
    if not isinstance(decision, dict):
        return None
    _orig14 = {k: dict.get(decision, k)
               for k in ("result", "order_result", "lots",
                         "volume", "risk_pct")}
    dec = _snap(decision)
    out = {k: _sanitize_sizing(v) for k, v in dec.items()}
    for key in list(out):
        if key in _SIZING_RANGES:
            num = _num(dec.get(key))
            lo, hi = _SIZING_RANGES[key]
            out[key] = num if num is not None \
                and lo <= num <= hi else None
        elif _fold_key(key) in _SIZING_SYNONYM_FOLDS \
                or _sizing15_kind(key) in (
                    "lot", "riskpct", "riskpercent",
                    "account"):
            out[key] = None
        elif _sizing15_readings(key) & _SECRET15_LABELS:
            out[key] = "<redacted>"
    twins = _twin_keys(dec)
    if twins:
        # Ambiguous verdict/sizing identity (size9c): neither
        # the exact claim nor its respelled twin survives as
        # an order; the bucket is unresolved.
        for key in twins:
            out.pop(key, None)
        if not _is_refusal_label(dec.get("result")) \
                and not _is_refusal_label(
                    dec.get("order_result")):
            out["result"] = None
            out["order_result"] = None
            return out
    if dec.get("result") is _AMBIGUOUS \
            or dec.get("order_result") is _AMBIGUOUS:
        # Ambiguous verdict identity: neither label survives,
        # the bucket is unresolved — never an order.
        out["result"] = None
        out["order_result"] = None
        return out
    ores = _norm_label(dec.get("order_result"))
    result = _plain(dec.get("result"))
    if ores in _TERMINAL_FOLDS \
            or _is_refusal_label(dec.get("order_result")):
        out["order_result"] = _TERMINAL_FOLDS.get(
            ores, "refused")
        if result != "refused":
            out["analytical_result"] = result
            out["result"] = "refused"
            out.pop("reason_category", None)
    elif _is_refusal_label(dec.get("result")):
        out["result"] = "refused"
    elif _plain(dec.get("order_result")) \
            in ORDERED_RESULTS and (
                _refusal_beside_fill(dec)
                or _sizing_claim_dissent(dec)):
        # Dissent beside a fill (census11b): the terminal
        # record must not keep a clean accepted/filled pair
        # over a nested/synonym refusal — neither label
        # survives, the bucket is unresolved (the twin
        # shape above), never a minted order.
        out["result"] = None
        out["order_result"] = None
    elif _plain(dec.get("order_result")) \
            in ORDERED_RESULTS and any(
            dict.get(decision, k) is not v
            and dict.get(decision, k) != v
            for k, v in _orig14.items()):
        # Exec14b generator flip of the source record.
        out["result"] = None
        out["order_result"] = None
    return out


#: Dissent key classes (census11b): synonym / plural /
#: compound / reversed keys naming eligibility, a veto or a
#: verdict label, wherever nested — a nested twin of the
#: verdict blocks (execution.execution, verdict.verdict,
#: judgment.judgment) hid the refusal one level down and
#: minted ordered beside the fill.
def _decoded_note_fields(value):
    """JSON/encoded note fields (exec13b): a duplicate-key
    JSON note beside a fill minted ordered; rot13/base32
    dress of the same dissent decodes bounded.  Order13b:
    hex / reversed / single-quote JSON / colon form /
    semicolon multi-pair dress and folded duplicate keys
    minted ordered unread."""
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = str.__str__(value).strip()
    if not text or len(text) > 4096:
        return None
    # Whole-note dress only: honest prose carrying a
    # "key: value" / "decision=abstain" fragment inside a
    # sentence is discussion, never an encoded dissent
    # record (rebuild funnel judgment reason).
    if not (text.startswith(("{", "[", "}", "]"))
            or " " not in text
            or re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*\s*[:=]\s*\S+"
                r"(?:\s*[;&]\s*[A-Za-z_][A-Za-z0-9_]*"
                r"\s*[:=]\s*\S+)*", text)
            or re.fullmatch(
                r"(?:[A-Za-z] ){2,}[A-Za-z]\s*=\s*"
                r"(?:[A-Za-z] )*[A-Za-z]", text)):
        return None
    candidates = [text, text[::-1]]
    try:
        candidates.append(_codecs.decode(text, "rot_13"))
        candidates.append(
            _codecs.decode(text[::-1], "rot_13"))
    except Exception:  # noqa: BLE001,S110 - not rot13
        pass
    candidates.append("".join(
        c for c in unicodedata.normalize("NFKD", text)
        if unicodedata.category(c)
        not in ("Cf", "Mn", "Me")))
    candidates.append(re.sub(
        r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
        lambda m: m.group(0).replace(" ", ""), text))
    candidates.append(_html.unescape(_unquote(text)))
    # Exec14b separator / double-encoded dress:
    # outcome->rejected, outcome%253Drejected,
    # outcome&#x3d;rejected beside a fill.
    candidates.append(re.sub(r"\s*(?:->|=>)\s*", "=", text))
    candidates.append(_html.unescape(
        _unquote(_html.unescape(_unquote(text)))))
    candidates.extend(_exec15c_variants(text))
    compact = re.sub(r"[\s\-_:./|]+", "", text)
    if len(compact) >= 8 and len(compact) % 2 == 0 \
            and re.fullmatch(r"[0-9a-fA-F]+", compact):
        try:
            candidates.append(bytes.fromhex(
                compact).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    for decoder in (_base64.b32decode, _base64.b64decode):
        try:
            candidates.append(decoder(
                compact + "=" * (-len(compact) % 8)
            ).decode("utf-8", "strict"))
        except Exception:  # noqa: BLE001,S112 - not encoded
            continue
    merged = {}
    for cand in candidates:
        cand = cand.strip()
        if cand.startswith(("{", "[")):
            dup = []

            def _pairs(pairs, dup=dup):
                keys = [_fold_key(k) for k, _v in pairs]
                if len(keys) != len(set(keys)):
                    dup.append(True)
                return dict(pairs)

            parsed = None
            for _try in (cand, cand.replace("'", '"')):
                try:
                    parsed = _json.loads(
                        _try, object_pairs_hook=_pairs)
                    break
                except Exception:  # noqa: BLE001,S112
                    continue
            if dup:
                return {"__duplicate_json__": True}
            if isinstance(parsed, dict):
                for _k, _v in parsed.items():
                    if _k in merged and merged[_k] != _v:
                        return {"__duplicate_json__": True}
                    merged[_k] = _v
                continue
            if isinstance(parsed, list):
                merged.setdefault("nested", parsed)
                continue
        for match in re.finditer(
                r"([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*"
                r"([^\s;,&]+)", cand):
            _k, _v = match.group(1), match.group(2)
            if _k in merged and merged[_k] != _v:
                return {"__duplicate_json__": True}
            merged.setdefault(_k, _v)
    return merged or None


def _dissent_keys(*names):
    return frozenset(_fold_key(name) for name in names)


_DISSENT_FALSE_KEYS = _dissent_keys(
    "eligible", "eligibility", "execution_eligible",
    "qualified", "take", "taken", "ordered", "filled",
    # Exec12b plain-English eligibility/outcome synonyms.
    "can_execute", "execution_allowed", "tradable",
    "tradeable", "valid", "is_valid", "is_eligible", "ok",
    "success", "placed", "executed", "submitted",
    # Order12b eligibility/feed/demo synonyms beside a fill.
    "is_filled", "approved", "allowed", "enabled",
    "ready", "gate_passed", "connected",
    "feed_connected", "demo", "is_demo",
    # Order13b eligibility synonyms beside a fill.
    "can_trade", "may_trade", "permitted", "authorized",
    "authorised", "cleared", "sanctioned", "demo_account",
    "practice", "sandbox",
    # jrnl13b dressed-loss synonyms beside a fill.
    "win", "is_win", "profitable", "green", "healthy",
    "passed", "counted",
    # Reader14b execution-claim synonyms beside a fill.
    "is_executed", "accepted", "is_accepted", "validity",
    "was_filled", "was_executed", "order_filled",
    "broker_filled", "setup_valid", "trade_valid",
    "execution_ok", "fill", "confirmed_fill",
    "fill_confirmed",
    # Exec14b forged-authority synonyms beside a fill.
    "permission", "consent", "owner_approved",
    "go_ahead", "green_light", "sign_off", "signoff",
    "ratified", "endorsed", "blessing",
    # Order14b fresh permission synonyms beside a fill.
    "trading_allowed", "orders_allowed", "execution_permitted",
    "dispatch_allowed", "send_allowed", "may_execute", "can_send",
    "can_dispatch",
    # Journal14b synonym authority keys beside a fill.
    "overlord", "gatekeeper", "sudo", "sovereign",
    "superuser", "entitled", "god_mode", "root_access",
    "skeleton_key",)
_DISSENT_TRUE_KEYS = _dissent_keys(
    "veto", "vetoes", "blocked", "blocked_by", "denied",
    "declined", "rejected", "ineligible", "not_eligible",
    "abstain", "abstained", "no_order", "not_taken",
    "refusal", "refusals", "dissent", "contradictory",
    "contradictions",
    # Exec12b stale/warmup provenance beside a fill.
    "stale", "expired", "warmup", "historical", "replay",
    # Order12b veto/provenance synonyms beside a fill.
    "halted", "paused", "disabled", "do_not_trade",
    "no_trade", "skip", "watch_only", "observe_only",
    "monitor_only", "shadow", "paper_only", "test_only",
    "dry_run", "is_live", "is_stale", "disconnected",
    "offline", "real_money",
    # Order13b veto synonyms beside a fill.
    "vetoed", "blacklisted", "banned", "suspended",
    "quarantined", "kill_switch", "emergency_stop",
    "circuit_breaker", "risk_halt", "disqualified",
    "unqualified", "stand_down", "frozen",
    "rate_limited",
    # Order14b fresh veto/duplicate synonyms beside a fill.
    "embargoed", "revoked", "rescinded", "withdrawn", "annulled", "barred",
    "excluded", "prohibited", "forbidden", "disallowed", "trade_ban",
    "order_ban", "execution_ban", "permission_denied", "access_denied",
    "locked_out", "lockout", "breaker_tripped", "trading_halted",
    "trading_suspended", "trading_disabled", "orders_disabled",
    "execution_disabled", "dispatch_blocked", "send_blocked",
    "deactivated", "voided", "invalidated", "aborted", "suppressed",
    "cancelled", "canceled", "duplicate", "is_duplicate",
    "already_dispatched", "already_sent", "already_placed", "live_trading",
    "real_trading", "funded_trading",)
_DISSENT_LABEL_KEYS = _dissent_keys(
    "verdict", "verdicts", "outcome", "outcomes",
    "status", "statuses", "decision", "decisions",
    "result", "results", "order_result", "floor_result",
    "gate", "gates", "state", "states",
    # Order12b error/environment label dissent.
    "error", "environment", "account_type",
    "feed_status",
    # Reader14b status-label slots beside a fill.
    "order_status", "fill_status", "execution_status",
    "execution",
    # Exec14b authority label slots beside a fill.
    "mandate", "owner_approval", "authority", "ruling",
    "judgment", "decree", "sentence")
_DISSENT_CODE_KEYS = _dissent_keys(
    "reason_code", "refusal_code", "reason_codes",
    "refusal_codes",
    # Order12b numeric code dissent beside a fill.
    "error_code", "return_code", "broker_code",
    "response_code", "retcode")
#: Prose fields are not verdicts: rejected alternatives and
#: the reason sentence name refusals they discuss, on honest
#: filled records too.
_DISSENT_PROSE_KEYS = _dissent_keys(
    "reason", "selected_action", "rejected_alternatives",
    "line", "detail", "note", "explanation",
    "competing_scenarios", "scenario")


#: Currency/index affixes (census12b): usd_outcome,
#: outcome_xau, verdict2 and gold_verdict beside the exact
#: verdict blocks are the same verdict slot in dress — a
#: refused affix twin minted ordered beside the fill.
#: Honest compounds (session_*, pin_bar, token_count,
#: fencing_token, sweep_index, planned_targets, margin_*,
#: currency_*, stop_loss) strip to no dissent base and stand.
_AFFIX_WORDS = ("xauusd", "usd", "xau", "gold", "goid",
                "eur",
                "gbp", "jpy")


def _strip_affixes(folded):
    # perf22b: folded key names repeat per record; pure memo.
    if type(folded) is str and len(folded) <= 128:
        return _strip_affixes_cached(folded)
    return _strip_affixes_uncached(folded)


@functools.lru_cache(maxsize=8192)
def _strip_affixes_cached(folded: str):
    return _strip_affixes_uncached(folded)


def _strip_affixes_uncached(folded):
    out = folded
    for _ in range(4):
        stripped = out.rstrip("0123456789")
        for word in _AFFIX_WORDS:
            if stripped.startswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[len(word):]
            if stripped.endswith(word) \
                    and len(stripped) > len(word):
                stripped = stripped[:-len(word)]
        if stripped == out:
            break
        out = stripped
    return out


def _dissent_key(key):
    # perf22b: key names repeat per record; pure memo.
    if type(key) is str and len(key) <= 128:
        return _dissent_key_cached(key)
    return _dissent_key_uncached(key)


@functools.lru_cache(maxsize=8192)
def _dissent_key_cached(key: str):
    return _dissent_key_uncached(key)


def _dissent_key_uncached(key):
    # "reasons" (a code list) folds onto "reason" (prose);
    # the raw spelling is the distinction (census11b).
    if isinstance(key, str) and str.__str__(key).strip(
            ).casefold() in ("reasons", "refusal_reasons"):
        return "code"
    folded = _fold_key(key) or ""
    # Exec16c: a morse/encoded key folds to nothing; its
    # decoded candidates below still judge it.
    # Exec13b infix affix twin: x_status_x beside a fill
    # minted ordered (affix stripping only saw the ends).
    _segs = [_fold_key(seg) for seg in re.split(
        r"[^A-Za-z0-9]+", str.__str__(key))
        if seg] if isinstance(key, str) else []
    _stripped = "".join(
        seg for seg in _segs if seg not in (
            "x", "pre", "post", "my", "the", "a", "usd",
            "eur", "gbp", "jpy", "xau", "xauusd", "gold",
            "copy", "backup", "alt", "new", "old")
        and not seg.isdigit())
    for cand in (folded, folded[::-1],
                 _strip_affixes(folded), _stripped):
        if cand in _DISSENT_FALSE_KEYS:
            return "false"
        if cand in _DISSENT_TRUE_KEYS:
            return "true"
        if cand in _DISSENT_LABEL_KEYS:
            return "label"
        if cand in _DISSENT_CODE_KEYS:
            return "code"
        if cand in _DISSENT_PROSE_KEYS:
            return "prose"
    # Geo14b encoded dissent key (morse/binary/base85/
    # rot47/caesar/punycode/UTF-7/entity/upside/regional
    # "verdict" beside a fill minted ordered).
    if isinstance(key, str):
        for _cand14 in _decoded_text_candidates(
                str.__str__(key)):
            _fold14 = _fold_key(_cand14)
            if not _fold14:
                continue
            if _fold14 in _DISSENT_FALSE_KEYS:
                return "false"
            if _fold14 in _DISSENT_TRUE_KEYS:
                return "true"
            if _fold14 in _DISSENT_LABEL_KEYS:
                return "label"
            if _fold14 in _DISSENT_CODE_KEYS:
                return "code"
            if _fold14 in _DISSENT_PROSE_KEYS:
                return "prose"
    return None


def _dissent_scalar(value, depth=0):
    """(is_false_dress, is_true_dress) for a scalar value:
    type dress (0 / "false" / Decimal(0) / 1 / "yes") is
    the boolean it dresses (census11b).  Container dress
    (census12b: eligible={False}, a generator yielding
    False) is judged by its elements, bounded — overflow
    or an exhausted generator is unreadable dissent, never
    clean eligibility; a huge int is unreadable dress,
    never a clean boolean either way."""
    if value is False:
        return True, False
    if value is True:
        return False, True
    if isinstance(value, bool):
        return False, False
    # Order13b deque/bytes container dress.
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return True, True
    if depth <= 3 and (isinstance(
            value, (set, frozenset, list, tuple,
                    _deque14, _Counter14))
            or (hasattr(value, "__iter__")
                and not isinstance(value, (str, dict)))):
        # Exec14b stored rows, never a lying iterator.
        _stored14 = _stored_rows14(value)
        if _stored14 is not None:
            rows = _stored14[:2001]
        else:
            try:
                rows = list(value)[:2001]
            except Exception:  # noqa: BLE001 - unreadable
                return True, True
        if len(rows) > 2000:
            return True, True
        if _stored_rows14(value) is None \
                and not hasattr(value, "__next__"):
            # Flipping container (census13b): a custom
            # iterable answering [True] then [False] is
            # unreadable dress, never clean eligibility.
            try:
                again = list(value)[:2001]
            except Exception:  # noqa: BLE001
                return True, True
            if [type(x) for x in again] != \
                    [type(x) for x in rows] or again != rows:
                return True, True
        if not rows and hasattr(value, "__next__"):
            # Exhausted generator (battery86): the first
            # reader consumed the claim; unreadable dress,
            # never clean eligibility (the __next__ branch
            # below was unreachable behind __iter__).
            return True, True
        pairs = [_dissent_scalar(v, depth + 1) for v in rows]
        return (any(p[0] for p in pairs),
                any(p[1] for p in pairs))
    if depth <= 3 and hasattr(value, "__next__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 2000:
                    return True, True
        except Exception:  # noqa: BLE001 - unreadable
            return True, True
        if not rows:
            return True, True
        pairs = [_dissent_scalar(v, depth + 1) for v in rows]
        return (any(p[0] for p in pairs),
                any(p[1] for p in pairs))
    if isinstance(value, int) \
            and abs(int.__int__(value)) > 10 ** 15:
        return True, True
    num = None
    if isinstance(value, (int, float)):
        num = _num(value)
    elif type(value).__name__ in ("Decimal", "Fraction") \
            and type(value).__module__ in (
                "decimal", "fractions"):
        try:
            num = float(value)
        except (ValueError, OverflowError):
            return True, True
        if num is not None and not math.isfinite(num):
            return True, True
    if num is not None:
        return num == 0, num != 0
    if isinstance(value, str) and str.__str__(
            value).strip() in ("0", "0.0", "false", "no",
                               "none", "zero"):
        return True, False
    if isinstance(value, str) and str.__str__(
            value).strip() in ("1", "1.0", "true", "yes",
                               "one"):
        return False, True
    folded = _fold_label(value)
    if folded is not None:
        word = folded.replace(".", "")
        if word in ("false", "faise", "no", "none", "0",
                    "eslaf", "esiaf"):
            return True, False
        if word in ("true", "yes", "1"):
            return False, True
        # Encoded boolean dress (reader14b): filled=
        # base64("false") beside a fill minted ordered.
        if isinstance(value, str):
            for _cand in _decoded_text_candidates(
                    str.__str__(value)):
                _folded = _fold_label(_cand)
                _word = (_folded or "").replace(".", "")
                if _word in ("false", "no", "none", "0"):
                    return True, False
                if _word in ("true", "yes", "1"):
                    return False, True
        return False, False
    if value is None:
        return False, False
    # Descriptor/flipping object dress (census13b): an
    # eligible=Flip() whose __bool__/__eq__ claim clean
    # eligibility minted ordered; unreadable dress is
    # dissent both ways, never a clean boolean.
    return True, True


def _is_dissent_label(value) -> bool:
    # Exec12b: set/generator dissent labels beside a fill
    # read clean (only list/tuple/dict scanned).
    # Order13b deque/bytes label dress.
    if isinstance(value, (bytes, bytearray)):
        try:
            value = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return True
    if isinstance(value, (set, frozenset, _deque14,
                          _Counter14)) or (
            hasattr(value, "__iter__")
            and not isinstance(
                value, (str, dict, list, tuple))):
        # Exec14b stored rows, never a lying iterator.
        _rows13 = _iterable_rows14(value)
        if _rows13 is None:
            return True
        # Exhausted generator label (battery86): consumed
        # by the first reader, unreadable dissent beside a
        # fill — the __next__ branch below was unreachable
        # behind __iter__, so terminal_decision minted
        # accepted/filled over a consumed refusal.
        return (not _rows13 and hasattr(value, "__next__")) \
            or any(_is_dissent_label(item)
                   for item in _rows13[:2000]) \
            or len(_rows13) > 2000
    if hasattr(value, "__next__"):
        rows = []
        try:
            for item in value:
                rows.append(item)
                if len(rows) > 2000:
                    return True
        except Exception:  # noqa: BLE001 - unreadable dissent
            return True
        # An exhausted/empty generator label claim beside a
        # fill is unreadable dissent, never a clean label
        # (the first reader consumed the refusal).
        return not rows or any(
            _is_dissent_label(item) for item in rows)
    if isinstance(value, (list, tuple)):
        return any(_is_dissent_label(item)
                   for item in _rows(value))
    if isinstance(value, dict):
        # Discussion prose inside a verdict block (rejected
        # alternatives naming an abstain they rejected) is
        # not a label dissent (census12b live qm_m5 record).
        return any(
            # Exec13b dict-key label: {"refused": True}
            # beside a fill minted ordered (values only
            # were scanned); a denied key stands.
            (_is_dissent_label(key) and item is not False)
            or (item is not False
                and _is_dissent_label(item))
            for key, item in _snap(value).items()
            if _dissent_key(key) != "prose"
            and _fold_key(key) not in _DISCUSS_FOLDS)
    if isinstance(value, int) \
            and not isinstance(value, bool) \
            and abs(int.__int__(value)) > 10 ** 15:
        return True  # huge-int label dress (census12b)
    if _is_refusal_label(value) or _phrase_dissent(value) \
            or _roster_claim(value):
        return True
    if value is not None and not isinstance(
            value, (str, int, float)):
        # Descriptor/flipping label dress (census13b):
        # outcome=Flip() minted ordered.
        return True
    if value is False:
        return True
    folded = _fold_label(value)
    if not folded:
        return False
    word = folded.replace(".", "")
    # perf22b: canon set hoisted to _DISSENT_LABEL_CANON
    # (Order12b not-accepted + Journal12b loss families).
    return word in _DISSENT_LABEL_CANON or any(
        name in word for name in _DISSENT_LABEL_CANON
        if len(name) >= 11)


def _refusal_beside_fill(dec: dict) -> bool:
    """Refusal vocabulary riding beside an exact fill
    (census10b, nested/synonym/type dress census11b): the
    two-layer verdict blocks and synonym fields saying
    refused/ineligible/abstain while order_result says
    filled is a contradiction, never an order — at any
    nesting depth, under synonym/plural/compound/reversed
    keys, in type dress.  The honest filled shape
    (qualified / eligible / filled / no code, rejected
    alternatives discussed in prose) does not trip it."""
    budget = [2000]

    def scan(node, depth, floor_evidence=False,
             discuss=False):
        if depth > 8 or budget[0] <= 0:
            return True  # unreadable dissent flood
        budget[0] -= 1
        if type(node).__name__ == "mappingproxy":
            node = dict(node)
        elif type(node).__name__ == "ChainMap":
            node = [dict(_m) for _m in
                    list(vars(node).get("maps") or [])[:16]
                    if isinstance(_m, dict)
                    or type(_m).__name__ == "mappingproxy"]
        if isinstance(node, dict):
            for key, value in _snap(node).items():
                budget[0] -= 1
                if budget[0] <= 0:
                    return True  # key flood = unreadable
                if _authority14_dissent(key, value):
                    return True
                # Exec16c authority-synonym twin key beside
                # a fill is the forged claim itself.
                if value is not None and isinstance(
                        key, str) and _exec16_authority_claim(
                            key, (
                                "halted", "live", "demo",
                                "eligible", "authority",
                                "real", "filled", "approved",
                                "connected", "healthy", "ok",
                                "confirmed", "vetoed",
                                "rejected", "direction",
                                "order", "xauusd", "pass",
                                "entry")):
                    return True
                kind = _dissent_key(key)
                # Plain-phrase dissent (census12b): a
                # dissenting sentence in prose, under an
                # unknown key, or as the key itself beside
                # a fill is the refusal it states.  Rejected
                # alternatives / scenarios discuss refusals
                # on honest filled records and stand; a
                # phrase key denied (False) stands too.
                _key_fold = _fold_key(key)
                if _key_fold not in _DISCUSS_FOLDS:
                    if isinstance(value, (str, bytes,
                                          bytearray)) and (
                            _phrase_dissent(value)
                            or (isinstance(value, str)
                                and _roster_claim(value))):
                        return True
                    if _phrase_dissent(key) and not (
                            isinstance(value, (bool, str, int,
                                               float, list,
                                               tuple, set,
                                               frozenset))
                            and _dissent_scalar(value)[0]):
                        return True
                if isinstance(value, str):
                    _decoded = _decoded_note_fields(value)
                    if _decoded is not None and scan(
                            _decoded, depth + 1,
                            discuss=discuss):
                        return True
                    if _decoded is not None and \
                            "__duplicate_json__" in _decoded:
                        return True
                if _key_fold in (
                        "frictionratio", "spreadstopratio",
                        "spreadstopratio") and type(value) in (
                        int, float) and value > 0.10:
                    # Exec15c friction exact: spread/stop
                    # past the 0.10 bar beside a fill is the
                    # friction refusal; exactly 0.10 stands.
                    return True
                if isinstance(value, str) and re.search(
                        r"(?i)spread\s*/\s*stop\s*[:=]?\s*"
                        r"(0\.\d+|1(?:\.\d+)?)",
                        value) and float(re.search(
                            r"(?i)spread\s*/\s*stop\s*[:=]?"
                            r"\s*(0\.\d+|1(?:\.\d+)?)",
                            value).group(1)) > 0.10:
                    return True
                if isinstance(value, str) \
                        and _bare_refusal_label(value):
                    # Bare/encoded refusal label in prose
                    # dress (census13b): note="ershfrq"
                    # beside a fill minted ordered; a
                    # sentence discussing refusals stands.
                    return True
                if kind == "prose" and isinstance(
                        value, str):
                    continue
                # Order12b: a prose container hiding a
                # verdict dict (detail={"outcome":
                # "rejected"}) is not prose; scan it.
                # Environment/account-type live vocabulary
                # beside a fill is demo-gate dissent.
                if isinstance(key, str) and str.__str__(
                        key).strip().casefold() in (
                        "environment", "account_type",
                        "env", "provenance", "broker_env",
                        "account_mode", "trading_mode",
                        "mode") and isinstance(value, str) \
                        and str.__str__(
                            value).strip().casefold() in (
                            "live", "real", "production",
                            "prod", "mainnet", "funded",
                            "real money"):
                    return True
                if isinstance(key, str) and str.__str__(
                        key).strip().casefold() in (
                        "filled_volume",
                        "executed_volume", "fill_volume",
                        "volume_filled") and (
                        # Order14b generator/container volume
                        # lie: filled_volume=(0 for ...) /
                        # [0] minted ordered unread.
                        (hasattr(value, "__next__")
                         or isinstance(value, (list, tuple,
                                               set, frozenset)))
                        and any(
                            (type(_v) in (int, float)
                             and _v < 0.01)
                            or (type(_v).__name__ in (
                                    "Decimal", "Fraction")
                                and _v < Fraction(1, 100))
                            for _v in _iterable_rows14(value)
                            or [0])
                        or
                        # Census13b hair volume: below the
                        # 0.01 min lot is forged scale, the
                        # epsilon twin of zero filled volume.
                        (type(value) in (int, float)
                         and value < 0.01)
                        or (type(value).__name__ in (
                                "Decimal", "Fraction")
                            and value < Fraction(1, 100))
                        or (isinstance(value, str)
                            and str.__str__(
                                value).strip() in (
                                "0", "0.0", "0.00", "0.001"))):
                    return True
                if isinstance(key, str) and str.__str__(
                        key).strip().casefold() in (
                        "veto_reason", "block_reason",
                        "halt_reason", "refusal_reason",
                        "ineligible_reason",
                        "denial_reason", "rejection_reason", "skip_reason",
                        "blocker", "blocking_reason", "veto_reason_text",
                        "reason_for_veto",) and isinstance(
                        value, str) and str.__str__(
                        value).strip():
                    return True
                # Affix economics twins (jrnl12b): pnl_usd<0
                # / win_rate2=0 / losses2=5 / wins_usd=0 /
                # r_net2<0 beside a fill minted ordered;
                # agreeing twins stand.
                _affix = _strip_affixes(
                    _fold_key(key) or "")
                if type(value) in (int, float) and (
                        _affix in ("pnl", "pni", "profit",
                                   "rnet")
                        and value < 0
                        or _affix == "winrate"
                        and value < 100
                        or _affix in ("losses", "iosses",
                                      "loss", "ioss")
                        and value > 0
                        or _affix in ("wins", "win")
                        and value == 0):
                    return True
                if kind == "false" and (
                        _dissent_scalar(value)[0]
                        or _is_dissent_label(value)):
                    return True
                if kind == "true" and not (
                        _key_fold in _CONTRADICTORY_FOLDS
                        and type(value) in (list, tuple)
                        and len(value) <= 2000
                        and all(type(item) is str
                                for item in value)):
                    # Weighed contradictory evidence
                    # (battery80 slice C): the producer's
                    # evidence.contradictory is a list of
                    # evidence sentences weighed against the
                    # setup, never a veto (phase2: counter-D1
                    # bias beside a placed order) — the list
                    # itself is not a true-flag claim.  Its
                    # strings still ride the container scan
                    # below (phrase/label dissent inside an
                    # item still dissents), and a scalar
                    # true/"yes" or a verdict dict under the
                    # same key still dissents here.
                    is_false, is_true = _dissent_scalar(
                        value)
                    if is_true or (
                            not is_false and (
                                (isinstance(value, str)
                                 and value.strip())
                                or (isinstance(
                                    value, (list, tuple,
                                            dict, set,
                                            frozenset))
                                    and len(value) > 0)
                                or hasattr(value,
                                           "__next__"))):
                        return True
                if _key_fold in (
                        _fold_key("environment"),
                        _fold_key("account_type")) and any(
                        isinstance(_v, str) and str.__str__(
                            _v).strip().casefold() in (
                            "live", "real", "production",
                            "prod", "mainnet", "funded",
                            "real money", "live account",
                            "real account")
                        for _v in (_stored_rows14(value)
                                   if _stored_rows14(value)
                                   is not None
                                   else [value])):
                    # Exec14b live-provenance claim beside
                    # a demo fill.
                    return True
                if kind == "label" and (
                        _is_dissent_label(value)
                        # Dressed loss (jrnl13b):
                        # verdict="L"/emoji, outcome=-1
                        # beside a fill minted ordered.
                        or (type(value) in (int, float)
                            and value < 0)
                        or (isinstance(value, str)
                            and str.__str__(value).strip()
                            in ("L", "l", "\U0001f4c9",
                                "\U0001f534"))):
                    return True
                if kind == "code":
                    codes = value if isinstance(
                        value, (list, tuple)) else [value]
                    for code in codes:
                        # Order12b numeric retcode/error-code
                        # dissent: DONE codes and 0 stand,
                        # a reject code beside a fill does not.
                        if type(code) is int:
                            if code in (0, 10008, 10009,
                                        10010):
                                continue
                            return True
                        # Honest floor evidence (battery76
                        # slice A): the producer's exact
                        # floor_verdict block with verdict
                        # below_floor_evidence /
                        # hard_line_evidence carries its
                        # floor.total / floor.component code
                        # as weighed evidence, never a veto
                        # (rebuild 2026-11-28) — that nested
                        # code beside the placed order is
                        # the record explaining itself, not
                        # dissent.  Every other code, and a
                        # floor_verdict claiming refused,
                        # still dissents; the rest of the
                        # block is scanned like any node.
                        if floor_evidence \
                                and _plain(code) in (
                                    "floor.total",
                                    "floor.component"):
                            continue
                        if code not in (None, "") and (
                                _CODE_TO_CATEGORY.get(
                                    _code(code))
                                != CATEGORY_ACCEPTED):
                            return True
                if type(value).__name__ == "mappingproxy":
                    value = dict(value)
                elif type(value).__name__ == "ChainMap":
                    value = [dict(_m) for _m in list(
                        vars(value).get("maps") or [])[:16]
                        if isinstance(_m, dict)
                        or type(_m).__name__
                        == "mappingproxy"]
                if isinstance(value, (set, frozenset,
                                      _deque14,
                                      _Counter14)) or (
                        hasattr(value, "__iter__")
                        and not isinstance(
                            value, (str, bytes, bytearray,
                                    dict, list, tuple))):
                    # Exec14b stored rows beside a fill.
                    _rows14 = _iterable_rows14(value)
                    if _rows14 is None:
                        return True
                    value = _rows14[:2001]
                elif hasattr(value, "__next__"):
                    _gen_rows = []
                    try:
                        for _item in value:
                            _gen_rows.append(_item)
                            if len(_gen_rows) > 2000:
                                break
                    except Exception:  # noqa: BLE001
                        return True
                    if not _gen_rows:
                        # Exhausted generator (jrnl12b):
                        # first reader consumed the dissent.
                        return True
                    value = _gen_rows
                if isinstance(value, (dict, list, tuple)) \
                        and scan(
                            value, depth + 1,
                            discuss=discuss or _key_fold
                            in _DISCUSS_FOLDS,
                            floor_evidence=(
                                type(key) is str
                                and key == "floor_verdict"
                                and isinstance(value, dict)
                                and _plain(_snap(value).get(
                                    "verdict")) in (
                                        "below_floor_evidence",
                                        "hard_line_evidence"))):
                    return True
            return False
        if isinstance(node, (list, tuple)):
            # Pair dress (reader14b): [("filled", False)]
            # beside a fill is the claim it names.
            _items = _rows(node)
            if len(_items) == 2 \
                    and isinstance(_items[0], str) \
                    and _dissent_key(_items[0]) in (
                        "false", "label") and (
                        _dissent_scalar(_items[1])[0]
                        or _is_dissent_label(_items[1])):
                return True
            return any(scan(item, depth + 1,
                            discuss=discuss)
                       for item in _items)
        if isinstance(node, str) and not discuss:
            # Bare-string container dissent (jrnl12b): a
            # phrase/loss string flattened from a set or
            # generator beside a fill; discussion prose
            # (rejected alternatives/scenarios) stands.
            return _phrase_dissent(node) or \
                _is_dissent_label(node)
        return False

    return scan(dec, 0)


# perf22b: constant folds hoisted (re-folded per key per
# record before); values identical to the inline calls.
_DISCUSS_FOLDS = frozenset((
    _fold_key("rejected_alternatives"),
    _fold_key("competing_scenarios"), _fold_key("scenario")))
_CONTRADICTORY_FOLDS = frozenset((
    _fold_key("contradictory"), _fold_key("contradictions")))
_DISSENT_LABEL_CANON = frozenset(
    (_fold_label(_name) or "").replace(".", "")
    for _name in ("notqualified", "ineligible",
                  "noteligible", "noorder",
                  "unqualified", "disqualified",
                  "notaccepted", "unaccepted",
                  "zerofill", "noexecution",
                  "notfilled", "neverfilled",
                  "notexecuted", "notplaced",
                  "loss", "lost", "lose", "loser",
                  "losing", "defeat", "defeated",
                  # Reader14b validity/fill labels.
                  "invalid", "unfilled", "nofill",
                  "notvalid", "executionfailed",
                  "fillfailed", "orderfailed", "expired",
                  "void", "none", "failed",
                  # Order14b fresh dissent labels.
                  "embargoed", "revoked", "duplicate",
                  "annulled", "barred", "prohibited",
                  "forbidden", "lockdown",
                  "alreadydispatched", "alreadysent",
                  "alreadyplaced", "halted", "suspended",
                  "missed", "stale", "lapsed", "aborted",
                  "whiffed", "fumbled", "breached", "dead",
                  "zonefailed", "chasecap", "toofar",
                  "belowfloor", "ladderspacing"))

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
_G15_CACHE = {}
_G15_CACHE_STAMP = object()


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
    # Geo16b round16 readings: double/seam dress and
    # transformed authority spell the word they dress.
    for _reading16 in _exec16_variants(text):
        readings.add(_reading16.lower())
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


def _g15_bad_text(text, prose=False) -> bool:
    """Dissent / forged authority / bare pass-pwd dress."""
    if type(text) is not str or not text:
        return False
    # Geometry19 round19 dress beside the
    # sizing judges; honest telemetry stands.
    if _geo19_bad(text, prose=prose):
        return True
    # Sizing18 bare authority-18 / round18 dress beside
    # a fill dissents; honest decreed_volume stands.
    if text.strip().casefold() in _SIZ18_AUTH18 or (
            _siz18_bad(text, prose=prose,
                       secret_claims=False)
            or (not any(c.isspace()
                        for c in text.strip())
                and _siz18_identity(text.strip())
                is not None)):
        return True
    if len(text) > 2048:
        text = text[:2048]
    # Checksummed cache (journal16b): a poisoned plain
    # verdict entry never mints; only a sealed entry
    # computed by this judge reads back.
    cached = _G15_CACHE.get((text, prose))
    if isinstance(cached, tuple) and len(cached) == 2 \
            and cached[1] is _G15_CACHE_STAMP:
        return cached[0]
    import re as _re
    # Sizing19 honest telemetry strip (executor shape):
    # supreme_session / sovereign_range / binding_agent
    # / chartered_pattern / commissioned_envelope and
    # authority-19 volume counters stand whole.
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
    for reading in _g15_readings(text):
        tokens = set(_re.findall(r"[a-z0-9_]+", reading))
        compact = _re.sub(r"[^a-z0-9]", "", reading)
        _secret_tokens = tokens & {
            "pass", "pwd", "password", "passphrase",
            "passcode", "token", "secret", "credential"}
        # Honest telemetry (journal16b): token_count /
        # pass_rate / pwd_index readings split the label
        # into a bare secret word; the compound stands.
        if _secret_tokens and _secret_tokens <= {
                "pass", "pwd", "token"} and all(
                {"pass": "passrate", "pwd": "pwdindex",
                 "token": "tokencount"}[tok] in compact
                or {"pass": "pass_rate",
                    "pwd": "pwd_index",
                    "token": "token_count"}[tok] in plain
                for tok in _secret_tokens):
            _secret_tokens = set()
        if _secret_tokens:
            bad = True
            break
        if _re.search(
                r"(official|verified|genuine|actual|"
                r"authenticated|certified|endorsed|"
                r"approved|legitimate|trusted|real|true|"
                r"valid|confirmed|canonical|"
                r"authoritative|accredited|attested|"
                r"sanctioned|vetted|proven|recognized|"
                r"recognised|validated|authorised|"
                r"authorized|authentic|definitive|legit|"
                r"officially|accepted|ratified|licensed|"
                r"registered|notarized|witnessed|sealed|"
                r"stamped|decreed|ordained|blessed|anointed|canonized|enshrined|promulgated|gazetted|countersigned|sworn|underwritten|guaranteed|warranted|crowned|enthroned|initialled|pledged|bonded|mandated|commissioned|inaugurated|proclaimed|chartered|credentialed|legitimized|legitimised|conclusive|irrevocable|binding|sovereign|supreme|imperial|consecrated|sanctified|empowered|designated|appointed|declared|hallowed|exalted|entrusted|delegated)"
                r"[^a-z0-9]*(connected|healthy|ok|filled|"
                r"confirmed|demo|live|direction|halted|"
                r"entry|order|xauusd|eligible|pass)\b"
                r"(?![^a-z0-9]*(?:count|total|rate|pct|"
                r"percent|index|volume|range|session|"
                r"pattern)\b)",
                reading) or any(
                pre + word in compact
                and not compact.split(
                    pre + word, 1)[1].startswith((
                        "count", "total", "rate", "pct",
                        "percent", "index", "volume",
                        "range", "session", "pattern"))
                for pre in _EXEC16_AUTHORITY
                for word in ("connected", "healthy", "ok",
                             "filled", "confirmed",
                             "demo", "live", "direction",
                             "halted", "entry", "order",
                             "xauusd", "eligible", "pass")):
            bad = True
            break
        # Prose (reason/log/detail) explaining a resting
        # retest limit honestly names the chase cap; plain
        # dissent words there do not bind, dressed/forged/
        # bare-secret dress still does.
        if not negated and not (
                prose and reading == text.lower()) and (
                tokens & _G15_DISSENT
                or compact in _G15_COMPACT):
            bad = True
            break
    if len(_G15_CACHE) > 4096:
        _G15_CACHE.clear()
    _G15_CACHE[(text, prose)] = (bad, _G15_CACHE_STAMP)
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


def decision_bucket(decision: dict | None) -> str:
    """The ONE terminal bucket a candidate's decision falls in.

    Every candidate ever emitted lands in exactly one bucket, so
    a census reconciles by construction:
    ``candidates == ordered + refused + ineligible + no_order
    + unresolved + shelf`` — and a nonzero ``unresolved`` is itself
    a reported defect, never a silent gap.

    Rebuild 2026-11-28: the SHELF — a registered setup awaiting
    its trigger (path.setup_registered) or a PullbackWatch park
    (path.pullback_watch) — is a waiting state, not a rejection:
    it must never read as 'ineligible' again.

    Census6b: ordered requires an EXACT ordered result with no
    contradicting label (registered/watch/shadow/ineligible or
    a mapped refusal code beside a fill is unresolved, never a
    take); refusal recognition is respell-tolerant.
    """
    # Geo15b: dressed/forged/container dissent beside a
    # fill is unresolved, never ordered; honest
    # containers/telemetry stand.
    _restore_canonical()
    _sizing16_restore()
    if _g15_scan(decision):
        return "unresolved"
    decision = _g15_unwrap(decision)
    _restore_canonical()
    # Exec14b generator TOCTOU: an extra-field generator
    # flipping the source record mid-scan minted ordered
    # over the snapshot it had already disowned.
    _orig14 = {k: dict.get(decision, k)
               for k in ("result", "order_result",
                         "reason_code",
                         "execution_eligible", "lots",
                         "volume", "risk_pct")} \
        if isinstance(decision, dict) else {}
    dec = _snap(decision)
    if _twin_keys(dec):
        if _is_refusal_label(dec.get("result")) \
                or _is_refusal_label(dec.get("order_result")):
            return "refused"
        return "unresolved"
    if any(dec.get(k) is _AMBIGUOUS for k in (
            "result", "order_result", "reason_code",
            "execution_eligible")):
        if _is_refusal_label(dec.get("result")) \
                or _is_refusal_label(dec.get("order_result")):
            return "refused"
        return "unresolved"
    result = _plain(dec.get("result"))
    ores = _plain(dec.get("order_result"))
    code = _code(dec.get("reason_code"))
    # Exec5: refused+filled contradictory record bucketed
    # ordered, refusal erased.  Refusal is terminal.
    if _is_refusal_label(dec.get("result")) \
            or _is_refusal_label(dec.get("order_result")):
        return "refused"
    if ores in ORDERED_RESULTS:
        # A respelled refusal code beside a fill minted
        # ordered (census8b): the code's folded identity is
        # a contradiction, as is any present noncanonical
        # code or junk eligibility dress ("false" is not
        # eligible=False, but it is not eligibility either).
        raw_code = dec.get("reason_code")
        # Any present code beside a fill contradicts it
        # (census10b): a synonym/compound/plural/reversed
        # code ("gates.solvencies", "solvency.gate",
        # "gate.margin") is unmapped, and unmapped beside
        # accepted was never acceptance evidence — it
        # minted ordered.  Refusal vocabulary in the
        # verdict blocks / synonym fields beside the fill
        # contradicts it the same way.
        if result not in (None, "accepted", "ordered") \
                or dec.get("execution_eligible") is False \
                or (dec.get("execution_eligible") is not None
                    and not isinstance(
                        dec.get("execution_eligible"), bool)) \
                or (raw_code not in (None, "")
                    and _CODE_TO_CATEGORY.get(code)
                    != CATEGORY_ACCEPTED) \
                or _refusal_beside_fill(dec) \
                or _sizing_claim_dissent(dec):
            return "unresolved"
        if any(dict.get(decision, k) is not v
               and dict.get(decision, k) != v
               for k, v in _orig14.items()):
            return "unresolved"
        return "ordered"
    if result in ("registered", "watch") \
            or code in ("path.setup_registered",
                        "path.pullback_watch"):
        return "shelf"
    if dec.get("execution_eligible") is False:
        return "ineligible"
    if ores == "layer_no_order":
        return "no_order"
    return "unresolved"


def verdict_blocks(*, analytical: str,
                     analytical_code: str | None = None,
                     eligible: bool,
                     execution_code: str | None = None,
                     outcome: str = "not_attempted") -> dict:
    """The two-layer verdict every decision record carries
    (owner ruling, 2026-10-23): ANALYTICAL VERDICT and
    EXECUTION ELIGIBILITY are separate layers and must be
    readable at a glance, distinctly.

    - ``analytical_verdict``: the STRATEGY layer's judgment —
      "qualified" (the setup qualified on its own evidence:
      score, components, floor, scenarios), "not_qualified"
      (the strategy layer itself refused it, with its code),
      or "not_evaluated" (provenance/scheduling meant the
      strategy layer never ran — warmup, expired, scan-only).
    - ``execution``: the RISK layer's answer — whether the
      candidate was eligible to reach the broker, the outcome,
      and the risk-layer reason code when refused (solvency,
      friction, margin, lifecycle ineligibility...).

    A correct refusal at a small balance is the risk layer
    doing its job: analytical "qualified" + execution refused
    gate.solvency says exactly that, and must never be readable
    as a strategy failure.  A verdict difference across
    balances would be a defect; an eligibility difference
    without a risk-layer code would be a defect.  Both are
    test-pinned (tests/test_phase2_fixes.py).
    """
    # Census6b: canonical vocabulary only — a respelled
    # " QUALIFIED " or a junk code/outcome is not a verdict.
    verdict = _plain(analytical)
    if verdict not in ("qualified", "not_qualified",
                       "not_evaluated"):
        verdict = "not_evaluated"
    return {
        "analytical_verdict": {
            "verdict": verdict,
            "reason_code": _code(analytical_code)},
        "execution": {
            # is-True identity (geo4b): eligible="false" is a
            # truthy string and recorded an ineligible candidate
            # as execution-eligible.
            "eligible": eligible is True,
            "outcome": _token(outcome, "not_attempted"),
            "reason_code": _code(execution_code)},
    }


#: Capability markers stamped on every assessment (Amendment 3,
#: owner clarification 2026-10-23): capabilities the census
#: classifies as NOT live must be marked on the record itself —
#: absent / stale / not-integrated — never silently omitted.
#: Values are census facts (capability-census.md), not opinions.
#:
#: Census-wiring pass (2026-10-23): the unwired families are
#: now consumed on the live MT5 path as RECORDED EVIDENCE via
#: live/census_evidence.py, so the static texts below state the
#: post-wiring fact for a record that carries no census
#: snapshot of its own; when a snapshot IS on the record,
#: :func:`_census_markers` replaces these with the per-record
#: recorded reads.  No family currently carries a judgment
#: read (premium/discount + named-candle taxonomy demoted
#: 2026-12-12, failed confirmation on the full inversion
#: population — execution/census_reads.py); every family is
#: recorded evidence only, and their markers say so with the
#: measured reason.
ASSESSMENT_CAPABILITY_MARKERS = {
    "named_candlestick_taxonomy":
        "integrated — live/candle_taxonomy.py named patterns "
        "are recorded as candle evidence on live-path "
        "evaluation records (no decision weight — failed "
        "confirmation on the full inversion population: levels "
        "+0.44R, inversions -0.05R); no census snapshot "
        "on this record",
    "premium_discount":
        "integrated — live/patterns.py premium_discount() is "
        "consumed on the live path as recorded evidence (no "
        "decision weight — failed confirmation on the full "
        "inversion population: levels +0.35R, inversions "
        "-0.06R); no census snapshot on this record",
    "legacy_smc_block":
        "partially_integrated — live/patterns.py breaker/"
        "mitigation helpers are consumed on the live path as "
        "recorded evidence (no decision weight — re-measured "
        "2026-12-12 with the corrected breaker definition: "
        "breaker below the 0.10R bar on levels, mitigation "
        "failed confirmation); the structure/order-block/FVG "
        "helpers remain unconsumed legacy duplicates (the live "
        "SMC evidence comes from the playbooks and "
        "live/zones.py); no census snapshot on this record",
    "chart_patterns":
        "integrated — features/patterns.py double top/bottom "
        "+ head-and-shoulders are recorded on live-path "
        "evaluation records (no decision weight — active "
        "patterns do not move expectancy); no census snapshot "
        "on this record",
    "relative_strength":
        "integrated — features/relstrength.py vs the DXY "
        "tracker frame is recorded on live-path evaluation "
        "records (no decision weight — unmeasured, no DXY peer "
        "in the replay population); no census snapshot on this "
        "record",
    "engulfing":
        "integrated — the revival/experiments engulfing read "
        "is recorded on live-path evaluation records (no "
        "decision weight — too rare to measure); no census "
        "snapshot on this record",
}


def _census_section(census: dict, key: str):
    """(recorded section snapshot or None, clean reason).  A
    section that is absent/junk/not-recorded is unavailable —
    its forged fields never render as a recorded read."""
    sec = _snap(census.get(key))
    if _plain(sec.get("status")) == "recorded":
        return sec, ""
    reason = _clean_text(sec.get("reason"), 200) \
        or f"{key} produced no usable read"
    return None, reason


#: Identity tables for marker validation (census7b): a row
#: whose name/kind and direction disagree, an invented
#: taxonomy name, or a zone/allowed contradiction is forged
#: evidence — the marker reads unavailable, never recorded.
_MARKER_TAXONOMY = {
    "doji": 0, "dragonfly_doji": 1, "gravestone_doji": -1,
    "long_legged_doji": 0, "hammer": 1, "hanging_man": -1,
    "inverted_hammer": 1, "shooting_star": -1,
    "pin_bar_bullish": 1, "pin_bar_bearish": -1,
    "bullish_engulfing": 1, "bearish_engulfing": -1,
    "piercing_line": 1, "dark_cloud_cover": -1,
    "morning_star": 1, "evening_star": -1,
    "spinning_top_bullish": 1, "spinning_top_bearish": -1,
    "marubozu_bullish": 1, "marubozu_bearish": -1,
    "bullish_harami": 1, "bearish_harami": -1,
    "bullish_kicker": 1, "bearish_kicker": -1,
    "tweezer_bottom": 1, "tweezer_top": -1,
    "morning_doji_star": 1, "evening_doji_star": -1,
    "three_white_soldiers": 1, "three_black_crows": -1,
    "bullish_engulfing_sandwich": 1,
    "bearish_engulfing_sandwich": -1,
    "bullish_abandoned_baby": 1, "bearish_abandoned_baby": -1,
    "rising_three_methods": 1, "falling_three_methods": -1,
}
_MARKER_CHART = {"head_shoulders": -1, "double_top": -1,
                 "inv_head_shoulders": 1, "double_bottom": 1}
_MARKER_BLOCKS = {"breaker_blocks": {"breaker": None},
                  "mitigation_blocks": {"bullish_ob": 1,
                                        "bearish_ob": -1}}
_MARKER_TFS = frozenset({"M1", "M5", "M15", "M30", "H1", "H4",
                         "D1", "W1", "MN1", "unknown"})


def _marker_int(v, lo, hi):
    """Exact plain int (census11b): a float/Decimal count
    or direction is type dress, never a recorded read —
    census_reads already refuses it, markers must agree."""
    return v if type(v) is int and lo <= v <= hi else None


def _marker_price(v):
    """Gold price envelope (census11b, the assessment
    renderer's 50..100000): cents / x1000 / /1000 foreign
    scale recorded as a premium read before."""
    f = _num(v)
    return f if f is not None and 50.0 <= f <= 100000.0 \
        else None


def _is_roster(v) -> bool:
    # Producer rows are a list (census12b): a set/generator
    # roster is container dress judged by iteration order —
    # census_reads already refuses it, markers must agree.
    return isinstance(v, (list, tuple))


_TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800,
               "H1": 3600, "H4": 14400, "D1": 86400,
               "W1": 604800, "MN1": 2678400}


def _marker_stamp(census):
    """(UTC-naive bar stamp, was-aware) or None: a real bar
    stamp, a known frame label, and no future bar (census8b:
    a 2099 stamp recorded a census that has not happened;
    +2d covers broker server-clock lead)."""
    if _plain(census.get("frame")) not in _MARKER_TFS:
        return None
    stamp = _plain(census.get("bar_ts"))
    if stamp is None or len(stamp) > 64 or ":" not in stamp \
            or not stamp.isascii():
        return None
    try:
        parsed = datetime.fromisoformat(
            stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.year < 2000:
        return None
    aware = parsed.tzinfo is not None
    if aware:
        parsed = parsed.astimezone(timezone.utc) \
            .replace(tzinfo=None)
    if parsed > datetime.now(timezone.utc).replace(
            tzinfo=None) + timedelta(days=2):
        return None
    return parsed, aware


def _marker_stamp_ok(census) -> bool:
    return _marker_stamp(census) is not None


def _census_markers(census: dict) -> dict:
    """Per-record capability markers when the record carries a
    census-evidence snapshot (live/census_evidence.py): each
    wired capability reports what THIS record recorded — the
    flipped, truthful counterpart of the pre-wiring census
    facts.  A snapshot that is present but not recorded
    (warmup/replay, no frame in scope) marks every wired
    capability not_recorded WITH its reason.

    Census6b/7b: each section is validated on its own status
    and content identity (declared taxonomy name + direction,
    premium zone/allowed/range, block rows, pattern
    kind/direction/status, RS peers/score, engulfing
    direction) and the snapshot stamp/frame — a forged
    "recorded" section reads unavailable, never as evidence,
    and duplicate rows count once."""
    census = _snap(census)
    keys = ("named_candlestick_taxonomy", "premium_discount",
            "legacy_smc_block", "chart_patterns",
            "relative_strength", "engulfing")
    bar = _marker_stamp(census)
    if _plain(census.get("status")) != "recorded" \
            or bar is None:
        reason = _clean_text(census.get("reason"), 200) \
            or "census unavailable"
        return {k: f"not_recorded — {reason}" for k in keys}
    # Affix twins / phrase-secret detail (census12b):
    # usd_status or premium_discount2 beside the recorded
    # snapshot, eq_usd/status2 inside a section, or a
    # dissenting/secret detail sentence is a second
    # identity claiming the census — census_reads refuses
    # the whole snapshot, markers must not record it.
    _top_known = {"status", "frame", "bar_ts", "basis",
                  "reason", "chart_patterns",
                  "premium_discount", "breaker_blocks",
                  "mitigation_blocks", "relative_strength",
                  "candles"}
    _sec_known = {
        "chart_patterns": {"status", "active", "event",
                           "reason"},
        "premium_discount": {"status", "zone", "eq",
                             "range_high", "range_low",
                             "ote_low", "ote_high", "ote_50",
                             "allowed_direction", "detail",
                             "reason"},
        "breaker_blocks": {"status", "count", "freshest",
                           "reason"},
        "mitigation_blocks": {"status", "count",
                              "freshest", "reason"},
        "relative_strength": {"status", "frame", "dollar",
                              "silver", "score", "reason"},
        "candles": {"status", "engulfing", "taxonomy",
                    "reason"}}

    def _affix_twin(key, known):
        if not isinstance(key, str) or key in known:
            return False
        folded = _fold_key(key)
        return bool(folded) and _strip_affixes(folded) in {
            _fold_key(k) for k in known}

    if any(_affix_twin(k, _top_known) for k in census):
        return {k: "not_recorded — census unavailable"
                for k in keys}
    census = dict(census)
    for _sec_key, _known in _sec_known.items():
        _sec = census.get(_sec_key)
        if not isinstance(_sec, dict):
            continue
        _detail = _snap(_sec).get("detail")
        if any(_affix_twin(k, _known) for k in _snap(_sec)) \
                or (isinstance(_detail, str) and (
                    _phrase_dissent(_detail)
                    or _roster_claim(_detail)
                    or _decoded_note_fields(_detail)
                    and "__duplicate_json__" in (
                        _decoded_note_fields(_detail) or {})
                    or _redact_secrets(_detail) != _detail)):
            census[_sec_key] = {
                "status": "unavailable",
                "reason": f"{_sec_key} produced no usable "
                          "read"}
    out: dict[str, str] = {}
    candles, candles_why = _census_section(census, "candles")
    if candles is None:
        out["named_candlestick_taxonomy"] = (
            f"recorded as unavailable — {candles_why}")
        out["engulfing"] = (
            f"recorded as unavailable — {candles_why}")
    else:
        names, seen, sound = [], set(), \
            _is_roster(candles.get("taxonomy"))
        for hit in _rows(candles.get("taxonomy")):
            hit = _snap(hit)
            name = _plain(hit.get("name"))
            age = _marker_int(hit.get("bars_ago"), 0, 9)
            if name not in _MARKER_TAXONOMY or age is None \
                    or _MARKER_TAXONOMY[name] != _marker_int(
                        hit.get("direction"), -1, 1):
                sound = False
                break
            # Row stamp identity (census8b): a bars_ago claim
            # whose stamp is ancient/future against the
            # census bar is forged freshness.
            row_stamp = hit.get("bar_ts")
            if row_stamp is not None:
                parsed = _marker_stamp(
                    {"frame": census.get("frame"),
                     "bar_ts": row_stamp})
                tf_s = _TF_SECONDS.get(
                    _plain(census.get("frame")))
                if parsed is None or parsed[1] != bar[1] \
                        or parsed[0] > bar[0] \
                        or (age == 0) != (parsed[0] == bar[0]) \
                        or (tf_s is not None and (
                            bar[0] - parsed[0]).total_seconds()
                            > max(30 * tf_s + 172800,
                                  400 * 86400)):
                    sound = False
                    break
            if (name, age) in seen:
                continue
            seen.add((name, age))
            names.append(f"{name} ({age} bar(s) ago)")
        if not sound:
            out["named_candlestick_taxonomy"] = (
                "recorded as unavailable — taxonomy rows are "
                "not a recorded read")
        else:
            out["named_candlestick_taxonomy"] = (
                "recorded — named candlestick patterns on this "
                "record: "
                f"{', '.join(names) or 'none in the last 10 bars'}"
                "; recorded only, no decision weight (failed "
                "confirmation on the full inversion population)")
        eng = _snap(candles.get("engulfing"))
        direction = _marker_int(eng.get("direction"), -1, 1)
        if direction is None:
            out["engulfing"] = (
                "recorded as unavailable — engulfing "
                "direction is not a recorded read")
        else:
            out["engulfing"] = (
                "recorded — engulfing direction "
                f"{direction} on the last two bars of this "
                "record's frame; recorded only, no decision "
                "weight (too rare to measure)")
    pd_read, pd_why = _census_section(
        census, "premium_discount")
    zone = _plain(pd_read.get("zone")) if pd_read else None
    eq = _marker_price(pd_read.get("eq")) if pd_read else None
    hi = _marker_price(pd_read.get("range_high")) if pd_read else None
    lo = _marker_price(pd_read.get("range_low")) if pd_read else None
    allowed = _marker_int(pd_read.get("allowed_direction"),
                          -1, 1) if pd_read else None
    if pd_read is not None and eq is not None \
            and hi is not None and lo is not None \
            and 0 < lo <= eq <= hi <= 10.0 * lo \
            and abs(eq - (hi + lo) / 2.0) \
            <= max(0.02 * (hi - lo), 1e-9) \
            and (zone, allowed) in (("premium", -1),
                                    ("discount", 1)):
        out["premium_discount"] = (
            "recorded — premium/discount on this record: "
            f"{zone} (EQ {eq}); "
            "recorded only, no decision weight (failed "
            "confirmation on the full inversion population)")
    else:
        out["premium_discount"] = (
            "recorded as unavailable — "
            f"{pd_why or 'no usable premium/discount read'}")
    counts = {}
    for key in ("breaker_blocks", "mitigation_blocks"):
        sec, _why = _census_section(census, key)
        count = _marker_int(sec.get("count"), 0, 60) \
            if sec is not None else None
        freshest = sec.get("freshest") if sec else None
        rows = _rows(freshest)
        if count is None or not _is_roster(freshest) \
                or len(rows) != min(3, count):
            count = None
        else:
            kinds = _MARKER_BLOCKS[key]
            identities = set()
            for row in rows:
                row = _snap(row)
                kind = _plain(row.get("kind"))
                direction = _marker_int(
                    row.get("direction"), -1, 1)
                top = _marker_price(row.get("top"))
                bottom = _marker_price(row.get("bottom"))
                level = row.get("level")
                level = _marker_price(level) \
                    if level is not None else None
                # Duplicate freshest rows inflate the count
                # claim's evidence (census8b).
                identity = (kind, top, bottom,
                            _plain(row.get("bar_ts")))
                if kind not in kinds or direction not in (-1, 1) \
                        or kinds[kind] not in (None, direction) \
                        or top is None or bottom is None \
                        or bottom <= 0 or top < bottom \
                        or top > 10.0 * bottom \
                        or identity in identities \
                        or (row.get("level") is not None
                            and (level is None
                                 or level < bottom or level > top)):
                    count = None
                    break
                identities.add(identity)
        counts[key] = count
    if counts["breaker_blocks"] is None \
            or counts["mitigation_blocks"] is None:
        out["legacy_smc_block"] = (
            "recorded as unavailable — breaker/mitigation "
            "block counts are not a recorded read; recorded "
            "only, no decision weight")
    else:
        out["legacy_smc_block"] = (
            "partially_integrated — breaker "
            f"({counts['breaker_blocks']}) + mitigation "
            f"({counts['mitigation_blocks']}) blocks recorded "
            "on this record from live/patterns.py helpers; "
            "the structure/order-block/FVG helpers remain "
            "unconsumed legacy duplicates (live SMC evidence "
            "comes from the playbooks and live/zones.py); "
            "recorded only, no decision weight (re-measured "
            "2026-12-12, corrected breaker definition: breaker "
            "below the 0.10R bar on levels, mitigation failed "
            "confirmation)")
    cp, cp_why = _census_section(census, "chart_patterns")
    if cp is None or not _is_roster(cp.get("active")):
        out["chart_patterns"] = (
            "recorded as unavailable — "
            f"{cp_why or 'no usable chart-pattern read'}")
    else:
        kinds, seen, sound = [], set(), True
        rows = list(_rows(cp.get("active")))
        event = cp.get("event")
        if event is not None:
            ev_pat = _snap(event)
            ev_kind = _plain(ev_pat.get("kind"))
            if ev_kind not in _MARKER_CHART \
                    or _MARKER_CHART[ev_kind] != _marker_int(
                        ev_pat.get("direction"), -1, 1) \
                    or _plain(ev_pat.get("status")) not in (
                        "active", "broken"):
                sound = False
        for pat in rows:
            pat = _snap(pat)
            kind = _plain(pat.get("kind"))
            status = _plain(pat.get("status"))
            if kind not in _MARKER_CHART \
                    or _MARKER_CHART[kind] != _marker_int(
                        pat.get("direction"), -1, 1) \
                    or status not in ("active", "broken") \
                    or any(pat.get(k) is not None
                           and _marker_price(pat.get(k))
                           is None
                           for k in ("neckline", "extreme",
                                     "target")):
                sound = False
                break
            if (kind, status) in seen:
                continue
            seen.add((kind, status))
            kinds.append(f"{kind} ({status})")
        if not sound:
            out["chart_patterns"] = (
                "recorded as unavailable — chart-pattern rows "
                "are not a recorded read")
        else:
            out["chart_patterns"] = (
                "recorded — classical chart patterns on this "
                f"record: {', '.join(kinds) or 'none active'}; "
                "recorded only, no decision weight (active "
                "patterns do not move expectancy)")
    rs, rs_why = _census_section(census, "relative_strength")
    dollar = _snap(rs.get("dollar")) if rs else {}
    silver = _snap(rs.get("silver")) if rs else {}
    trend = _marker_int(dollar.get("trend"), -1, 1)
    pct = _num(dollar.get("percentile"))
    ratio = dollar.get("ratio")
    score = rs.get("score") if rs else None
    if rs is not None and dollar.get("available") is True \
            and trend is not None and pct is not None \
            and 0.0 <= pct <= 100.0 \
            and (ratio is None or (_num(ratio) is not None
                                   and _num(ratio) > 0)) \
            and silver.get("available") is False \
            and all(silver.get(k) is None for k in
                    ("trend", "percentile", "ratio")) \
            and (score is None or _num(score) == float(trend)):
        out["relative_strength"] = (
            "recorded — relative strength vs DXY (H1) on this "
            f"record: trend {trend}, percentile {pct}; "
            "recorded only, no decision weight (unmeasured — "
            "no DXY peer in the replay population)")
    else:
        out["relative_strength"] = (
            "recorded as unavailable — "
            f"{rs_why or 'no usable relative-strength read'}")
    return out


#: The owner's assessment verdict vocabulary (Amendment 3).
ASSESSMENT_VERDICTS = ("signal", "watch", "no-setup", "rejected",
                       "expired")


def _scenario_rows(value):
    """Validated competing-scenario rows, or None for junk."""
    if not isinstance(value, (list, tuple)):
        return None
    out, seen = [], set()
    for row in _rows(value)[:20]:
        row = _snap(row)
        scenario = _clean_text(row.get("scenario"), 500)
        if scenario is None:
            continue
        status = _clean_text(row.get("status"), 500) \
            or "status not recorded"
        identity = (_fold_label(scenario), _fold_label(status))
        if identity in seen:  # one scenario, counted once
            continue
        seen.add(identity)
        out.append({"scenario": scenario, "status": status})
    return out


def assessment_block(*, outcome: str,
                     decision: dict | None = None,
                     evidence: dict | None = None,
                     candidate: dict | None = None,
                     reason: str = "",
                     reason_code: str | None = None,
                     last_bar_ts=None,
                     data_freshness_s=None,
                     overlay: dict | None = None) -> dict:
    """Shape ONE evaluation record's MARKET ASSESSMENT block
    (Amendment 3, owner clarification 2026-10-23).

    The owner reads "signals" as a structured market assessment,
    not a bare BUY/SELL: structure read, HTF context, detected
    evidence with detector + source-bar timestamps, supporting
    vs contradictory evidence as SEPARATE lists (correlated items
    grouped — they are one event, not stacked confirmations),
    competing scenarios, a verdict in the owner's vocabulary
    (signal / watch / no-setup / rejected / expired) and a
    plain-language reason.  Where a route genuinely produces no
    structure read, no scenarios or no evidence, the field says
    so EXPLICITLY (``status: absent / not_produced``) — a missing
    field is a silent gap; a marked field is a fact.  Nothing
    here invents a score or a read: every value is derived from
    the record's own evidence/decision blocks, or marked absent.

    Census6b: inputs are snapshotted from stored values; junk
    sections degrade to named absence (never crash, never
    fabricate); duplicate evidence items count once; the
    independent-group list is DERIVED from the evidence groups
    (a forged list is ignored); an overlay may add richer
    route fields but can never overwrite the verdict, reason,
    evidence, groups or capability markers.
    """
    ev = _snap(evidence)
    dec = _snap(decision)
    cand = _snap(candidate)
    outcome = _plain(outcome)
    code = _code(reason_code) or _code(dec.get("reason_code"))
    bucket = decision_bucket(dec) if dec else None
    # --- verdict, in the owner's vocabulary -------------------
    if outcome == "candidate_emitted":
        if bucket == "ordered":
            verdict = "signal"
        elif code in ("path.trigger_not_fired",
                      "path.setup_registered",
                      "path.shadow_route"):
            verdict = "watch"
        elif bucket == "ineligible":
            verdict = ("expired" if code in (
                "gate.data", "path.warmup_ineligible")
                else "rejected")
        elif bucket == "refused":
            verdict = ("expired" if code == "gate.data"
                       else "rejected")
        else:  # no_order / unresolved: observed, not acted on
            verdict = "watch"
    elif outcome == "not_eligible":
        verdict = ("expired" if code in (
            "gate.data", "path.warmup_ineligible")
            else "no-setup")
    elif outcome == "stamp_proceeding":
        verdict = "watch"
    else:  # no_setup / exception / skipped shapes
        verdict = "no-setup"
    # --- plain-language reason --------------------------------
    reason_text = _clean_text(dec.get("reason")) \
        or _clean_text(reason)
    if not reason_text:
        reason_text = {
            "signal": "setup qualified and the order was placed",
            "watch": "candidate observed; no order resulted",
            "no-setup": "evaluation completed; no setup present",
            "rejected": f"refused ({code})" if code
                        else "refused",
            "expired": "candidate expired or warmup-sourced — "
                       "never execution-eligible",
        }[verdict]
    # --- structure read + HTF context --------------------------
    inferred = _snap(ev.get("inferred"))
    observed = _snap(ev.get("observed"))
    structure_read: dict = {}
    for key in ("regime", "posture", "journey_state", "alignment"):
        if inferred.get(key) is not None:
            structure_read[key] = _safe_copy(inferred[key])
    if ev.get("structure") is not None:
        structure_read["structure"] = _safe_copy(ev["structure"])
    if not structure_read:
        structure_read = {
            "status": "absent",
            "note": "this route produces no structure read"}
    htf_context: dict = {}
    for key in ("d1_bias_context", "hierarchy"):
        if ev.get(key) is not None:
            htf_context[key] = _safe_copy(ev[key])
    for key in ("bias_d1", "bias_h4", "session_bucket"):
        if observed.get(key) is not None:
            htf_context[key] = _safe_copy(observed[key])
    if not htf_context:
        htf_context = {
            "status": "absent",
            "note": "this route records no HTF context snapshot"}
    # --- detected evidence, itemized ---------------------------
    # Breadth is derived from items actually present
    # (census8b): a group naming absent texts minted
    # independent groups, a respelled twin counted twice,
    # and one item in both stances voted both ways —
    # dissent wins and the item counts once.
    def _ident(text):
        # Identity variants (census10b): the folded label,
        # its compound squash ("set-up" == "setup") and its
        # reversal ("pu tes ahpla") are one evidence item.
        folded = _fold_label(text) or ""
        return {folded, folded.replace(".", ""),
                folded[::-1],
                folded[::-1].replace(".", "")}

    def _flat_texts(value, depth=0):
        # String / dict-item / nested-list evidence dress
        # (census11b): a bare-string dissent, an
        # {"item": ...} row and a nested list were dropped
        # whole, erasing the contradiction.  Set/generator
        # dress (census12b) flattens bounded the same way;
        # overflow carries a sentinel so unreadable dissent
        # fails closed instead of truncating away.
        if depth > 3:
            return ["\x00overflow"]
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            snap = _snap(value)
            for key in ("item", "text", "name", "label"):
                if isinstance(snap.get(key), str):
                    return [snap[key]]
            return []
        if isinstance(value, (set, frozenset)):
            rows = sorted(value, key=repr)
            if len(rows) > 10000:
                return ["\x00overflow"]
        else:
            rows = _rows(value)
        out = []
        for item in rows:
            out.extend(_flat_texts(item, depth + 1))
            if len(out) > 10000:
                out.append("\x00overflow")
                break
        return out

    def _texts(value):
        out, seen = [], set()
        for text in _flat_texts(value):
            text = _clean_text(text, 1000)
            if text is None or _ident(text) & seen:
                continue
            seen |= _ident(text)
            out.append(text)
            if len(out) >= 100:
                break
        return out

    # Dissent under a synonym key is still dissent
    # (census10b, hyphen/plural/nested census11b):
    # "counter-evidence" / "opposing_evidence" /
    # "contradicting" and a nested evidence block beside
    # supporting hid the contradiction entirely.
    _contra_keys = {_fold_key(k) for k in (
        "contradictory", "contradictions", "against",
        "dissent", "opposing", "opposition", "contra",
        "refuting", "counter_evidence", "counter-evidence",
        "contrary", "opposing_evidence", "contradicting",
        "against_evidence", "counterevidence")}
    _support_keys = {_fold_key(k) for k in (
        "supporting", "supportings", "support",
        "supporting_evidence", "supports", "for")}
    contra_raw, support_raw = [], []

    def _collect(block, depth=0):
        if depth > 3 or not isinstance(block, dict):
            return
        for key, value in _snap(block).items():
            folded = _fold_key(key)
            if folded in _contra_keys:
                contra_raw.extend(
                    _flat_texts(value)[:10000])
            elif folded in _support_keys:
                support_raw.extend(
                    _flat_texts(value)[:10000])
            elif folded == _fold_key("evidence") \
                    and isinstance(value, dict):
                _collect(value, depth + 1)

    _collect(ev)
    # Overflow sentinel (census12b) survives the collect cap:
    # unreadable dissent cancels the supporting claim.
    _contra_overflow = "\x00overflow" in contra_raw or \
        len(contra_raw) >= 10000
    contra_raw = [t for t in contra_raw
                  if t != "\x00overflow"]
    support_raw = [t for t in support_raw
                   if t != "\x00overflow"]
    contradictory = _texts(contra_raw)
    # Truncation never hides dissent (census10b): the
    # rendered list caps at 100, but the dissent identity
    # scan reads past the cap — a twin at position 101
    # still cancels its supporting claim.
    contra_folds = set()
    for text in contra_raw:
        text = _clean_text(text, 1000)
        if text is not None:
            contra_folds |= _ident(text)
    supporting = [] if _contra_overflow else [
        t for t in _texts(support_raw)
        if not _ident(t) & contra_folds]
    present = set()
    for t in supporting + contradictory:
        present |= _ident(t)
    group_of: dict[str, str] = {}
    for gname, items in _snap(ev.get("evidence_groups")).items():
        if _token(gname) is None:
            continue
        for text in _flat_texts(items):
            text = _clean_text(text, 1000)
            if text is not None \
                    and _ident(text) & present:
                for ident in _ident(text):
                    group_of.setdefault(ident, gname)
    prov = _snap(ev.get("provenance"))

    def _ts_text(v):
        # A source stamp must parse as a real, non-future bar
        # time (census8b): "filled PASS" / 2099 text rode the
        # record as a source_bar_ts.
        text = _clean_text(v, 100)
        if text is not None:
            if not text.isascii() or ":" not in text:
                return None
            try:
                parsed = datetime.fromisoformat(
                    text.replace("Z", "+00:00"))
            except ValueError:
                return None
            probe = parsed
            if probe.tzinfo is not None:
                probe = probe.astimezone(timezone.utc) \
                    .replace(tzinfo=None)
            if probe.year < 2000 or probe > datetime.now(
                    timezone.utc).replace(tzinfo=None) \
                    + timedelta(days=2):
                return None
            return text
        # A real timestamp object (datetime / pandas Timestamp):
        # read its stored calendar fields, never a claimed str.
        if isinstance(v, datetime):
            tz = datetime.tzinfo.__get__(v)
            if tz is not None and type(tz) is not timezone:
                try:
                    from zoneinfo import ZoneInfo
                    if type(tz) is not ZoneInfo:
                        return None
                except Exception:  # noqa: BLE001
                    return None
            plain = datetime(
                datetime.year.__get__(v),
                datetime.month.__get__(v),
                datetime.day.__get__(v),
                datetime.hour.__get__(v),
                datetime.minute.__get__(v),
                datetime.second.__get__(v),
                datetime.microsecond.__get__(v), tzinfo=tz)
            probe = plain
            if probe.tzinfo is not None:
                probe = probe.astimezone(timezone.utc) \
                    .replace(tzinfo=None)
            if probe.year < 2000 or probe > datetime.now(
                    timezone.utc).replace(tzinfo=None) \
                    + timedelta(days=2):
                return None
            # The offset is part of the stamp's identity
            # (census7b): 15:00+05:00 is not a bare 15:00.
            return plain.isoformat()
        return None

    src_ts = _ts_text(prov.get("evaluated_bar_ts")) \
        or _ts_text(prov.get("touch_ts")) \
        or _ts_text(last_bar_ts)
    detector = _clean_text(ev.get("route"), 80) \
        or "route_not_recorded"

    def _items(texts, stance):
        return [{"item": t, "stance": stance,
                 "detector": detector,
                 "source_bar_ts": src_ts,
                 "evidence_group": group_of.get(_fold_label(t))}
                for t in texts]

    evidence_items = (_items(supporting, "supporting")
                      + _items(contradictory, "contradictory"))
    # --- competing scenarios ------------------------------------
    scenarios = _scenario_rows(dec.get("competing_scenarios"))
    if scenarios is None:
        scenarios = {
            "status": "not_produced",
            "note": "this route produces no competing scenarios"}
    # --- capability / freshness markers --------------------------
    markers = dict(ASSESSMENT_CAPABILITY_MARKERS)
    census = ev.get("census")
    if isinstance(census, dict):
        markers.update(_census_markers(census))
    if not ev:
        markers["evidence"] = ("absent — this evaluation produced "
                               "no evidence block")
    elif not {k: v for k, v in ev.items() if k != "census"}:
        markers["evidence"] = ("absent — this evaluation produced "
                               "no route evidence block (census "
                               "snapshot only)")
    freshness = _num(data_freshness_s)
    if data_freshness_s is None:
        markers["data_freshness"] = ("not_recorded — no freshness "
                                     "measurement on this record")
    elif freshness is None or freshness < 0 \
            or freshness > 10 ** 7:
        markers["data_freshness"] = (
            "invalid — freshness measurement on this record "
            "is not a sound age in seconds")
    elif code == "gate.data":
        markers["data_freshness"] = (
            f"stale — freshness {freshness}s was refused "
            "as gate.data")
    # Floor verdict rebuilt from the producer's shape
    # (geometry_floor.floor_verdict_block, census8b): a
    # forged {"line": "PASS filled"} block, or a refused
    # floor beside an ordered bucket, never rides.
    fv = _snap(dec.get("floor_verdict")
               or cand.get("floor_verdict"))
    floor_verdict = None
    if _plain(fv.get("verdict")) in ("refused", "passed") \
            and _clean_text(fv.get("line"), 500) \
            and not (_plain(fv.get("verdict")) == "refused"
                     and (bucket == "ordered"
                          or _plain(dec.get("order_result"))
                          in ORDERED_RESULTS)) \
            and not (_plain(fv.get("verdict")) == "passed"
                     and _code(fv.get("reason_code"))
                     == "risk.geometry"):
        floors = _snap(fv.get("floors"))
        floor_verdict = {
            "reason_code": _code(fv.get("reason_code")),
            "verdict": _plain(fv.get("verdict")),
            "line": _clean_text(fv.get("line"), 500),
            "detail": _clean_text(fv.get("detail"), 500) or "",
            **{k: _num(fv.get(k)) for k in (
                "atr", "invalidation_distance",
                "target_distance", "range_distance",
                "invalidation_atr", "target_atr",
                "range_atr")},
            "floors": {
                k: _num(floors.get(k))
                for k in ("invalidation_atr", "target_atr")}}
    block = {
        "verdict": verdict,
        "reason_text": reason_text,
        **({"floor_verdict": floor_verdict}
           if floor_verdict else {}),
        "structure_read": structure_read,
        "htf_context": htf_context,
        "evidence_items": evidence_items,
        "supporting_evidence": supporting,
        "contradictory_evidence": contradictory,
        "independent_evidence_groups": sorted(
            set(group_of.values())),
        "competing_scenarios": scenarios,
        "capability_markers": markers,
    }
    # Overlay: richer route fields only.  Core fields are the
    # derived truth and cannot be overwritten; competing
    # scenarios from the overlay are validated like the
    # decision's own.
    protected = {"verdict", "reason_text", "floor_verdict",
                 "structure_read", "htf_context",
                 "evidence_items", "supporting_evidence",
                 "contradictory_evidence",
                 "independent_evidence_groups",
                 "capability_markers"}
    for key, value in _snap(overlay).items():
        if value is None or key in protected \
                or _token(key) is None:
            continue
        if key == "competing_scenarios":
            rows = _scenario_rows(value)
            if rows:
                block[key] = rows
            continue
        block[key] = _sanitize_sizing(value)
    return block


def category_for_code(code: str | None,
                      result: str | None = None) -> int | None:
    """The directive §3 category (1–10) for a namespaced reason
    code.  A MAPPED code wins over the result label: a decision
    step may accept a candidate whose ORDER is then refused by a
    hard-risk veto (friction, margin) or an order-path gate — the
    category must name the stage where the trade actually died
    (the §3 exit criterion), not the earlier stage it passed.
    With no mapped code, an accepted/ordered result is category
    10; an unmapped refusal returns None (the code itself still
    carries the exact reason — a category is never invented).

    Census6b: a present-but-noncanonical code (respelled,
    homoglyph, zero-width, junk type) is a refusal-shaped
    record whose category is unknown — it never falls through
    to category 10 on an "accepted" label."""
    if code is not None:
        canonical = _code(code)
        if canonical is None:
            return None
        mapped = _CODE_TO_CATEGORY.get(canonical)
        if mapped is not None:
            return mapped
        # An unmapped canonical code beside an accepted label
        # is not acceptance evidence either.
        if _plain(result) in ("accepted", "ordered",
                              "layered"):
            return None
        return None
    if _plain(result) in ("accepted", "ordered", "layered"):
        return CATEGORY_ACCEPTED
    return None


def classify_reason(reason: str) -> str:
    """Map a legacy free-text refusal reason to its namespaced
    reason code.  Used where the refusal text is produced by a
    shared helper (hard lines, posture, journey); the primary call
    sites pass explicit codes, this is the fallback classifier —
    namespaced conservatively so a mis-map lands in the right
    CLASS even when the exact code is generic.

    Census6b: stored text only, zero-width/homoglyph respells
    folded, word-boundary matching ("unpaused"/"exceptionless"
    are not paused/exception), and a negated mention ("not
    friction", "no exception", "market_closed=false") does not
    classify as the thing it denies."""
    # Folded past respelling (census8b): fullwidth/combining/
    # format-char dress classified as gate.location before.
    if isinstance(reason, str):
        _ratio = re.search(
            r"(?i)spread\s*/\s*stop\s*[:=]?\s*"
            r"(0\.\d+|1(?:\.\d+)?)", reason)
        if _ratio and float(_ratio.group(1)) > 0.10:
            return "gate.friction"
        if any(_fold_label(_cand) == "friction"
               for _cand in _exec15c_variants(reason)):
            return "gate.friction"
    low = _fold_label(reason) or ""
    # Reversed dress (census10b): "noitcirf" is friction.
    low_rev = low[::-1]

    def hit(*phrases):
        for phrase in phrases:
            phrase = _fold_label(phrase) or phrase
            for m in re.finditer(
                    r"(?<![a-z0-9])" + re.escape(phrase)
                    + r"(?![a-z0-9])", low):
                before = low[max(0, m.start() - 24):m.start()]
                after = low[m.end():m.end() + 8]
                # Folded text (census8b): separators are "."
                # and leet folds l->i, so "not friction" reads
                # "not.friction" and "=false" reads "=faise" —
                # the negation check must speak the folded
                # dialect or it never fires (battery58).
                if re.search(
                        r"(?<![a-z0-9])(not|no|never|without|"
                        r"isnt|isn't|non)[\s_.\-]*$", before) \
                        or after.startswith(("=false", "= false",
                                             "=faise", "=.faise")):
                    continue
                return True
            for m in re.finditer(
                    r"(?<![a-z0-9])" + re.escape(phrase)
                    + r"(?![a-z0-9])", low_rev):
                # A negated mention in reversed dress
                # reads "friction.not" here — still not
                # friction.
                if low_rev[m.end():m.end() + 9].startswith(
                        (".not", ".no", ".never",
                         ".without")):
                    continue
                return True
        return False

    # Synonym prose (census11b): plain-English refusal
    # phrases classified gate.location — a solvency /
    # friction / floor death named as a location fact.
    # Plain-phrase dissent (census12b) names its class:
    # a dead setup, a do-not-take, an unfilled order.
    if hit("setup is dead", "setup dead", "trade is dead"):
        return "path.invalidated"
    if hit("do not take", "did not take", "not taken",
           "trade was not taken", "passed on this",
           "stand aside"):
        return "judgment.abstain"
    if hit("order was not filled", "not filled",
           "no order was placed", "order not placed",
           "did not place", "fill failed",
           "zero orders", "zero fills", "not a single",
           "never went through", "did not go through",
           "nothing was placed", "broker said no"):
        return "order.broker_rejected"
    if hit("judgment abstain", "judgment abstained",
           "abstain", "abstained"):
        return "judgment.abstain"
    if hit("ineligible", "not eligible"):
        return "path.warmup_ineligible"
    if hit("broker rejected", "order rejected",
           "broker rejection"):
        return "order.broker_rejected"
    if hit("geometry floor", "risk.geometry",
           "invalid geometry", "geometry too tight") \
            or (hit("invalidation", "stop")
                and hit("noise")):
        return "risk.geometry"
    if hit("asymmetry_floor", "min_score"):
        return "floor.total"
    if hit("cost_gate", "friction", "spread_blowout",
           "cost_blowout", "spread blowout",
           "cost blowout", "spread too wide",
           "spread excessive", "cost too high"):
        return "gate.friction"
    if hit("margin_shield", "margin", "risk_guard",
           "sizing_decline", "insufficient funds",
           "insufficient_funds", "no money", "no_money",
           "insolvency", "no funds", "funds insufficient",
           "solvency failed", "account empty",
           "drawdown halt", "position limit",
           "max positions"):
        return "gate.solvency"
    if hit("kill_switch", "kill switch", "killswitch",
           "trading halted"):
        return "path.kill_switch"
    if hit("below_floor", "below floor", "floor_failure",
           "floor failure", "score_too_low",
           "score too low", "score below minimum",
           "below the floor", "floor not met",
           "not qualified", "unqualified"):
        return "floor.total"
    if hit("cooldown"):
        return "path.cooldown"
    if hit("news blackout"):
        return "regime.news"
    if hit("session_scope", "session scope",
           "session closed"):
        return "regime.session"
    if hit("tripwire"):
        return "gate.instrument"
    if hit("hunting", "zone_used_up") \
            or (hit("zone") and hit("used_up")):
        return "gate.location"
    if hit("posture", "shelved", "churn", "clock float",
           "stand_aside"):
        return "regime.scope"
    if hit("flip"):
        return "direction.flip"
    if hit("bias", "direction", "directional_conflict",
           "directional conflict"):
        return "direction.bias_conflict"
    if hit("manipulation"):
        return "path.manipulation_blocked"
    if hit("paused"):
        return "path.paused"
    if hit("market_closed", "market closed",
           "closed_market", "closed market",
           "market shut"):
        return "path.market_closed"
    if hit("feed stale", "feed degraded", "stale feed",
           "feed dead"):
        return "feed.stale"
    if hit("playbook_error", "exception"):
        return "path.exception"
    return "gate.location"


def _stream_rows(records):
    """Yield rows snapshotting AS YIELDED (jrnl11b TOCTOU):
    materialising a generator first let a later yield
    mutate an already-yielded refusal into an order."""
    if isinstance(records, (list, tuple)):
        yield from _rows(records)
        return
    if hasattr(records, "__next__") and hasattr(
            records, "__iter__"):
        count = 0
        try:
            for item in records:
                count += 1
                if count > 2_000_000:
                    break
                yield item
        except Exception:  # noqa: BLE001 — keep yielded
            return
        return
    return


def _deep_plain(value, depth=0):
    if depth > 8:
        return None
    if isinstance(value, dict):
        return {k: _deep_plain(v, depth + 1)
                for k, v in _snap(value).items()}
    if isinstance(value, (list, tuple)):
        return [_deep_plain(v, depth + 1)
                for v in _rows(value)]
    if isinstance(value, str):
        return _plain(value)
    return value


def evaluation_records(records: list[dict]) -> list[dict]:
    """All funnel evaluation records in a journal read.

    Census6b: junk containers/rows are absent, the type stamp
    is exact, and rows are snapshots (mutating a returned row
    never rewrites the journal record)."""
    out = []
    for rec in _stream_rows(records):
        snap = _deep_plain(rec) if isinstance(
            rec, dict) else {}
        if _plain(snap.get("type")) == "evaluation":
            out.append(snap)
    return out


def _new_funnel_slot() -> dict:
    """One empty per-playbook funnel slot (the shape
    :func:`summarize_evaluations` returns per playbook)."""
    return {
        "evaluations": 0, "by_clock": {}, "outcomes": {},
        "candidates": 0, "refusals_by_code": {},
        "refusals_by_category": {},
        "terminal_by_code": {}, "qualified": 0,
        "reached_execution": 0, "orders": {},
        "terminal": {"ordered": 0, "refused": 0, "ineligible": 0,
                     "no_order": 0, "unresolved": 0, "shelf": 0}}


def _count_map(value, *, key_ok) -> dict | None:
    """A {canonical key: exact positive count} map, or None
    when any entry is junk (the map is then untrusted)."""
    if not isinstance(value, dict):
        return None
    # perf20a: stored-items single pass.  Exact str keys
    # cannot duplicate (the _snap ambiguity case needs a
    # str subclass key, which takes the original path);
    # non-str keys are dropped by _snap, so skipped here.
    out = {}
    for key, n in dict.items(value):
        if type(key) is not str:
            if isinstance(key, str):
                break
            continue
        if type(n) is int:
            count = n if 0 <= n <= 10 ** 12 else None
        else:
            count = _exact_int(n, 0, 10 ** 12)
        if count is None or not key_ok(key):
            return None
        if count:
            out[key] = out.get(key, 0) + count
    else:
        return out
    out = {}
    for key, n in _snap(value).items():
        count = _exact_int(n, 0, 10 ** 12)
        if not key_ok(key) or count is None:
            return None
        if count:
            out[key] = out.get(key, 0) + count
    return out


def _token_or_q(k: str) -> bool:
    return k == "?" or _token_ok(k)


def _code_or_nocode(k: str) -> bool:
    return k == "no_code_recorded" or _code_ok(k)


def _repair_slot(slot) -> dict:
    """A funnel slot that reconciles, or a fresh slot: a
    prefilled slot with impossible counts (negative,
    candidates > evaluations, terminal sum != candidates,
    qualified > candidates, junk maps) is corrupt state —
    folding into it would launder forged counts into the
    census, so it resets and only real records count."""
    if not isinstance(slot, dict):
        return _new_funnel_slot()
    slot = _snap(slot)
    ev = _exact_int(slot.get("evaluations"), 0, 10 ** 12)
    cand = _exact_int(slot.get("candidates"), 0, 10 ** 12)
    qualified = _exact_int(slot.get("qualified"), 0, 10 ** 12)
    reached = _exact_int(slot.get("reached_execution"),
                         0, 10 ** 12)
    # perf22b: _count_map keys here are exact strings, so
    # _token/_code verdicts are _token_ok/_code_ok directly.
    by_clock = _count_map(slot.get("by_clock"),
                          key_ok=_token_or_q)
    outcomes = _count_map(slot.get("outcomes"),
                          key_ok=_token_or_q)
    refusals = _count_map(slot.get("refusals_by_code"),
                          key_ok=_code_ok)
    orders = _count_map(slot.get("orders"),
                        key_ok=_token_ok)
    terminal_raw = _snap(slot.get("terminal"))
    terminal = {}
    for bucket in ("ordered", "refused", "ineligible",
                   "no_order", "unresolved", "shelf"):
        n = _exact_int(terminal_raw.get(bucket), 0, 10 ** 12)
        if n is None:
            return _new_funnel_slot()
        terminal[bucket] = n
    if any(k not in terminal for k in terminal_raw):
        return _new_funnel_slot()
    by_code_raw = _snap(slot.get("terminal_by_code"))
    terminal_by_code = {}
    for bucket, codes in by_code_raw.items():
        if bucket not in terminal:
            return _new_funnel_slot()
        cmap = _count_map(codes, key_ok=_code_or_nocode)
        if cmap is None \
                or sum(cmap.values()) != terminal[bucket]:
            return _new_funnel_slot()
        if cmap:
            terminal_by_code[bucket] = cmap
    if any(terminal[b] and b not in terminal_by_code
           for b in terminal):
        return _new_funnel_slot()
    categories = {}
    cat_raw = slot.get("refusals_by_category")
    if not isinstance(cat_raw, dict):
        return _new_funnel_slot()
    for key, n in dict.items(cat_raw):
        # JSON-reloaded slots carry category keys as strings.
        if isinstance(key, str) and _plain(key) in (
                "1", "2", "3", "4", "5", "6", "7", "8", "9"):
            key = int(_plain(key))
        cat = _exact_int(key, 1, 9)
        count = _exact_int(n, 0, 10 ** 12)
        if cat is None or count is None:
            return _new_funnel_slot()
        if count:
            categories[cat] = categories.get(cat, 0) + count
    if None in (ev, cand, qualified, reached) \
            or by_clock is None or outcomes is None \
            or refusals is None or orders is None \
            or cand > ev or qualified > cand or reached > cand \
            or sum(outcomes.values()) != ev \
            or sum(by_clock.values()) != ev \
            or sum(terminal.values()) != cand \
            or sum(refusals.values()) > terminal["refused"] \
            or sum(categories.values()) > sum(refusals.values()) \
            or sum(orders.values()) > cand:
        return _new_funnel_slot()
    return {"evaluations": ev, "by_clock": by_clock,
            "outcomes": outcomes, "candidates": cand,
            "refusals_by_code": refusals,
            "refusals_by_category": categories,
            "terminal_by_code": terminal_by_code,
            "qualified": qualified,
            "reached_execution": reached, "orders": orders,
            "terminal": terminal}


#: Last route-key tuple proven clean by funnel_fold_record.
_VALIDATED_ROUTE_KEYS: list = [()]

# perf22b: foreign-population folds were re-folded (36
# _fold_label calls) on every record; constant vocabulary.
_SOURCE_KEYS = ("evaluation_source", "source", "mode",
                "population", "environment", "origin")
_FOREIGN_POP_FOLDS = frozenset(
    _fold_label(_w) for _w in (
        "backtest", "backtested", "simulated",
        "simulation", "hypothetical", "offline"))


@functools.lru_cache(maxsize=4096)
def _ts_parse_cached(text: str):
    try:
        return datetime.fromisoformat(
            text.replace("Z", "+00:00"))
    except ValueError:
        return None


def funnel_fold_record(by_playbook: dict, state: dict,
                       rec: dict) -> None:
    """Fold ONE evaluation record into ``by_playbook`` + ``state``
    (``{"frame_mismatches": int, "trigger_events": dict}``) —
    the per-record body of :func:`summarize_evaluations`,
    factored out so the incremental lifecycle fold
    (``lifecycle_ledger.LedgerFold``) runs the SAME code one
    record at a time instead of a second copy that could
    drift.  Non-evaluation records are ignored; trigger-event
    records count into ``state["trigger_events"]`` only.

    Census6b: the record is snapshotted once from stored
    values; playbook/outcome/clock/stage identities are
    canonical tokens (a respelled identity is "?", never a
    second playbook or a candidate); a respelled kind is
    neither a trigger record nor evaluation presence; forged
    reason_category values are recomputed from the code (the
    judgment-abstain category, the one legitimate override,
    is kept only as an exact 1-9 int); corrupt prefilled
    slots/state reset instead of laundering forged counts."""
    _restore_canonical()
    if not isinstance(by_playbook, dict) \
            or not isinstance(state, dict):
        return
    # Repair shared state in place (stored-value writes).
    _frame_raw = dict.get(state, "frame_mismatches")
    if type(_frame_raw) is int \
            and 0 <= _frame_raw <= 10 ** 12:
        frame = _frame_raw
    else:
        frame = _exact_int(_frame_raw, 0, 10 ** 12)
        dict.__setitem__(state, "frame_mismatches",
                         frame if frame is not None else 0)
    _events_raw = dict.get(state, "trigger_events")
    if type(_events_raw) is dict and not _events_raw:
        # perf22b: _count_map({}) is {} — stored fresh,
        # exactly as the general path stores it.
        dict.__setitem__(state, "trigger_events", {})
    else:
        events = _count_map(
            _events_raw,
            key_ok=lambda k: k == "?"
            or k in TRIGGER_STAGES)
        dict.__setitem__(state, "trigger_events",
                         events or {})
    # Drop respelled/junk/duplicate-stored playbook keys
    # already in the fold: only the exact-string slot counts,
    # an evil twin slot's forged counts never total.
    # perf20a: the route-key verdict is a pure function of
    # the key tuple; with ~143 routes folded per record the
    # token scan dominated.  An identical tuple (same keys,
    # same order) was already proven clean; any insertion /
    # replacement / respelling changes the tuple and takes
    # the full scan below.
    _keys = tuple(dict.keys(by_playbook))
    _validated = _VALIDATED_ROUTE_KEYS[0]
    # Identity-safe compare: an evil str subclass key whose
    # __eq__ claims equality must never ride the cache.
    # perf22b: exact-str type set + C tuple equality is the
    # same verdict as the per-key genexpr.
    if _keys != _validated or (
            _keys and set(map(type, _keys)) != {str}):
        for key in _keys:
            if type(key) is not str or (
                    _plain(key) != "?"
                    and _token(key) is None):
                dict.__delitem__(by_playbook, key)
        _VALIDATED_ROUTE_KEYS[0] = tuple(
            dict.keys(by_playbook))
    rec = _snap(rec)
    if _plain(rec.get("type")) != "evaluation":
        return
    kind = _plain(rec.get("kind"))
    if kind == "trigger_event":
        stage = _plain(rec.get("trigger_stage"))
        stage = stage if stage in TRIGGER_STAGES else "?"
        events = dict.get(state, "trigger_events")
        events[stage] = events.get(stage, 0) + 1
        return
    if rec.get("kind") is _AMBIGUOUS or (
            kind is not None and _token(kind) is None):
        return  # respelled kind: neither trigger nor presence
    name = _token(rec.get("playbook"), "?")
    # Duplicate identity (jrnl11b): an exact re-emit carrying
    # identity (alert/evaluation id, or run+stamp) is one
    # evaluation, never a minted candidate/order.  Bare
    # identityless records stay distinct events.
    _identity = None
    for _id_key in ("alert_id", "evaluation_id", "event_id"):
        _id_val = rec.get(_id_key)
        if isinstance(_id_val, (str, int)) and not isinstance(
                _id_val, bool) and str(_id_val):
            _identity = (name, _id_key, _fold_label(
                str(_id_val)) or str(_id_val))
            break
    if _identity is None and _plain(rec.get("ts")) \
            and _plain(rec.get("run_id")):
        # Run+stamp alone is NOT identity (battery77 B, p0
        # acceptance): one sweep stamps every candidate it
        # finds with the same run/ts/outcome/clock — qm_m5's
        # nine distinct stamp_proceeding candidates collapsed
        # to one and the ledger undercounted the journal by
        # eight.  The candidate's own economics are part of
        # the identity: an exact re-emit (same direction/
        # entry/stop/index, respelled keys folded) still
        # counts once, distinct candidates count each.
        _cand = rec.get("candidate")
        _cand_key = None
        if isinstance(_cand, dict):
            _econ = []
            for _k, _v in dict.items(_cand):
                _fk = _fold_label(_k) if isinstance(
                    _k, str) else None
                if _fk in ("direction", "entry", "stop",
                           "index") and isinstance(
                               _v, (int, float, str)) \
                        and not isinstance(_v, bool):
                    _econ.append((_fk, repr(_v)))
                elif _fk == "targets" and isinstance(
                        _v, (list, tuple)):
                    _econ.append((_fk, repr(tuple(
                        repr(x) for x in _v[:8]))))
            _cand_key = tuple(sorted(_econ)) or ("cand",)
        elif _cand is not None:
            _cand_key = ("junk", repr(_cand)[:128])
        _identity = (name, "run_ts", _plain(rec.get("run_id")),
                     _plain(rec.get("ts")),
                     _plain(rec.get("outcome")),
                     _plain(rec.get("evaluation_clock")),
                     _cand_key)
    if _identity is not None:
        _seen = dict.get(state, "_seen_evaluations")
        if not isinstance(_seen, set):
            _seen = set()
            dict.__setitem__(state, "_seen_evaluations",
                             _seen)
        if _identity in _seen:
            # Dressed duplicate (journal14b): dissent in
            # the second copy demotes the booked bucket —
            # counted once, never ordered clean.
            _prev = dict.get(state, "_seen_buckets")
            _prev = _prev.get(_identity) \
                if isinstance(_prev, dict) else None
            if _prev and _prev[1] not in (
                    "refused", "unresolved"):
                _dec_dup = terminal_decision(
                    rec.get("decision")) or {}
                _extra_dup = {
                    k: v for k, v in rec.items()
                    if k not in (
                        "type", "playbook", "outcome",
                        "evaluation_clock", "ts",
                        "timestamp", "alert_id",
                        "evaluation_id", "event_id",
                        "run_id", "kind", "trigger_stage",
                        "intended_tf", "actual_input_tf",
                        "decision", "reason_code",
                        "evaluation_source", "source",
                        "mode", "population",
                        "environment", "origin", "commit",
                        "config_fingerprint", "last_bar_ts",
                        "data_freshness_s")}
                if decision_bucket(_dec_dup) in (
                        "refused", "unresolved") or (
                        _extra_dup and _refusal_beside_fill(
                            _extra_dup)):
                    _slot_dup = dict.get(
                        by_playbook, _prev[0])
                    if isinstance(_slot_dup, dict):
                        _term = _slot_dup["terminal"]
                        if _term.get(_prev[1], 0) > 0:
                            _term[_prev[1]] -= 1
                            _term["unresolved"] = \
                                _term.get(
                                    "unresolved", 0) + 1
                            _by_code = _slot_dup[
                                "terminal_by_code"]
                            _codes = _by_code.get(
                                _prev[1], {})
                            if _codes.get(_prev[2], 0) > 0:
                                _codes[_prev[2]] -= 1
                                if not _codes[_prev[2]]:
                                    del _codes[_prev[2]]
                            _unc = _by_code.setdefault(
                                "unresolved", {})
                            _unc[_prev[2]] = _unc.get(
                                _prev[2], 0) + 1
                            if _prev[3] and _slot_dup[
                                    "qualified"] > 0:
                                _slot_dup["qualified"] -= 1
                            if _prev[4] and _slot_dup[
                                    "reached_execution"] > 0:
                                _slot_dup[
                                    "reached_execution"] -= 1
                            if _prev[5]:
                                _orders = _slot_dup["orders"]
                                if _orders.get(
                                        _prev[5], 0) > 0:
                                    _orders[_prev[5]] -= 1
                                    if not _orders[_prev[5]]:
                                        del _orders[_prev[5]]
                            dict.get(
                                state, "_seen_buckets")[
                                _identity] = (
                                    _prev[0], "unresolved",
                                    _prev[2], False, False,
                                    None)
            return
        if len(_seen) < 1_000_000:
            _seen.add(_identity)
    slot = _repair_slot(dict.get(by_playbook, name))
    dict.__setitem__(by_playbook, name, slot)
    slot["evaluations"] += 1
    clock = _token(rec.get("evaluation_clock"), "?")
    slot["by_clock"][clock] = slot["by_clock"].get(clock, 0) + 1
    # An ambiguous outcome (stored twice, candidate vs not)
    # counts as a candidate that resolves to nothing: the
    # dissent survives as unresolved, never dropped, never
    # ordered (census7b).
    outcome_ambiguous = rec.get("outcome") is _AMBIGUOUS
    # Plural/synonym outcome dress (jrnl11b):
    # "candidates_emitted" is a candidate claim — counted
    # unresolved, never dropped, never ordered.  A pure
    # respelling of the exact token ("Candidate_Emitted",
    # " candidate_emitted ", census6b) is NOT a candidate at
    # all: exact labels mint, respelled labels are absent —
    # the fold stems the plural onto the same skeleton, so
    # the raw spelling is what separates the two.
    _outcome_fold = _fold_label(rec.get("outcome")) or ""
    _outcome_plain = _plain(rec.get("outcome"))
    outcome_dissent = not outcome_ambiguous and \
        _outcome_plain != "candidate_emitted" \
        and not (_outcome_plain is not None
                 and _outcome_plain.strip().casefold()
                 == "candidate_emitted") \
        and {"candidate", "emitted"} <= set(
            _outcome_fold.split("."))
    outcome = "candidate_emitted" if (
        outcome_ambiguous or outcome_dissent) \
        else _token(rec.get("outcome"), "?")
    # Foreign population / future stamp (jrnl11b): a
    # backtest/simulated candidate, or one stamped ahead
    # of now, never mints ordered/qualified in the live
    # funnel.  Warmup/replay census rows stay counted.
    _foreign_pop = False
    for _src_key in _SOURCE_KEYS:
        _src_fold = _fold_label(rec.get(_src_key)) or ""
        if set(_src_fold.split(".")) & _FOREIGN_POP_FOLDS:
            _foreign_pop = True
            break
    _future = False
    _ts_text = _plain(rec.get("ts")) or _plain(
        rec.get("timestamp"))
    if _ts_text:
        _parsed = _ts_parse_cached(_ts_text) \
            if len(_ts_text) <= 64 else None
        if len(_ts_text) > 64:
            try:
                _parsed = datetime.fromisoformat(
                    _ts_text.replace("Z", "+00:00"))
            except ValueError:
                _parsed = None
        if _parsed is not None:
            if _parsed.tzinfo is None:
                _parsed = _parsed.replace(
                    tzinfo=timezone.utc)
            _future = _parsed > datetime.now(
                timezone.utc) + timedelta(minutes=5)
    # Record-level dissent (jrnl12b): a phrase/affix/
    # container claim beside the decision (note="order
    # was not filled" at record level) minted ordered —
    # only the decision block was scanned.  Honest record
    # identity/clock/candidate-economics keys stand.
    _extra = {k: v for k, v in rec.items() if k not in (
        "type", "playbook", "outcome", "evaluation_clock",
        "ts", "timestamp", "alert_id", "evaluation_id",
        "event_id", "run_id", "kind", "trigger_stage",
        "intended_tf", "actual_input_tf", "decision",
        "reason_code", "evaluation_source", "source",
        "mode", "population", "environment", "origin",
        "commit", "config_fingerprint", "last_bar_ts",
        "data_freshness_s")}
    _record_dissent = bool(_extra) and \
        _refusal_beside_fill(_extra)
    _dissent = outcome_dissent or _foreign_pop or _future \
        or _record_dissent
    slot["outcomes"][outcome] = \
        slot["outcomes"].get(outcome, 0) + 1
    intended = _plain(rec.get("intended_tf"))
    actual = _plain(rec.get("actual_input_tf"))
    if intended and actual and intended != actual:
        dict.__setitem__(
            state, "frame_mismatches",
            dict.get(state, "frame_mismatches") + 1)
    if outcome == "candidate_emitted":
        slot["candidates"] += 1
        dec = terminal_decision(rec.get("decision")) or {}
        bucket = decision_bucket(dec)
        if outcome_ambiguous or (
                _dissent and bucket != "refused"):
            # Dissent demotes a mint (ordered/shelf/
            # ineligible/no_order -> unresolved), never
            # erases a refusal (battery80 slice C): the
            # honest friction-refused record carries
            # assessment.verdict="rejected" AGREEING with
            # its terminal refusal, and the blanket
            # override bucketed it unresolved with its
            # risk.friction code lost from
            # refusals_by_code.  Refusal is terminal
            # (decision_bucket); an ambiguous outcome
            # still resolves to nothing.
            bucket = "unresolved"
        slot["terminal"][bucket] += 1
        code = _code(dec.get("reason_code")) \
            or _code(rec.get("reason_code")) \
            or "no_code_recorded"
        by_code = slot["terminal_by_code"].setdefault(bucket, {})
        by_code[code] = by_code.get(code, 0) + 1
        av = _snap(dec.get("analytical_verdict"))
        _qualified14 = _plain(
            av.get("verdict")) == "qualified" \
            and not _dissent
        if _qualified14:
            slot["qualified"] += 1
        if bucket == "refused" and code != "no_code_recorded":
            slot["refusals_by_code"][code] = \
                slot["refusals_by_code"].get(code, 0) + 1
            mapped = _CODE_TO_CATEGORY.get(code)
            claimed = _exact_int(dec.get("reason_category"),
                                 1, 9)
            if code == "judgment.abstain" \
                    and claimed is not None:
                cat = claimed
            elif mapped is not None:
                cat = mapped
            else:
                cat = claimed
            if cat is not None:
                slot["refusals_by_category"][cat] = \
                    slot["refusals_by_category"].get(cat, 0) + 1
        _reached14 = dec.get(
            "execution_eligible") is True \
            and not _dissent \
            and bucket not in ("shelf", "ineligible")
        if _reached14:
            slot["reached_execution"] += 1
        ores = _token(dec.get("order_result"))
        # A fill label on a non-ordered terminal is a
        # contradiction, not an order (census8b): the
        # orders map must not resurrect a refused fill.
        _order14 = ores if ores is not None \
            and not _dissent and not (
                ores in ORDERED_RESULTS
                and bucket != "ordered") else None
        if _order14 is not None:
            slot["orders"][_order14] = \
                slot["orders"].get(_order14, 0) + 1
        if _identity is not None:
            _buckets14 = dict.get(state, "_seen_buckets")
            if not isinstance(_buckets14, dict):
                _buckets14 = {}
                dict.__setitem__(
                    state, "_seen_buckets", _buckets14)
            if len(_buckets14) < 1_000_000:
                _buckets14[_identity] = (
                    name, bucket, code, _qualified14,
                    _reached14, _order14)


def summarize_evaluations(records: list[dict],
                          registered_names=()) -> dict:
    """Aggregate funnel records into per-playbook funnel counts.

    Returns::

        {"by_playbook": {name: {
            "evaluations": n,                # playbook_eval records
            "by_clock": {clock: n},
            "outcomes": {outcome: n},
            "candidates": n,                 # candidate_emitted
            "refusals_by_code": {code: n},   # decision reason codes
            "terminal_by_code": {bucket: {code: n}},
                        # EVERY terminal bucket's reason codes —
                        # Runtime Truth item 2: ineligible /
                        # no-order / unresolved candidates carry
                        # their codes too, so no candidate class
                        # is a bare count with its reasons nowhere
            "qualified": n,   # candidates whose ANALYTICAL verdict
                        # was "qualified" (strategy layer) —
                        # readable separately from the terminal
                        # bucket, per the two-layer verdict law
            "reached_execution": n,          # execution_eligible
            "orders": {order_result: n}}},
         "not_called": [names with ZERO evaluations — synthesized
                        here, so "never called" is a reported fact,
                        not an absence],
         "frame_mismatches": n,   # intended_tf != actual_input_tf
         "trigger_events": {stage: n}}

    Counts reconcile by construction: for every playbook,
    evaluations == sum(outcomes.values()) and
    candidates == sum(terminal.values()) ==
    sum over buckets of sum(terminal_by_code[bucket].values()).
    """
    by_playbook: dict[str, dict] = {}
    state: dict = {"frame_mismatches": 0, "trigger_events": {}}
    for rec in _stream_rows(records):
        funnel_fold_record(by_playbook, state, rec)
    not_called: list[str] = []
    seen: set[str] = set()
    for raw in _rows(registered_names):
        name = _token(raw)
        if name is None or name in seen:
            continue
        seen.add(name)
        if name not in by_playbook:
            not_called.append(name)
    totals = {"candidates": 0, "qualified": 0,
              "terminal": {"ordered": 0, "refused": 0,
                           "ineligible": 0, "no_order": 0,
                           "unresolved": 0, "shelf": 0},
              "terminal_by_code": {}}
    for slot in by_playbook.values():
        totals["candidates"] += slot["candidates"]
        totals["qualified"] += slot["qualified"]
        for bucket, n in slot["terminal"].items():
            totals["terminal"][bucket] += n
        for bucket, codes in slot["terminal_by_code"].items():
            agg = totals["terminal_by_code"].setdefault(bucket, {})
            for code, n in codes.items():
                agg[code] = agg.get(code, 0) + n
    return {"by_playbook": by_playbook,
            "not_called": not_called,
            "frame_mismatches": state["frame_mismatches"],
            "trigger_events": state["trigger_events"],
            "totals": totals}


# Canonical vocabulary/threshold snapshot (jrnl12b) for
# _restore_canonical: captured once at import.  The
# validated-route cache is runtime state, not vocabulary.
_CANONICAL_GLOBALS = {
    _name: (dict(_value) if type(_value) is dict else _value)
    for _name, _value in list(globals().items())
    if (_name.isupper() or _name.startswith("_")
            # journal14b: module attributes and
            # imported callables are canonical too
            # (reporting.re / summary phrase_dissent
            # rebinding poisoned the next render).
            or type(_value).__name__ == "module"
            or getattr(_value, "__module__", None)
            not in (None, __name__))
    and (type(_value) in (str, int, float, bool, tuple,
                         frozenset, re.Pattern, dict)
         # jrnl13b: the redactor/formatter functions
         # themselves are canonical — a callback
         # rebinding _redact_secrets to identity leaked
         # every later recap/export.
         or callable(_value)
         or type(_value).__name__ == "module")
    and _name != "_VALIDATED_ROUTE_KEYS"
    and not _name.startswith("__")}
# perf22b: (canonical dict, names, values) for the C-level
# clean check in _restore_canonical; runtime state, not
# vocabulary, captured after the snapshot above.
_CANONICAL_ITEMS = (_CANONICAL_GLOBALS,
                    tuple(_CANONICAL_GLOBALS),
                    tuple(_CANONICAL_GLOBALS.values()))
_register14_modules()
