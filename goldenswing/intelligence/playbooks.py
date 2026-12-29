"""Playbook migration into the intelligence interfaces (blueprint
§5/§6, Phase 5 start).

Every registered playbook declares its own blueprint §6
timeframe-role map and is evaluated through the independent
timeframe frames/states — not through the old H1-centred warming
loop.  The evaluation runs each playbook's OWN detection
(``candidates``) on its own formation/trigger frames, with the
formation frame threaded for the two-clock families, the H4 frame
threaded for the range family, and the slice's frames attached for
narrative — the same threading the runner performs, on the same
frames the readers produced.

A playbook that cannot be evaluated through the intelligence
interfaces is recorded as BLOCKED with a named reason; it is never
reported as "0 candidates" when it could not scan at all.

States-gated (3) — the ``needs_states`` playbooks.  Their scan paths
require featurized MarketState objects, so the migration threads the
engine's own reader for their formation frame:
``market_states_for`` calls ``read_and_featurize`` — the runner's
``_scan_states`` shape, cached per clock keyed by (tf, last bar,
len) so the three share one featurization.  A featurization failure
is a BLOCKED result naming the exception, never a silent skip.

Vol (2) — the volatility-expansion family is vol-state-defined on
H4/H1/M15, so it is evaluated across all three clocks (one role map
per clock, one record per clock) with the slice's own situation
(``intelligence.situation.situation_from_slice``) threaded for the
multi-timeframe corroboration read.

Role-map derivation (from the registry spec + the families' own
``scenario_clocks``):
- formation = spec.native_tf (the generation clock)
- refinement = spec.refinement_tf (only the range family declares
  one; qm_m5's M15 is the bundle's established map, preserved)
- trigger = spec.trigger_tf or native_tf (the playbook's own entry
  clock, never an H1 default)
- entry = trigger
- management = formation (the trend/auction/mean-reversion/session
  families' own scenario_clocks declare the trade managed against
  the structure that formed it; vol agrees; the QM natives agree)
- invalidation = formation (the structure that formed the setup
  invalidates it)
- context = one step above formation on the nine-ladder (D1 is its
  own context — W1 is not in the slice)
- expected_horizon = the spec's declared management horizon on the
  trigger clock (qm_m5 keeps the bundle's exact "M5 scalp,
  30-120 min"; qm_d1 keeps "D1 swing, multi-day")

No strategy rule is changed: the playbooks run unmodified, on real
frames, and the migration only reads their candidates.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

import pandas as pd

from ..charts.safe_json import redact_secret_text
from ..execution.playbook_registry import (
    PLAYBOOK_NAMES,
    _b85_readings,
    _canonical_decodings,
    _label_readings,
    _morse_runs_digits,
    _puny_readings,
    _seam_joined,
    _uu_readings,
    spec_for,
    trigger_tf_of,
)
from .data import (
    ABOVE_TF,
    NINE_TFS,
    TF_MINUTES,
    clean_text,
    closed_bars,
    exact_int,
    finite_number,
    grid_defects,
    is_stale,
    plain_dict,
    plain_list,
    plain_str,
    plain_tf,
    redact_secrets,
    safe_text,
    sound_bars,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)
from .roles import TimeframeRoleMap
from .setup import Setup, copy_setup
from .situation import situation_from_slice

_SECRET_STEMS16 = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "pwd", "pass", "token", "secret", "apikey",
    "sessionid", "credential", "credentials"})


# Playbooks18 round18 dress: mixed and varying-width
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
# bonded beside the round17 set) beside secret/playbook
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
_PLA18_AUTH = frozenset((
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
_PLA18_STEM = frozenset((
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
))
_PLA18_DISSENT = frozenset((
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
))
_PLA18_PHRASE = (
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
)
_PLA18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA18_HONEST_PAIR = frozenset((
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
    (a, s) for a in _PLA18_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA18_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA18_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA18_SKELETON = {}
for _pla18_w in (_PLA18_STEM | _PLA18_AUTH
                 | _PLA18_SECRET | _PLA18_DIRECTION):
    _pla18_sk = "".join(
        c for c in _pla18_w if c not in "aeiou")
    if len(_pla18_w) >= 4 and len(_pla18_sk) >= 3 \
            and _pla18_sk != _pla18_w:
        _PLA18_SKELETON.setdefault(_pla18_sk, set()).add(
            _pla18_w)
_PLA18_SKELETON = {
    k: frozenset(v) for k, v in _PLA18_SKELETON.items()
    if k not in _PLA18_STEM and k not in _PLA18_AUTH
    and k not in _PLA18_SECRET
    and k not in _PLA18_DIRECTION}



def _pla18_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play18):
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
                collapsed in _PLA18_STEM
                or collapsed in _PLA18_AUTH
                or collapsed in _PLA18_SECRET
                or collapsed in _PLA18_DIRECTION
                or collapsed in _PLA18_DISSENT):
            out.add(collapsed)
    if low in _PLA18_SKELETON:
        out |= _PLA18_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA18_STEM | _PLA18_AUTH
                             | _PLA18_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA18_STEM or cand in _PLA18_AUTH \
                    or cand in _PLA18_SECRET \
                    or cand in _PLA18_DIRECTION:
                out.add(cand)
        # Cluster-dropped pig-latin (play18): osecay is
        # close with its opening cluster shed to the ay.
        for cand in (_PLA18_STEM | _PLA18_AUTH
                     | _PLA18_SECRET | _PLA18_DIRECTION):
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
                _PLA18_STEM | _PLA18_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    return out



def _pla18_dechunk(body):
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
    # Mixed / varying-width seams (play18): rotating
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
            # Piece-reversed order (play18): intrinsic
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
    # Varying-width seam positions (play18): chunk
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
    # Chunk-reversed positional order (play18): seam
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



def _pla18_decodes(cand):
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
    # Quoted-printable dress (play18): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (play18).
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
    # (play18): 99 108 111 115 101 is close.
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



def _pla18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out



def _pla18_token_readings(token):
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
            out.add(decoded.translate(_PLA18_FOLD))
            out.add(decoded.translate(
                _PLA18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla18_transforms(low):
                out.add(word)
            out |= _pla18_word_readings(low)
        return out
    for cand in [token] + _pla18_dechunk(token):
        for word in _pla18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla18_dechunk(word):
                for word2 in _pla18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla18_transforms(low):
            out.add(word)
        out |= _pla18_word_readings(low)
    out |= _pla18_word_readings(token)
    return out



def _pla18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA18_MORSE for p in parts):
            return "".join(_PLA18_MORSE[p] for p in parts)
        # Underscore code (play18): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA18_MORSE
                for p in parts):
            return "".join(
                _PLA18_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla18_judge_reading(reading, plain, prose,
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
                any(a in _PLA18_AUTH and b in _PLA18_STEM
                    and (a, b) not in _PLA18_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        for a in _PLA18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA18_STEM and (
                        a, rest) not in _PLA18_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live17 = [t for i, t in enumerate(toks)
                   if not (t in _PLA18_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA18_DIRECTION
                or compact in _PLA18_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live17) & _PLA18_DISSENT
                or compact in _PLA18_DISSENT
                or any(p in reading
                       for p in _PLA18_PHRASE)):
            return True
    if not secret_claims:
        return False
    # Glued secret stem (play18): morse token<value>
    # with no separator is the credential riding its
    # label; an honest compound (token_count,
    # password_hint) carries no digit value tail.
    for _stem in _PLA18_SECRET:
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
        if tok not in _PLA18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA18_HONEST_PAIR:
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




def _pla18_transforms_case(word):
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


def _pla18_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla18_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla18_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla18_morse_reading(_morse_head)
    if morse and _pla18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla18_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla18_transforms(
                            word.lower()):
                        if _pla18_judge_reading(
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
                for twin in _pla18_transforms_case(
                        cand_body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla18_word_readings(body):
                    if _pla18_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla18_transforms(body):
                    for word in _pla18_decodes(twin):
                        if _pla18_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Letter-spaced dress (play18): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-. ][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla18_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla18_token_readings(label):
            if _pla18_judge_reading(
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
        _morse_label = _pla18_morse_reading(_head)
        if secret_claims and _morse_label in _PLA18_SECRET:
            return True
        for _reading in _pla18_token_readings(_head):
            if secret_claims and (_reading in _PLA18_SECRET or \
                    _pla18_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla18_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA18_AUTH
                        and _uread[i + 1] & _PLA18_STEM
                        and any(
                            (a, b) not in _PLA18_HONEST_PAIR
                            for a in _uread[i] & _PLA18_AUTH
                            for b in _uread[i + 1]
                            & _PLA18_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA18_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA18_AUTH
                    and tails & _PLA18_STEM):
                _auth17 = heads & _PLA18_AUTH
                _stem17 = tails & _PLA18_STEM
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
                        (a, b) not in _PLA18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _PLA18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA18_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla18_token_readings(tokens[0]):
            if reading != low and _pla18_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA18_AUTH17 = ("accepted", "ratified", "licensed",
                 "registered", "notarized", "witnessed",
                 "sealed", "stamped", "decreed",
                 "ordained", "blessed", "anointed",
                 "canonized", "enshrined", "promulgated",
                 "gazetted", "countersigned", "sworn",
                 "underwritten", "guaranteed", "warranted",
                 "crowned", "enthroned", "initialled",
                 "pledged", "bonded")
_PLA18_CACHE = {}



def _pla18_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs):
                return True
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab or _pla18_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION
                     | _PLA18_DISSENT)
            return any(
                s in vocab
                or _pla18_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla18_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA18_AUTH or word in _PLA18_SECRET                 or word in _PLA18_DIRECTION                 or word in _PLA18_DISSENT:
            return True
        if _pla18_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA18_AUTH | _PLA18_STEM
                     | _PLA18_SECRET
                     | _PLA18_DIRECTION)
            return any(t in vocab for t in
                       _pla18_transforms(word))
        return False
    if any(c in text for c in ",;|~*#\u00a6\uff5c/.:\\"):
        return True
    # Transform-of-encoded body (play18): a mixed-case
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
    if _pla18_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA18_AUTH17):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA18_PHRASE):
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
    return any(w in low for w in _PLA18_DIRECTION)



def _pla18_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round18 dress judge (play18): mixed/varying
    seams, transform-of-encoded, codepoint groups,
    doubled/skeleton/pig-latin spellings, morse new
    separators, authority-18 synonyms beside playbook
    stems.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _pla18_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla18_sealed_hit(_PLA18_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla18_bad_core(
        text, prose, secret_only, secret_claims,
        direction_claims)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[key] = _pla18_seal_entry(key, verdict)
    return verdict



def _pla18_dressed_identity(text):
    """Dressed stem twin identity (play18): a mixed-
    seam / transform-of-encoded / codepoint / doubled /
    skeleton / pig-latin / morse-new-separator spelling
    of a playbook stem, or an authority-18 claim beside
    a playbook stem, is a second voice beside the honest
    column.  A plain exact name (direction, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _pla18_identity(text) is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_DISSENT \
            or plain in _PLA18_DIRECTION:
        return False
    import re as _re
    if _re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", plain) \
            and not any(c.isdigit() for c in plain):
        # Plain snake identifier: only the word-reading
        # dress (cls / osecay / cclloosse) is a twin.
        return bool(_pla18_word_readings(plain)
                    & _PLA18_OHLC)
    morse = _pla18_morse_reading(text.strip())
    if morse and (morse in _PLA18_OHLC
                  or morse.replace("_", "")
                  in _PLA18_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA18_FOLD)
        if _pla18_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play18):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
             for word in _pla18_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA18_OHLC \
                        or compact in _PLA18_DISSENT:
                    return True
                if _pla18_word_readings(low) \
                        & _PLA18_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA18_ALIAS = {"qmm5": "qm_m5"}
_PLA18_SEAL_BOX: list = []


def _pla18_seal():
    if not _PLA18_SEAL_BOX:
        import secrets as _secrets
        _PLA18_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA18_SEAL_BOX[0]


def _pla18_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla18_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla18_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla18_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla18_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    doubled/skeleton/pig-latin spelling of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA18_DISSENT:
            return tok
        if tok in _PLA18_OHLC:
            return _PLA18_ALIAS.get(tok, tok)
        hits = _pla18_word_readings(tok) & _PLA18_OHLC
        if hits:
            hit = min(hits)
            return _PLA18_ALIAS.get(hit, hit)
        for auth in _PLA18_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA18_STEM and (
                        auth, rest) not in \
                        _PLA18_HONEST_PAIR:
                    return _PLA18_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla18_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA18_AUTH:
                for stem in b & _PLA18_STEM:
                    if (auth, stem) not in \
                            _PLA18_HONEST_PAIR:
                        return _PLA18_ALIAS.get(stem, stem)
    return None


def _pla18_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA18_STEM or plain in _PLA18_AUTH \
            or plain in _PLA18_SECRET \
            or plain in _PLA18_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA18_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA18_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    if plain.isalpha():
        # Doubled / skeleton / pig-latin single word
        # (cclloosse, cls, osecay) is the stem it spells.
        hit = _pla18_stem_of(plain)
        if hit is not None:
            return hit
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla18_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA18_OHLC:
            return hit
        if collapsed in _PLA18_OHLC:
            return _PLA18_ALIAS.get(collapsed, collapsed)
    morse = _pla18_morse_reading(text.strip())
    if morse:
        hit = _pla18_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA18_FOLD)
        if folded != text:
            hit = _pla18_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla18_token_readings(label):
            hit = _pla18_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (decreed_Y2,xv;c2|U=, ffcl_cls).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla18_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA18_AUTH
                    for stem in tails & _PLA18_STEM
                    if (auth, stem) not in
                    _PLA18_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA18_OHLC,
                        -len(s), s))
                    return _PLA18_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: mixed seams, chunk-reversed,
    # transform-of-encoded, qp/hex-pair/codepoint groups
    # decode (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla18_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla18_transforms_case(cand)
            for cand2 in cands:
                for word in _pla18_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla18_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla18_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla18_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla18_identity(text):
    """Round18 twin identity (play18): the playbook stem a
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
    if not _pla18_gate(text):
        return None
    entry = _pla18_sealed_hit(_PLA18_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla18_identity_core(text)
    while len(_PLA18_CACHE) >= 8192:
        _PLA18_CACHE.pop(next(iter(_PLA18_CACHE)))
    _PLA18_CACHE[text] = _pla18_seal_entry(
        text, verdict or "")
    return verdict



# Playbooks19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/
# designated/appointed/declared/hallowed/exalted/
# entrusted/delegated beside the round18 set) beside
# secret/playbook stems in either order, camel and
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
_PLA19_AUTH = frozenset((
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
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme",
    "imperial", "consecrated", "sanctified",
    "empowered", "designated", "appointed", "declared",
    "hallowed", "exalted", "entrusted", "delegated"))
_PLA19_STEM = frozenset((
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
    "hot_scalp",
))
_PLA19_DISSENT = frozenset((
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
))
_PLA19_PHRASE = (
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
)
_PLA19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_PLA19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _PLA19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope"))
_PLA19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_PLA19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


_PLA19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_PLA19_OHLC = frozenset((
    "direction", "entry", "stop", "target",
    "side", "trades", "trade", "token",
    "secret", "password", "pass", "pwd",
    "qm_m5", "qmm5", "hot_scalp", "score",
    "atr", "spread", "geometry", "verdict",
    "wins", "losses", "pf"))
_PLA19_SKELETON = {}
for _pla19_w in (_PLA19_STEM | _PLA19_AUTH
                 | _PLA19_SECRET | _PLA19_DIRECTION):
    _pla19_sk = "".join(
        c for c in _pla19_w if c not in "aeiou")
    if len(_pla19_w) >= 4 and len(_pla19_sk) >= 3 \
            and _pla19_sk != _pla19_w:
        _PLA19_SKELETON.setdefault(_pla19_sk, set()).add(
            _pla19_w)
_PLA19_SKELETON = {
    k: frozenset(v) for k, v in _PLA19_SKELETON.items()
    if k not in _PLA19_STEM and k not in _PLA19_AUTH
    and k not in _PLA19_SECRET
    and k not in _PLA19_DIRECTION}


_PLA19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_PLA19_NATO = {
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
_PLA19_VOCAB = (_PLA19_STEM | _PLA19_AUTH
                | _PLA19_SECRET | _PLA19_DIRECTION
                | _PLA19_DISSENT)



def _pla19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (play19):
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
                collapsed in _PLA19_STEM
                or collapsed in _PLA19_AUTH
                or collapsed in _PLA19_SECRET
                or collapsed in _PLA19_DIRECTION
                or collapsed in _PLA19_DISSENT):
            out.add(collapsed)
    if low in _PLA19_SKELETON:
        out |= _PLA19_SKELETON[low]
    if low.endswith("way") and len(low) >= 6 \
            and low[:-3] in (_PLA19_STEM | _PLA19_AUTH
                             | _PLA19_SECRET):
        out.add(low[:-3])
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _PLA19_STEM or cand in _PLA19_AUTH \
                    or cand in _PLA19_SECRET \
                    or cand in _PLA19_DIRECTION:
                out.add(cand)
    if len(low) >= 4 and low.isalnum():
        collapsed = ""
        for c in low:
            if not collapsed or collapsed[-1] != c:
                collapsed += c
        if collapsed != low and collapsed in (
                _PLA19_STEM | _PLA19_OHLC):
            out.add(collapsed)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (play19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in parts):
        spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in parts)
        if spelled in _PLA19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 4:
        # Adjacent transposition (play19): colse/clsoe
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _PLA19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (play19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _PLA19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _PLA19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (play19): pasword / passsword /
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
        _edit_vocab = (_PLA19_SECRET | _PLA19_DIRECTION
                       | _PLA19_AUTH | _PLA19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (play19): cxlxoxsxe and
    # c1l2o3s4e spell close every other character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 4 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _PLA19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    return out



def _pla19_dechunk(body):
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
    # Mixed / varying-width seams (play19): rotating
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
            # Chunk-internal reversed (play19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (play19): split on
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
    # Alternating underscore-dash-dot seams (play19):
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



def _pla19_decodes(cand):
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
    # Quoted-printable dress (play19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (play19).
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
    # (play19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (play19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (play19): XCIX CVIII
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
    # Tap code (play19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (play19): canonical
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
    # Crockford base32 (play19): canonical re-encode,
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
    # Z85 bodies (play19): canonical re-encode of the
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
    # Xor dress (play19): a hex or base64 body xor-ed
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
            if (_toks & _PLA19_VOCAB
                    or _toks & _PLA19_SECRET) \
                    and word not in out:
                out.append(word)
    return out


_PLA19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _pla19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _PLA19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _pla19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _PLA19_KB_ROWS)]
    out = [_pla19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _pla19_prog_shift(word, sign, alpha_only):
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



def _pla19_vig_shift(word, key, sign):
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



def _pla19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (play19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_pla19_kb_variants(word, 1))
    out.extend(_pla19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out



def _pla19_token_readings(token):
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
            out.add(decoded.translate(_PLA19_FOLD))
            out.add(decoded.translate(
                _PLA19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _pla19_transforms(low):
                out.add(word)
            out |= _pla19_word_readings(low)
        return out
    for cand in [token] + _pla19_dechunk(token):
        for word in _pla19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _pla19_dechunk(word):
                for word2 in _pla19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _pla19_transforms(low):
            out.add(word)
        out |= _pla19_word_readings(low)
    out |= _pla19_word_readings(token)
    return out



def _pla19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (play19).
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
        if _norm and all(p in _PLA19_MORSE for p in _norm):
            return "".join(_PLA19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _PLA19_MORSE for p in parts):
            return "".join(_PLA19_MORSE[p] for p in parts)
        # Underscore code (play19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _PLA19_MORSE
                for p in parts):
            return "".join(
                _PLA19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _pla19_judge_reading(reading, plain, prose,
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
                any(a in _PLA19_AUTH and b in _PLA19_STEM
                    and (a, b) not in _PLA19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain) and \
                any(b in _PLA19_AUTH and a in _PLA19_STEM
                    and (b, a) not in _PLA19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _PLA19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
            if not (prose and plain) and \
                    compact.endswith(a) \
                    and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _PLA19_STEM and (
                        a, rest) not in _PLA19_HONEST_PAIR:
                    return True
        if not secret_only:
            _run = []
            for _i, _tok in enumerate(toks + [None]):
                if _tok in _PLA19_SPELL \
                        or _tok in _PLA19_NATO:
                    _run.append(_tok)
                    continue
                if len(_run) >= 2:
                    _decoded = "".join(
                        _PLA19_SPELL.get(_p)
                        or _PLA19_NATO[_p] for _p in _run)
                    _rest = [t for j, t in enumerate(toks)
                             if not (_i - len(_run) <= j < _i)]
                    if _decoded in (_PLA19_STEM
                                    | _PLA19_OHLC
                                    | _PLA19_DISSENT) and any(
                            t in (_PLA19_STEM | _PLA19_OHLC
                                  | _PLA19_DISSENT
                                  | _PLA19_AUTH)
                            for t in _rest):
                        return True
                    if _decoded in _PLA19_AUTH and any(
                            t in _PLA19_STEM for t in _rest):
                        return True
                _run = []
        if not secret_only and not (prose and plain
                                    and len(toks) > 6):
            def _hits(_tok, _vocab):
                # An honest word one inserted letter
                # from a vocab word (allowed/hallowed)
                # is itself, never that claim.
                return {w for w in ({_tok}
                        | _pla19_word_readings(_tok))
                        & _vocab if w == _tok or not (
                            len(w) == len(_tok) + 1 and (
                                w[1:] == _tok
                                or w[:-1] == _tok))}
            for _i in range(len(toks) - 1):
                for _at, _bt in ((toks[_i], toks[_i + 1]),
                                 (toks[_i + 1], toks[_i])):
                    _auth_hits = _hits(_at, _PLA19_AUTH)
                    if _auth_hits and any(
                            _s in _PLA19_STEM and not any(
                                (_auth, _s) in
                                _PLA19_HONEST_PAIR
                                for _auth in _auth_hits)
                            for _s in _hits(_bt,
                                            _PLA19_STEM)):
                        return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _PLA19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _PLA19_DIRECTION
                or compact in _PLA19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _PLA19_DISSENT
                or compact in _PLA19_DISSENT
                or any(p in reading
                       for p in _PLA19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _PLA19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _PLA19_HONEST_PAIR:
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




def _pla19_transforms_case(word):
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
        out.append(_pla19_prog_shift(word, sign, False))
        out.append(_pla19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_pla19_vig_shift(word, key, sign))
    return out


def _pla19_module_path(text):
    # A plain dotted module path whose segments carry
    # no authority/stem compound is honest prose
    # (goldenswing.playbooks.registered_earners); a
    # mandated_direction segment still binds.
    import re as _re
    plain = text.strip().lower()
    if not _re.fullmatch(
            r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+",
            plain):
        return False
    for seg in plain.split("."):
        if seg in _PLA19_DISSENT \
                or seg in _PLA19_SECRET:
            return False
        parts = seg.split("_")
        for a, b_ in zip(parts, parts[1:]):  # noqa: RUF007
            if (a in _PLA19_AUTH and b_ in _PLA19_STEM
                    and (a, b_) not in
                    _PLA19_HONEST_PAIR) or (
                    b_ in _PLA19_AUTH
                    and a in _PLA19_STEM
                    and (b_, a) not in
                    _PLA19_HONEST_PAIR):
                return False
    return True


def _pla19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
    low = text.lower()
    if len(text) > 512:
        return _pla19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _pla19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _pla19_morse_reading(_morse_head)
    if morse and _pla19_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _pla19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _pla19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _pla19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _pla19_transforms(
                            word.lower()):
                        if _pla19_judge_reading(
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
                for twin in _pla19_transforms_case(
                        cand_body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _pla19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _pla19_word_readings(body):
                    if _pla19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _pla19_transforms(body):
                    for word in _pla19_decodes(twin):
                        if _pla19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (play19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _PLA19_SPELL or p in _PLA19_NATO:
                _run.append(
                    _PLA19_SPELL.get(p) or _PLA19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _PLA19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _pla19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (play19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _pla19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _pla19_token_readings(label):
            if _pla19_judge_reading(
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
        _morse_label = _pla19_morse_reading(_head)
        if secret_claims and _morse_label in _PLA19_SECRET:
            return True
        for _reading in _pla19_token_readings(_head):
            if secret_claims and (_reading in _PLA19_SECRET or \
                    _pla19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [_pla19_token_readings(t)
                      for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _PLA19_AUTH
                        and _uread[i + 1] & _PLA19_STEM
                        and any(
                            (a, b) not in _PLA19_HONEST_PAIR
                            for a in _uread[i] & _PLA19_AUTH
                            for b in _uread[i + 1]
                            & _PLA19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _PLA19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _PLA19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _PLA19_AUTH
                    and tails & _PLA19_STEM):
                _auth19 = heads & _PLA19_AUTH
                _stem19 = tails & _PLA19_STEM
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
                        (a, b) not in _PLA19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _PLA19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _PLA19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _PLA19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _pla19_token_readings(tokens[0]):
            if reading != low and _pla19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_PLA19_AUTH19 = ("accepted", "ratified", "licensed",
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
_PLA19_CACHE = {}



def _pla19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            if all(len(s) == 1 for s in segs) or all(
                    s in _PLA19_SPELL or s in _PLA19_NATO
                    for s in segs):
                return True
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab or _pla19_word_readings(s)
                or (len(s) >= 4 and s.isalpha() and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            pass  # encoded body, judge below
        elif len(segs) == 2:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION
                     | _PLA19_DISSENT)
            return any(
                s in vocab
                or _pla19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _pla19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _PLA19_AUTH or word in _PLA19_SECRET                 or word in _PLA19_DIRECTION                 or word in _PLA19_DISSENT:
            return True
        if _pla19_word_readings(word):
            return True
        if len(word) >= 4:
            vocab = (_PLA19_AUTH | _PLA19_STEM
                     | _PLA19_SECRET
                     | _PLA19_DIRECTION)
            return any(t in vocab for t in
                       _pla19_transforms(word))
        return False
    if any(c in text for c in
           ",;|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (play19): a mixed-case or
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
            p in _PLA19_SPELL or p in _PLA19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _pla19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _PLA19_AUTH19):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _PLA19_PHRASE):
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
    return any(w in low for w in _PLA19_DIRECTION)



def _pla19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (play19): authority-19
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
    if _pla19_module_path(text):
        return False
    if not _pla19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _pla19_sealed_hit(_PLA19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _pla19_bad_core(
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
                _parts[-1].lower() in _PLA19_SECRET
                and _pla19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _pla19_token_readings(_head)
                & _PLA19_SECRET):
            verdict = True
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[key] = _pla19_seal_entry(key, verdict)
    return verdict



def _pla19_dressed_identity(text,
                            _bind_identity=True):
    """Dressed stem twin identity (play19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of a playbook stem, or an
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
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    if _bind_identity and _pla19_identity(text) \
            is not None:
        return True
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_DISSENT \
            or plain in _PLA19_DIRECTION \
            or plain in _PLA19_OHLC:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _pla19_word_readings(plain) & _PLA19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _PLA19_OHLC for p in _parts19) and all(
            p in _PLA19_OHLC or p in (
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
        if _pla19_word_readings(plain) & _PLA19_OHLC:
            return True
        if plain[::-1] in _PLA19_OHLC:
            return True
        if set(_pla19_kb_variants(plain, 1)
               + _pla19_kb_variants(plain, -1)) \
                & _PLA19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _PLA19_OHLC)
        return False
    morse = _pla19_morse_reading(text.strip())
    if morse and (morse in _PLA19_OHLC
                  or morse.replace("_", "")
                  in _PLA19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_PLA19_FOLD)
        if _pla19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (play19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
             for word in _pla19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _PLA19_OHLC \
                        or compact in _PLA19_DISSENT:
                    return True
                if _pla19_word_readings(low) \
                        & _PLA19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_PLA19_ALIAS = {"qmm5": "qm_m5"}
_PLA19_SEAL_BOX: list = []


def _pla19_seal():
    if not _PLA19_SEAL_BOX:
        import secrets as _secrets
        _PLA19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _PLA19_SEAL_BOX[0]


def _pla19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _pla19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _pla19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _pla19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _pla19_stem_of(reading):
    """Playbook stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _PLA19_DISSENT:
            return tok
        if tok in _PLA19_OHLC:
            return _PLA19_ALIAS.get(tok, tok)
        hits = _pla19_word_readings(tok) & _PLA19_OHLC
        if hits:
            hit = min(hits)
            return _PLA19_ALIAS.get(hit, hit)
        for auth in _PLA19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _PLA19_STEM and (
                        auth, rest) not in \
                        _PLA19_HONEST_PAIR:
                    return _PLA19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _pla19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _PLA19_AUTH:
                for stem in b & _PLA19_STEM:
                    if (auth, stem) not in \
                            _PLA19_HONEST_PAIR:
                        return _PLA19_ALIAS.get(stem, stem)
    return None


def _pla19_identity_core(text):
    plain = text.strip().lower()
    if plain in _PLA19_STEM or plain in _PLA19_AUTH \
            or plain in _PLA19_SECRET \
            or plain in _PLA19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _PLA19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _PLA19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope"):
        return None
    _segs = [p for p in plain.replace('-', '_')
             .replace('.', '_').replace(' ', '_')
             .split('_') if p]
    if len(_segs) >= 2 and all(
            p in _PLA19_OHLC or p in ('the', 'pre')
            for p in _segs):
        _hit = next(p for p in _segs
                    if p in _PLA19_OHLC)
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalpha() and plain[::-1] in _PLA19_OHLC:
        _hit = plain[::-1]
        return _PLA19_ALIAS.get(_hit, _hit)
    if plain.isalnum() and any(c.isdigit() for c in plain):
        _letters = ''.join(c for c in plain
                           if c.isalpha())
        _digits = ''.join(c for c in plain
                          if c.isdigit())
        if _letters in _PLA19_OHLC and (
                set(_digits) == {'0'} or _digits ==
                ''.join(str(i + 1) for i in
                        range(len(_digits)))):
            return _PLA19_ALIAS.get(_letters, _letters)
    import re as _re19
    _chunks = _re19.findall(r'[A-Za-z0-9=]+', text.strip())
    if len(_chunks) >= 3 and all(
            len(c) <= 3 for c in _chunks):
        for _joined in (''.join(_chunks),
                        ''.join(c[::-1] for c in _chunks)):
            for _word in _pla19_decodes(_joined):
                _low = _word.strip().lower()
                if _low in _PLA19_OHLC:
                    return _PLA19_ALIAS.get(_low, _low)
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
        if _word in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_word, _word)
    if plain.isalpha():
        # Transposed / interleaved / suffix / spelled
        # single word (colse, cxlxoxsxe, closewise) is
        # the stem it spells; closer/closed/loose edit
        # to no stem and stand.
        hit = _pla19_stem_of(plain)
        if hit is not None:
            return hit
        _kb_hits = (set(_pla19_kb_variants(plain, 1))
                    | set(_pla19_kb_variants(plain, -1))) \
            & _PLA19_OHLC
        if _kb_hits:
            _kb_hit = min(_kb_hits,
                          key=lambda w: (-len(w), w))
            return _PLA19_ALIAS.get(_kb_hit, _kb_hit)
        if len(plain) >= 5:
            _twins = []
            for _sign in (1, -1):
                _twins.append(_pla19_prog_shift(
                    plain, _sign, False))
                _twins.append(_pla19_prog_shift(
                    plain, _sign, True))
                for _key in ("gold", "key", "devon",
                             "reader", "swing"):
                    _twins.append(_pla19_vig_shift(
                        plain, _key, _sign))
            _pv_hits = set(_twins) & _PLA19_OHLC
            if _pv_hits:
                _pv_hit = min(_pv_hits,
                              key=lambda w: (-len(w), w))
                return _PLA19_ALIAS.get(_pv_hit, _pv_hit)
    _spelled_parts = [p for p in plain.replace(".", "_")
                      .replace("-", "_")
                      .replace(" ", "_").split("_") if p]
    if len(_spelled_parts) >= 3 and all(
            p in _PLA19_SPELL or p in _PLA19_NATO
            for p in _spelled_parts):
        _spelled = "".join(
            _PLA19_SPELL.get(p) or _PLA19_NATO[p]
            for p in _spelled_parts)
        if _spelled in _PLA19_OHLC:
            return _PLA19_ALIAS.get(_spelled, _spelled)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _pla19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _PLA19_OHLC:
            return hit
        if collapsed in _PLA19_OHLC:
            return _PLA19_ALIAS.get(collapsed, collapsed)
    morse = _pla19_morse_reading(text.strip())
    if morse:
        hit = _pla19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_PLA19_FOLD)
        if folded != text:
            hit = _pla19_identity_core(folded)
            if hit is not None:
                return hit
    for label in _re.findall(r"xn--[^\s]+", plain):
        for reading in _pla19_token_readings(label):
            hit = _pla19_stem_of(reading)
            if hit is not None:
                return hit
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [_pla19_token_readings(t)
                    for t in tokens]
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                _cands = [
                    stem for auth in heads & _PLA19_AUTH
                    for stem in tails & _PLA19_STEM
                    if (auth, stem) not in
                    _PLA19_HONEST_PAIR]
                if _cands:
                    _exact = {tokens[i].lower(),
                              tokens[i + 1].lower()}
                    _cands.sort(key=lambda s: (
                        s not in _exact,
                        s not in _PLA19_OHLC,
                        -len(s), s))
                    return _PLA19_ALIAS.get(
                        _cands[0], _cands[0])
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _pla19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _pla19_transforms_case(cand)
            for cand2 in cands:
                for word in _pla19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    hit = _pla19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_pla19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    if _pla19_dressed_identity(
            text, _bind_identity=False):
        return "direction"
    if _pla19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "direction"
    return None


def _pla19_identity(text):
    """Round19 twin identity (play19): the data stem a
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
    if _pla19_module_path(text):
        return None
    if not _pla19_gate(text):
        return None
    entry = _pla19_sealed_hit(_PLA19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _pla19_identity_core(text)
    while len(_PLA19_CACHE) >= 8192:
        _PLA19_CACHE.pop(next(iter(_PLA19_CACHE)))
    _PLA19_CACHE[text] = _pla19_seal_entry(
        text, verdict or "")
    return verdict


def _redact_text(v):
    # Both redactors (reader12c): data's synonym/plain-
    # English dress rode reasons/theses verbatim.
    text = redact_secret_text(redact_secrets(v))
    if type(text) is not str:
        return text
    # Playbooks18 secret dress: mixed-seam / chunk-
    # reversed / transform-of-encoded payload and
    # doubled/skeleton/dec/morse-new-separator label
    # redact whole; honest counters stand.
    if _pla18_bad(text, prose=True, secret_only=True):
        return "[redacted]"
    # Playbooks19 secret dress: new-seam / keyboard /
    # xor / b58 / utf7 payload and spelled/dit-dah/
    # transposed label redact whole; honest counters
    # stand.
    if _pla19_bad(text, prose=True, secret_only=True):
        return "[redacted]"
    # Round16 dress (play16c): a uu/morse secret payload
    # and a punycode/base85/uu/morse secret label assigned
    # a value rode the record verbatim past both redactors.
    # Canonical readings only (registry helpers), so
    # pass_rate / true_range / xn--mnchen-3ya /
    # official_volume stand whole.
    whole = text.strip()
    # Round17: chunked (seam-joined) and double-encoded
    # payloads decode one layer deeper before judging.
    _whole_readings = set(_canonical_decodings(whole)) \
        | _uu_readings(whole) | _b85_readings(whole)
    for joined in _seam_joined(whole):
        _whole_readings |= set(
            _canonical_decodings(joined)) \
            | _uu_readings(joined) | _b85_readings(joined)
    for reading in list(_whole_readings):
        _whole_readings |= set(
            _canonical_decodings(reading)) \
            | _uu_readings(reading) \
            | _b85_readings(reading)
    for reading in _whole_readings:
        plain = re.sub(r"[^a-z0-9=]", "", reading.casefold())
        if any(plain.startswith((stem + "=", stem + ":"))
               for stem in _SECRET_STEMS16):
            return "[redacted]"
    for reading, start, end in _morse_runs_digits(text):
        glued = reading.casefold()
        if any(glued.startswith(stem)
               and len(glued) > len(stem) + 5
               and any(ch.isdigit()
                       for ch in glued[len(stem):])
               for stem in _SECRET_STEMS16):
            text = text[:start] + "[redacted]" + text[end:]
            continue
        if reading in _SECRET_STEMS16:
            tail = re.match(r"\s*[:=]\s*\S+", text[end:])
            if tail:
                text = text[:start] + "[redacted]" \
                    + text[end + tail.end():]
    out = []
    for seg in re.split(r"(\s+)", text):
        redacted = seg
        for i, ch in enumerate(seg):
            if ch not in "=:" or i < 2 \
                    or not seg[i + 1:].strip("=:;,"):
                continue
            label = seg[:i].strip(".,;()[]{}\"'")
            # Round17: double/chunked/transformed label
            # readings beside the single-layer dress.
            readings = _puny_readings(label) \
                | _uu_readings(label) \
                | _b85_readings(label) \
                | _label_readings(label)
            if any(re.sub(r"[^a-z]", "", r.casefold())
                   in _SECRET_STEMS16 for r in readings):
                redacted = "[redacted]"
                break
        out.append(redacted)
    return "".join(out)

#: Playbooks whose scan path requires featurized MarketState
#: objects (``needs_states = True`` on the class) — the migration
#: threads real featurized states for their formation frame (see
#: ``market_states_for``), never [].
STATES_GATED: tuple[str, ...] = (
    "fvg_midline", "sweep_reversal", "trendline_retest")

#: The vol family's formation clocks (SPEC §6.2 / registry): the
#: family is vol-state-defined on H4/H1/M15, and is evaluated
#: across all three, one role map per clock.
VOL_CLOCKS: tuple[str, ...] = ("H4", "H1", "M15")
VOL_PLAYBOOKS: tuple[str, ...] = (
    "vol_expansion_escape", "vol_failed_expansion")
#: The vol coil-sequence phase vocabulary (live.vol_expansion);
#: a homoglyph/unknown phase key is a fabricated count.
VOL_PHASES: tuple[str, ...] = (
    "coil", "triggered", "accepted", "rejected")

#: Cache for featurized formation frames, keyed by (clock,
#: content hash) so the three gated playbooks share one
#: featurization per frame.  The old (clock, last bar, length)
#: key collided for a revised interior on the same edges and
#: grew one entry per close forever (cache-identity lane).
_MARKET_STATES_CACHE: dict = {}
_MARKET_STATES_CACHE_MAX = 8

#: The bundle's established role maps for the two QM natives
#: (blueprint §6, exact names).  qm_m5's M15 refinement is the
#: bundle's map — the registry declares no refinement for it.
_QM_ROLE_MAPS: dict[str, TimeframeRoleMap] = {
    "qm_m5": TimeframeRoleMap(
        context_tf="H4", formation_tf="M5", refinement_tf="M15",
        trigger_tf="M5", entry_tf="M5", management_tf="M5",
        invalidation_tf="M5",
        expected_horizon="M5 scalp, 30-120 min"),
    "qm_d1": TimeframeRoleMap(
        context_tf="D1", formation_tf="D1", refinement_tf=None,
        trigger_tf="D1", entry_tf="D1", management_tf="D1",
        invalidation_tf="D1",
        expected_horizon="D1 swing, multi-day"),
}

#: The slice's repo state, for the per-playbook version stamp.
PLAYBOOK_VERSION = "slice a535b517"


def _exact_name(name) -> str | None:
    """A playbook name is an exact string or absent — never
    ``str(name)`` (an object spelling a registered name is not
    that playbook) and never an unhashable lookup crash."""
    return plain_str(name)


def _as_of_ts(as_of) -> pd.Timestamp | None:
    """The decision instant as an aware UTC Timestamp, or None
    when unreadable.  A naive stamp is read as UTC (the repo
    convention); NaT/text/junk/numeric-epoch is absent, never
    guessed."""
    try:
        return to_utc(as_of)
    except (ValueError, TypeError):
        return None


def _aware(ts) -> pd.Timestamp | None:
    """A candidate timestamp normalised for comparison with
    ``_as_of_ts`` (naive = UTC), or None when unreadable."""
    return _as_of_ts(ts)


def _candidate_list(cands) -> list | None:
    """A playbook's candidates as a list, or None when the
    playbook broke its contract (a string would iterate its
    characters as candidates and read as honest no-signal)."""
    out = plain_list(cands)
    if out is None or len(out) > 200000:
        return None
    return out


def market_states_for(tf: str, frame: pd.DataFrame) -> list:
    """Featurized MarketStates for one formation frame — the runner's
    ``_scan_states`` shape: ``read_and_featurize`` on the frame,
    cached per (clock, content hash) so the three gated
    playbooks share one featurization.  Raises on featurization
    failure; the caller records that as BLOCKED with the reason."""
    tf = plain_tf(tf)
    if tf is None:
        raise ValueError(f"unknown timeframe {tf!r}")
    if not isinstance(frame, pd.DataFrame) or not len(frame) \
            or len(sound_bars(frame)) != len(frame):
        raise ValueError(f"no sound {tf} frame to featurize")
    from ..frame_identity import frame_content_key
    content = frame_content_key(frame)
    key = (tf, content) if content is not None else None
    if key is not None:
        cached = _MARKET_STATES_CACHE.get(key)
        if cached is not None:
            # Deep copy: a caller mutating a returned state
            # object used to poison the cache for every later
            # playbook (list copy alone shared the objects).
            return copy.deepcopy(cached)
    from ..features import read_and_featurize
    # Owned copy: featurization mutating the caller's frame
    # would poison every later scan of the same clock.
    states = read_and_featurize(frame.copy(deep=True), None)
    if not isinstance(states, list):
        raise ValueError("featurization did not return a list")  # noqa: TRY004
    if key is not None:
        if len(_MARKET_STATES_CACHE) >= _MARKET_STATES_CACHE_MAX:
            _MARKET_STATES_CACHE.clear()
        _MARKET_STATES_CACHE[key] = copy.deepcopy(states)
    return copy.deepcopy(states)


def _frame_health(raw, closed, tf, as_of) -> str | None:
    """Why a formation/trigger frame cannot be scanned, or
    None.  Empty/corrupt/future-only/stale/off-grid frames are
    an error, never an honest no_signal: the playbook did not
    scan a real clock, so "no candidate" would be fabricated."""
    if not isinstance(raw, pd.DataFrame):
        return f"missing frame: {tf} not in the slice frames"
    if not len(raw):
        return f"empty frame: {tf} carries no bars"
    if not isinstance(closed, pd.DataFrame) or not len(closed):
        return (f"no sound closed {tf} bars at or before {as_of} "
                "(corrupt, future-only, or unreadable clock)")
    if is_stale(closed.index[-1], tf, as_of):
        return (f"stale frame: last closed {tf} bar "
                f"{closed.index[-1]} vs as_of {as_of}")
    # Foreign-scale bars (an FX frame filed as gold) were
    # scanned and reported no_signal: the playbook never
    # scanned a gold clock, so that is an error, never an
    # honest absence of candidates (reader11c).
    closes = closed["close"].tolist()
    median = sorted(closes)[len(closes) // 2]
    # Any foreign print, not only median/last close: a
    # foreign segment or extreme mid-tape (closes gold)
    # was scanned as gold, as was a scale splice inside
    # the gold band (reader12c).
    if any(not symbol_scale_ok("XAUUSD", v)
           for c in ("open", "high", "low", "close")
           for v in closed[c].tolist()) \
            or not tape_coherent(closed, "XAUUSD"):
        return (f"foreign-scale {tf} bars for XAUUSD "
                f"(median close {median}) — not gold tape")
    defects = grid_defects(closed, tf)
    if defects:
        return (f"off-grid/overlapping {tf} bars ({defects} "
                "defect(s)) — not bars of that clock")
    # Corrupt bars dropped inside the closed window: the scan
    # would read compressed time as adjacency.
    if isinstance(raw.index, pd.DatetimeIndex) \
            and raw.index.tz is not None \
            and raw.index.is_monotonic_increasing \
            and not raw.index.has_duplicates:
        try:
            idx = raw.index.tz_convert("UTC")
        except Exception:  # noqa: BLE001
            return f"unreadable {tf} clock"
        due = idx[idx + pd.Timedelta(minutes=TF_MINUTES[tf])
                  <= as_of]
        dropped = due.difference(closed.index)
        if len(dropped):
            recent = due[-min(64, len(due)):]
            if int((dropped >= recent[0]).sum()):
                return (f"corrupt {tf} bar(s) dropped in the "
                        "recent closed window — time compressed")
    return None


def _vol_sequence_phases(frame: pd.DataFrame) -> dict[str, int]:
    """The vol coil-sequence phases present in one clock's frame
    (``live/vol_expansion.sequence_at`` over every bar): how many
    bars read coil / triggered / accepted / rejected.  The
    measurement core, run on the frame itself — what the clock
    reads, before any corroboration."""
    from collections import Counter

    from ..live import vol_expansion as _vol
    prep = _vol.PreparedFrame(frame)
    phases: Counter = Counter()
    for j in range(len(frame)):
        seq = _vol.sequence_at(prep, j)
        if seq is not None:
            plain = plain_dict(seq)
            phase = plain_str(plain.get("phase")) \
                if plain is not None else None
            if phase not in VOL_PHASES:
                # A homoglyph/unknown phase is a fabricated
                # count, never a phase record.
                raise ValueError(
                    f"vol sequence phase {phase!r} unknown")
            phases[phase] += 1
    return dict(phases)


def _vol_clock_role_map(clock: str) -> TimeframeRoleMap:
    """The vol family's role map for ONE formation clock: the clock
    is its own formation, trigger, entry, management and
    invalidation (the coil that formed on the clock is managed
    against that clock); context is one step up the ladder; the
    registry horizon is intraday on every clock."""
    return TimeframeRoleMap(
        context_tf=ABOVE_TF.get(clock, clock),
        formation_tf=clock, refinement_tf=None, trigger_tf=clock,
        entry_tf=clock, management_tf=clock, invalidation_tf=clock,
        expected_horizon=f"{clock} intraday")


def role_map_for(name: str) -> TimeframeRoleMap:
    """The blueprint §6 role map for ``name`` (immutable).
    Raises ValueError for anything unregistered, junk included."""
    exact = _exact_name(name)
    if exact is not None and exact in _QM_ROLE_MAPS:
        # A copy, never the shared canonical object: forging
        # the returned map must not rewrite every later map.
        return TimeframeRoleMap(**_QM_ROLE_MAPS[exact].as_dict())
    spec = spec_for(exact) if exact is not None else None
    if spec is None:
        raise ValueError(f"unregistered playbook {name!r}")
    formation = spec.native_tf
    trigger = trigger_tf_of(exact) or formation
    horizon = spec.management_horizon
    return TimeframeRoleMap(
        context_tf=ABOVE_TF.get(formation, formation),
        formation_tf=formation,
        refinement_tf=spec.refinement_tf,
        trigger_tf=trigger,
        entry_tf=trigger,
        management_tf=formation,
        invalidation_tf=formation,
        expected_horizon=f"{trigger} {horizon}")


def _clean_thesis(v) -> str:
    """A candidate thesis that may ride the record, or absent:
    bounded clean text (the bundle Thesis cap), never a
    megabyte/control-bearing string from a candidate object."""
    plain = safe_text(v, 4000, allow_empty=True, multiline=True)
    return _redact_text(plain) if plain is not None else ""


def _clean_reason(v) -> str:
    """Diagnostic reason as bounded plain text: controls/format
    characters become spaces, length capped with a marker —
    an exception message must never crash the evaluation that
    is trying to report it, nor render as another message."""
    plain = plain_str(v)
    if plain is None:
        return ""
    plain = plain[:20050]
    cleaned = "".join(
        c if (ord(c) >= 32 or c in "\n\t") and ord(c) != 127
        else " " for c in plain)
    # Format/bidi characters too (clean_text's rule, sanitized).
    cleaned = "".join(
        c if clean_text(c, 1, allow_empty=True,
                        multiline=True) is not None else " "
        for c in cleaned)
    # Markdown/HTML injection is inert in escaped HTML and
    # live in any markdown consumer of the record: strip the
    # construct, keep the words (a reason must never crash).
    cleaned = re.sub(r"!?\[([^\]]*)\]\s*\([^)]*\)", r"\1",
                     cleaned)
    cleaned = re.sub(r"<https?://[^>]*>", "", cleaned)
    cleaned = re.sub(r"<[a-zA-Z/!][^>]*>", " ", cleaned)
    cleaned = _redact_text(cleaned)
    if len(cleaned) > 20000:
        cleaned = cleaned[:20000] + "…[truncated]"
    return cleaned


@dataclass
class PlaybookResult:
    """One playbook's evaluation through the intelligence interfaces."""
    name: str
    status: str            # evaluated | no_signal | blocked | error
    role_map: TimeframeRoleMap | None
    setup: Setup | None = None
    n_candidates: int = 0
    reason: str = ""
    thesis: str = ""       # the evaluated candidate's own thesis
    clocks: dict = field(default_factory=dict)  # vol only: per-clock
    # records {role_map, status, n_candidates, setup, phases, reason}

    def __post_init__(self):
        if type(self) is not PlaybookResult:
            raise ValueError(
                f"not a PlaybookResult: {type(self).__name__}")
        self.name = clean_text(self.name, 128)
        if self.name is None or not self.name:
            raise ValueError("result name must be non-empty text")
        # Redact at storage like setup identity; a homoglyph /
        # markdown name renders as one playbook and compares
        # as another (or injects into record consumers).
        self.name = _redact_text(self.name)
        if not self.name.isascii() \
                or safe_text(self.name, 128) is None:
            raise ValueError(
                "result name is a respelled playbook identity")
        self.status = plain_str(self.status)
        if self.status not in ("evaluated", "no_signal", "blocked",
                               "error"):
            raise ValueError(f"unknown result status {self.status!r}")
        if self.role_map is not None:
            if type(self.role_map) is not TimeframeRoleMap:
                raise ValueError("result role_map malformed")
            # Owned copy: forging/mutating the caller's map
            # afterwards must not rewrite this record.
            self.role_map = TimeframeRoleMap(
                **self.role_map.as_dict())
        if self.name != self.name.strip():
            raise ValueError(
                "result name is a respelled playbook identity")
        if self.setup is not None:
            # Owned copy, same reason: a caller mutating its
            # setup to different valid geometry after
            # evaluation rewrote the evaluated record.
            self.setup = copy_setup(self.setup)
            if plain_str(self.setup.playbook) != self.name:
                raise ValueError(
                    "result setup playbook != result name")
        if self.status == "evaluated":
            # Identity (intel8c): only a registered playbook
            # evaluates, on its own canonical clocks.  A setup
            # trading under a registered name on forged clocks
            # (qm_m5 geometry on a D1 map) is a shadow trade.
            if self.name not in PLAYBOOK_NAMES:
                raise ValueError(
                    f"unregistered playbook {self.name!r} "
                    "cannot be evaluated")
            if self.role_map is None or self.role_map \
                    != role_map_for(self.name):
                raise ValueError(
                    "evaluated result role_map is not the "
                    "playbook's canonical map")
            if self.setup is not None and self.name \
                    not in VOL_PLAYBOOKS and self.setup.role_map \
                    != role_map_for(self.name):
                raise ValueError(
                    "evaluated setup clocks are not the "
                    "playbook's canonical map")
        if self.status == "evaluated":
            if self.setup is None:
                raise ValueError("evaluated result must carry a setup")
            if plain_str(self.setup.playbook) != self.name:
                raise ValueError(
                    "evaluated setup playbook != result name")
            if plain_str(self.setup.state) in (
                    "closed", "invalidated", "expired", "rejected",
                    "filled", "managed"):
                # Already executed is not a candidate either:
                # a filled setup counting as evaluated/migrated
                # dresses a past trade as a current signal.
                raise ValueError(
                    "evaluated setup is terminal, not a candidate")
            if exact_int(self.n_candidates, 1, 10**9) is None:
                raise ValueError(
                    "evaluated result must count its candidate")
        if self.status in ("no_signal",) and self.setup is not None:
            raise ValueError("no_signal result carries a setup")
        n = exact_int(self.n_candidates, 0, 10**9)
        if n is None:
            raise ValueError("result n_candidates must be exact")
        self.n_candidates = n
        if plain_str(self.reason) is None:
            raise ValueError("result reason must be text")
        self.reason = _clean_reason(self.reason)
        thesis = clean_text(self.thesis, 4000, allow_empty=True,
                            multiline=True)
        if thesis is None:
            raise ValueError(
                "result thesis must be bounded clean text")
        if safe_text(thesis, 4000, allow_empty=True,
                     multiline=True) is None:
            thesis = ""  # markdown thesis is absent, never live
        self.thesis = _redact_text(thesis)
        # Per-clock records are validated like the top level: a
        # fabricated evaluated clock (junk setup, invented
        # count/phases) is not a vol record (intel6a).
        clocks = plain_dict(self.clocks)
        if clocks is None:
            raise ValueError("result clocks must be a dict")
        if clocks and self.name not in VOL_PLAYBOOKS:
            raise ValueError(
                "result clocks are vol-only records")
        clean_clocks = {}
        for clock, raw_rec in clocks.items():
            clock = plain_tf(clock)
            rec = plain_dict(raw_rec)
            if clock not in VOL_CLOCKS or rec is None \
                    or set(rec) != {
                        "role_map", "status", "n_candidates",
                        "setup", "phases", "reason"}:
                raise ValueError("result clock record malformed")
            status = plain_str(rec["status"])
            if status not in ("evaluated", "no_signal", "blocked",
                              "error"):
                raise ValueError("result clock status malformed")
            role_map = rec["role_map"]
            if type(role_map) is not TimeframeRoleMap:
                raise ValueError("result clock role_map malformed")
            role_map = TimeframeRoleMap(**role_map.as_dict())
            if role_map != _vol_clock_role_map(clock):
                # Formation alone is not the clock contract:
                # an H4 record on M1 trigger/entry clocks is
                # a shadow clock (intel8c).
                raise ValueError(
                    "result clock role_map is not the clock's "
                    "canonical map")
            setup = rec["setup"]
            if setup is not None:
                setup = copy_setup(setup)
                if plain_str(setup.playbook) != self.name:
                    raise ValueError(
                        "result clock setup playbook != name")
                if setup.role_map != _vol_clock_role_map(clock):
                    raise ValueError(
                        "result clock setup clocks are not the "
                        "clock's canonical map")
            count = exact_int(rec["n_candidates"], 0, 10**9)
            if count is None:
                raise ValueError("result clock count malformed")
            if status == "evaluated" and (
                    setup is None or count < 1 or plain_str(
                        setup.state) in ("closed", "invalidated",
                                         "expired", "rejected",
                                         "filled", "managed")):
                raise ValueError(
                    "evaluated clock must carry its candidate")
            if status != "evaluated" and setup is not None:
                raise ValueError(
                    f"{status} clock carries a setup")
            phases = plain_dict(rec["phases"])
            if phases is None or any(
                    plain_str(k) not in VOL_PHASES
                    or exact_int(v, 0, 10**9) is None
                    for k, v in phases.items()):
                raise ValueError("result clock phases malformed")
            if plain_str(rec["reason"]) is None:
                raise ValueError("result clock reason malformed")
            clean_clocks[clock] = {
                "role_map": role_map, "status": status,
                "n_candidates": count, "setup": setup,
                "phases": {plain_str(k): exact_int(v, 0, 10**9)
                           for k, v in phases.items()},
                "reason": _clean_reason(rec["reason"])}
        self.clocks = clean_clocks
        if clean_clocks:
            # The top record is the sum of its clocks, never a
            # fabricated count stapled to honest clock records;
            # an evaluated clock under a no_signal top is two
            # truths for one evaluation.
            if self.n_candidates != sum(
                    rec["n_candidates"]
                    for rec in clean_clocks.values()):
                raise ValueError(
                    "result n_candidates != sum of clock counts")
            if self.status == "no_signal" and any(
                    rec["status"] == "evaluated"
                    for rec in clean_clocks.values()):
                raise ValueError(
                    "no_signal result carries an evaluated clock")
        if self.status == "evaluated" \
                and self.name in VOL_PLAYBOOKS:
            # The top setup IS one clock's evaluated setup
            # (the latest across clocks), never a different
            # trade stapled to the clock records.
            top = self.setup
            matched = top is not None and any(
                rec["status"] == "evaluated"
                and rec["setup"] is not None
                and rec["setup"].role_map == top.role_map
                and rec["setup"].direction == top.direction
                and rec["setup"].entry == top.entry
                and rec["setup"].stop == top.stop
                and rec["setup"].targets == top.targets
                and rec["setup"].formed_ts == top.formed_ts
                for rec in clean_clocks.values())
            if not matched:
                raise ValueError(
                    "vol evaluated setup matches no evaluated "
                    "clock record")

    def as_dict(self) -> dict:
        # Serialize ONE revalidated record (intel8c): fields
        # forged past construction (terminal setup under an
        # evaluated status, shadow clocks, junk clock records)
        # serialize as an error, never as the claim.  The
        # defensive tail only shapes that error record.
        try:
            clean = PlaybookResult(
                name=self.name, status=self.status,
                role_map=self.role_map, setup=self.setup,
                n_candidates=self.n_candidates,
                reason=self.reason, thesis=self.thesis,
                clocks=self.clocks)
        except (ValueError, TypeError, AttributeError):
            clean = None
        if clean is not None:
            return {
                "playbook": _redact_text(clean.name),
                "status": clean.status,
                "role_map": (clean.role_map.as_dict()
                             if clean.role_map is not None
                             else None),
                "setup": (clean.setup.as_dict()
                          if clean.setup is not None
                          and clean.status in (
                              "evaluated", "blocked", "error")
                          else None),
                "n_candidates": clean.n_candidates,
                "reason": clean.reason,
                "thesis": clean.thesis,
                "clocks": {
                    clock: {
                        "role_map": rec["role_map"].as_dict(),
                        "status": rec["status"],
                        "n_candidates": rec["n_candidates"],
                        "setup": (rec["setup"].as_dict()
                                  if rec["setup"] is not None
                                  else None),
                        "phases": dict(rec["phases"]),
                        "reason": rec["reason"]}
                    for clock, rec in clean.clocks.items()},
            }
        clocks = plain_dict(getattr(self, "clocks", None)) or {}

        def _role(v):
            if not isinstance(v, TimeframeRoleMap):
                return None
            try:
                return TimeframeRoleMap(**v.as_dict()).as_dict()
            except (ValueError, TypeError, AttributeError):
                return None

        def _phases(v):
            plain = plain_dict(v)
            if plain is None:
                return {}
            return {plain_str(k): exact_int(val, 0, 10**9)
                    for k, val in plain.items()
                    if plain_str(k) in VOL_PHASES
                    and exact_int(val, 0, 10**9) is not None}

        def _count(v):
            n = exact_int(v, 0, 10**9)
            return n if n is not None else 0

        clean_clocks = {}
        for clock, raw_rec in clocks.items():
            clock = plain_tf(clock)
            rec = plain_dict(raw_rec)
            if clock not in VOL_CLOCKS or rec is None:
                continue
            clean_clocks[clock] = {
                "role_map": _role(rec.get("role_map")),
                "status": "error",
                "n_candidates": _count(rec.get("n_candidates")),
                "setup": None,
                "phases": _phases(rec.get("phases")),
                "reason": _clean_reason(rec.get("reason"))}
        name = plain_str(getattr(self, "name", None))
        return {
            "playbook": _redact_text(
                name if name is not None
                else repr(getattr(self, "name", None))[:128]),
            "status": "error",
            "role_map": _role(getattr(self, "role_map", None)),
            "setup": None,
            "n_candidates": _count(
                getattr(self, "n_candidates", None)),
            "reason": _clean_reason(getattr(self, "reason", "")),
            "thesis": _clean_thesis(getattr(self, "thesis", "")),
            "clocks": clean_clocks,
        }

def _signal_ts(sig, trig_frame: pd.DataFrame) -> pd.Timestamp:
    """A candidate signal's formed time: the signal's own timestamp
    when it carries one (the signal bar's real time on the frame it
    was built on), else the trigger frame's bar at its index.
    Narrative's signal index points into its M15 entry frame, not
    the trigger frame — the timestamp is the frame-independent
    fact, so it is the primary source."""
    ts = getattr(sig, "timestamp", None)
    if ts is not None:
        return to_utc(ts)  # numeric/NaT/junk refused, not guessed
    # Exact bar index only: -1 wrapped to the last bar, True read
    # as bar 1, 1.9 truncated — all fabricated a formed time.
    if not isinstance(trig_frame, pd.DataFrame) \
            or not isinstance(trig_frame.index, pd.DatetimeIndex) \
            or trig_frame.index.tz is None:
        raise ValueError("candidate trigger frame has no aware clock")
    idx = exact_int(getattr(sig, "index", None),
                    0, len(trig_frame) - 1)
    if idx is None:
        raise ValueError(
            f"candidate index {getattr(sig, 'index', None)!r} is "
            "not an exact bar index")
    return to_utc(trig_frame.index[idx])


def _candidate_ts(cand, trig_frame: pd.DataFrame) -> pd.Timestamp | None:
    """A candidate's signal time, or None when the signal carries
    no usable time (no timestamp and no index into the trigger
    frame) — such a candidate cannot be placed at or before as_of
    and is skipped by the caller."""
    try:
        return _signal_ts(cand.outcome.signal, trig_frame)
    except Exception:  # noqa: BLE001
        return None


def _distinct_candidates(cands, trig_frame) -> list:
    """Candidates with aliases collapsed: the same object (or
    the same signal facts) repeated is ONE candidate, never
    many earners inflating the count.  Unreadable signals key
    by identity only — they are skipped downstream anyway."""
    seen_ids = set()
    seen_facts = []
    out = []
    for cand in cands:
        facts = None
        try:
            sig = cand.outcome.signal
            ts = _candidate_ts(cand, trig_frame)
            targets = plain_list(sig.targets) \
                if sig.targets is not None else []
            raw = (ts, exact_int(sig.direction, -1, 1),
                   finite_number(sig.entry_ref),
                   finite_number(sig.invalidation),
                   tuple(finite_number(t) for t in targets)
                   if targets is not None else None)
            if ts is not None and None not in raw[1:] \
                    and raw[4] is not None and all(
                        t is not None for t in raw[4]):
                facts = raw
        except Exception:  # noqa: BLE001 - identity key stands
            facts = None
        if facts is None:
            if id(cand) in seen_ids:
                continue
            seen_ids.add(id(cand))
        else:
            # Sub-tick twins (entry +0.001) are one
            # candidate stated twice, never two votes
            # inflating the count (reader12c).
            if any(f[0] == facts[0] and f[1] == facts[1]
                   and abs(f[2] - facts[2]) <= 0.01
                   and abs(f[3] - facts[3]) <= 0.01
                   and len(f[4]) == len(facts[4])
                   and all(abs(a - b) <= 0.01 for a, b
                           in zip(f[4], facts[4],
                                  strict=True))
                   for f in seen_facts):
                continue
            seen_facts.append(facts)
        out.append(cand)
    return out


def _fresh_candidate(ts, frame, as_of, tf=None) -> bool:
    """A candidate must come from the frame that was scanned:
    its signal bar lies inside the trigger frame's span and
    at or before as_of.  A candidate stamped a year before
    the frame begins was not found in this scan — evaluating
    it as the current setup is a stale signal dressed as a
    live one.  (The latest candidate inside a long frame is
    the slice's setup, however old within that frame.)  A
    candidate at/after the scanned frame's last bar CLOSE
    likewise was never in the scan — its bar had not closed
    into the frame (intel6a forming-bar candidate)."""
    if not len(frame) or not frame.index[0] <= ts <= as_of:
        return False
    # Bar opens are minute-aligned (M1 is the finest clock);
    # a sub-minute signal time is intrabar/fabricated, never
    # a bar the scan produced.
    if getattr(ts, "second", 1) or getattr(ts, "microsecond", 1) \
            or getattr(ts, "nanosecond", 0):
        return False
    tf = plain_tf(tf)
    if tf is not None:
        last_close = frame.index[-1] + pd.Timedelta(
            minutes=TF_MINUTES[tf])
        if ts >= last_close:
            return False
    return True


def _candidate_to_setup(name: str, cand, trig_frame: pd.DataFrame,
                        as_of: pd.Timestamp,
                        role_map: TimeframeRoleMap | None = None,
                        expected_ts: pd.Timestamp | None = None) -> Setup:
    """Convert the latest candidate into a Setup with its role map.
    The setup is the playbook's own signal — entry/stop/targets are
    its geometry, not invented — and it walks the lifecycle to
    ``candidate``, as the bundle's QM setup does.  ``role_map`` is
    the per-clock map for multi-clock playbooks (vol); otherwise
    the playbook's own map."""
    name = clean_text(name, 128)
    if name is None or not name:
        raise ValueError(f"candidate playbook name {name!r}")
    sig = cand.outcome.signal
    formed_ts = _signal_ts(sig, trig_frame)
    if expected_ts is not None and formed_ts != expected_ts:
        # Flipping signal: the timestamp that passed the
        # freshness check is not the one being converted.
        raise ValueError(
            "candidate timestamp changed during evaluation")
    as_of_ts = _as_of_ts(as_of)
    if as_of_ts is None:
        raise ValueError(f"candidate as_of {as_of!r} unreadable")
    as_of = as_of_ts
    direction = exact_int(getattr(sig, "direction", None), -1, 1)
    if direction not in (1, -1):
        raise ValueError(f"candidate direction {sig.direction!r}")
    def _price(v):
        f = finite_number(v)
        if f is None:
            raise ValueError(
                f"candidate price {v!r} is not finite")
        return f
    raw_targets = plain_list(sig.targets) \
        if sig.targets is not None else []
    if raw_targets is None:
        # A string target list would iterate its characters
        # into fabricated prices ("123" -> 1, 2, 3); a lying
        # list invents targets its storage does not hold.
        raise ValueError(
            f"candidate targets {sig.targets!r}")
    if role_map is not None and not isinstance(
            role_map, TimeframeRoleMap):
        raise ValueError("candidate role_map malformed")
    role_map = role_map or role_map_for(name)
    if not isinstance(trig_frame, pd.DataFrame) \
            or not _fresh_candidate(formed_ts, trig_frame, as_of,
                                    role_map.trigger_tf):
        # An ancient/future/sub-minute candidate was not found
        # in this scan; converting it dresses a stale signal
        # as the current setup (intel8c).
        raise ValueError(
            f"candidate formed {formed_ts} is not fresh in "
            f"the scanned frame at {as_of}")
    setup = Setup(
        setup_id=(f"{name}-{formed_ts.strftime('%Y%m%d-%H%M')}-"
                  f"{'long' if direction > 0 else 'short'}"),
        playbook=name,
        playbook_version=f"{name} v1 ({PLAYBOOK_VERSION})",
        direction=direction,
        entry=_price(sig.entry_ref),
        stop=_price(sig.invalidation),
        targets=[_price(t) for t in raw_targets],
        role_map=role_map, formed_ts=formed_ts)
    setup.transition("formed", f"{name} pattern formed", formed_ts)
    setup.transition("refined", "structural context checked", formed_ts)
    setup.transition("armed", f"{name} level armed", formed_ts)
    setup.transition("triggered", f"price reached the {name} level",
                     formed_ts)
    setup.transition("candidate", "evaluated as a candidate", as_of)
    return setup


def _evaluate_vol(name: str, frames: dict[str, pd.DataFrame],
                    states: dict, as_of: pd.Timestamp,
                    raw_frames: dict | None = None) -> PlaybookResult:
    """Evaluate a vol playbook across its full H4/H1/M15 contract.

    One fresh instance per clock, the clock threaded with
    ``set_formation_tf`` and the slice's own situation threaded with
    ``set_situation`` (the multi-timeframe corroboration read comes
    from the slice's independent frames, never a single-indicator
    read).  Each clock's record names what that clock read:
    sequence phases in the frame, candidates, and why no signal.
    The top-level setup is the latest candidate across clocks."""
    role_map = role_map_for(name)
    spec = spec_for(name)
    frames = plain_dict(frames) or {}
    raw_frames = plain_dict(raw_frames) or {}
    try:
        sit = situation_from_slice(states, frames, as_of)
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"situation read failed: {type(e).__name__}: {e}")
    if plain_dict(sit) is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason="situation read did not return a record")
    sit = plain_dict(sit)
    clocks: dict[str, dict] = {}
    latest: tuple | None = None  # (ts, cand, clock)
    total_cands = 0
    for clock in VOL_CLOCKS:
        clock_rm = _vol_clock_role_map(clock)
        frame = frames.get(clock)
        health = _frame_health(
            (raw_frames or {}).get(clock, frame), frame, clock,
            as_of)
        if health is not None:
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": {},
                "reason": health}
            continue
        try:
            phases = _vol_sequence_phases(frame)
        except Exception as e:  # noqa: BLE001
            # A failed phase read is not "no sequence in the
            # frame": that claim would be fabricated.
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": {},
                "reason": f"{clock}: sequence phase read "
                          f"failed: {type(e).__name__}: {e}"}
            continue
        try:
            pb = spec.playbook_class()
            pb.set_formation_tf(clock)
            pb.set_situation(sit)
            from ..playbooks.base import EngineContext
            ctx = EngineContext(df=frame, states=[], years=1.0,
                                instrument="XAUUSD")
            cands = pb.candidates(ctx)
        except Exception as e:  # noqa: BLE001
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": phases,
                "reason": f"{type(e).__name__}: {e}"}
            continue
        cand_list = _candidate_list(cands)
        if cand_list is None:
            clocks[clock] = {
                "role_map": clock_rm, "status": "error",
                "n_candidates": 0, "setup": None, "phases": phases,
                "reason": f"{clock}: candidates() returned "
                          f"{type(cands).__name__}, not a list"}
            continue
        cands = _distinct_candidates(cand_list, frame)
        total_cands += len(cands)
        at_or_before = []
        for cand in cands:
            ts = _aware(_candidate_ts(cand, frame))
            if ts is not None and _fresh_candidate(
                    ts, frame, as_of, clock):
                at_or_before.append((ts, cand))
        at_or_before.sort(key=lambda pair: pair[0])
        # Why no signal, in the clock's own words: no sequence at
        # all, or sequences that died on corroboration (no other
        # timeframe contracting at as_of — the nearest ratios ride
        # on the reason so the claim is checkable).
        reason = (f"{clock}: {len(cands)} candidates in the frame, "
                  f"{len(at_or_before)} at or before {as_of}; "
                  f"sequence phases {phases}")
        if not at_or_before:
            resolved = phases.get("accepted", 0) + phases.get("rejected", 0)
            if resolved:
                per_tf = plain_dict(sit.get("per_tf")) or {}
                ratios = []
                for tf, raw_rec in per_tf.items():
                    rec = plain_dict(raw_rec)
                    vol = plain_dict(rec.get("volatility")) \
                        if rec else None
                    ratio = finite_number(vol.get("atr_ratio")) \
                        if vol else None
                    if ratio is not None and plain_tf(tf):
                        ratios.append((ratio, plain_tf(tf)))
                ratios.sort()
                nearest = ", ".join(
                    f"{tf} {ratio:.2f}" for ratio, tf in ratios[:2])
                reason += (f"; {resolved} resolved escape(s) found but "
                           f"none corroborated — no other timeframe's "
                           f"ATR state reads contracting at as_of "
                           f"(nearest: {nearest}; threshold 0.75)")
            elif not phases:
                reason += "; no coil/triggered/accepted/rejected " \
                    "sequence in the frame at all"
        if at_or_before:
            latest_ts, latest_cand = at_or_before[-1]
            try:
                clock_setup = _candidate_to_setup(
                    name, latest_cand, frame, as_of,
                    role_map=clock_rm, expected_ts=latest_ts)
            except ValueError as e:
                # Degenerate geometry (wrong-side stop/target) is
                # not a tradeable setup and not an engine error:
                # the live geometry floor refuses it the same way.
                clocks[clock] = {
                    "role_map": clock_rm, "status": "no_signal",
                    "n_candidates": len(cands), "setup": None,
                    "phases": phases,
                    "reason": (reason + f"; latest candidate geometry "
                               f"refused: {e}")}
                continue
            except Exception as e:  # noqa: BLE001
                clocks[clock] = {
                    "role_map": clock_rm, "status": "error",
                    "n_candidates": len(cands), "setup": None,
                    "phases": phases,
                    "reason": (reason + f"; setup conversion failed: "
                               f"{type(e).__name__}: {e}")}
                continue
            clocks[clock] = {
                "role_map": clock_rm, "status": "evaluated",
                "n_candidates": len(cands), "setup": clock_setup,
                "phases": phases,
                "reason": (reason + f"; latest candidate formed "
                           f"{latest_ts}")}
            if latest is None or latest_ts > latest[0]:
                latest = (latest_ts, latest_cand, clock)
        else:
            clocks[clock] = {
                "role_map": clock_rm, "status": "no_signal",
                "n_candidates": len(cands), "setup": None,
                "phases": phases, "reason": reason}
    error_clocks = [c for c in VOL_CLOCKS
                    if clocks[c]["status"] == "error"]
    if error_clocks:
        # The vol contract is all three clocks; a missing/errored
        # clock is an error (like a non-vol missing frame), never
        # an honest-looking no_signal.
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            n_candidates=total_cands,
            reason=(f"vol clock(s) {error_clocks} could not be "
                    f"evaluated; per-clock: " + "; ".join(
                        f"{c}: {clocks[c]['reason']}"
                        for c in VOL_CLOCKS)),
            clocks=clocks)
    if latest is not None:
        latest_ts, latest_cand, latest_clock = latest
        thesis = _clean_thesis(getattr(latest_cand, "thesis", ""))
        setup = clocks[latest_clock]["setup"]
        return PlaybookResult(
            name=name, status="evaluated", role_map=role_map,
            setup=setup, n_candidates=total_cands,
            reason=(f"latest candidate formed {latest_ts} on "
                    f"{latest_clock} ({total_cands} across "
                    f"H4/H1/M15)"),
            thesis=thesis,
            clocks=clocks)
    return PlaybookResult(
        name=name, status="no_signal", role_map=role_map,
        n_candidates=total_cands,
        reason=(f"no {name} candidate at or before {as_of} on any "
                f"of H4/H1/M15 ({total_cands} in the frames); "
                f"per-clock: " + "; ".join(
                    f"{c}: {clocks[c]['reason']}" for c in VOL_CLOCKS)),
        clocks=clocks)


def evaluate_playbook(name: str, frames: dict[str, pd.DataFrame],
                      states: dict, as_of: pd.Timestamp) -> PlaybookResult:
    """Evaluate one playbook through the intelligence interfaces.

    ``frames``/``states`` are the slice's independent nine-timeframe
    frames/states; ``as_of`` is the decision instant.  The playbook
    runs its own ``candidates`` on its own formation/trigger frames
    and the latest candidate at or before ``as_of`` becomes the
    setup — or an honest no-signal / blocked / error result.  The
    vol family is evaluated across its full H4/H1/M15 contract
    (see ``_evaluate_vol``); the states-gated playbooks scan on
    real featurized MarketStates for their formation frame."""
    exact = _exact_name(name)
    spec = spec_for(exact) if exact is not None else None
    if spec is None:
        # Honest error, no fabricated role map: an unregistered
        # playbook has no declared clocks to report.
        safe_name = exact if exact is not None \
            and exact == exact.strip() and exact \
            and exact.isascii() \
            and safe_text(exact, 128) is not None else "unregistered"
        return PlaybookResult(
            name=safe_name,
            status="error", role_map=None,
            reason=f"unregistered playbook {name!r}")
    name = exact
    role_map = role_map_for(name)
    frames = plain_dict(frames) or {}
    states = plain_dict(states) or {}
    as_of_ts = _as_of_ts(as_of)
    if as_of_ts is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"unreadable as_of {as_of!r}")
    as_of = as_of_ts
    # A junk frame value is an honest error, never a silent
    # no_signal: closed_bars would empty it and the total
    # playbook seams (play3) no longer raise to report it.
    for tf in list(frames) + list(states):
        if isinstance(tf, str) and plain_tf(tf) is None \
                and plain_str(tf).strip().upper() in TF_MINUTES:
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=f"respelled timeframe key {tf!r}")
    for tf, f in frames.items():
        if plain_tf(tf) and not isinstance(f, pd.DataFrame):
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=f"junk frame for {tf}: {type(f).__name__}")
    # Decision reads closed bars only: a frame carrying future
    # bars must not let the scan itself look ahead (candidate
    # timestamps alone do not undo a future-informed detection).
    raw_frames = frames
    frames = {tf: closed_bars(f, tf, as_of) if plain_tf(tf) else f
              for tf, f in frames.items()}
    if name in VOL_PLAYBOOKS:
        return _evaluate_vol(name, frames, states, as_of,
                             raw_frames=raw_frames)
    formation_tf = spec.native_tf
    trigger_tf = trigger_tf_of(name) or formation_tf
    form_frame = frames.get(formation_tf)
    trig_frame = frames.get(trigger_tf)
    for tf in dict.fromkeys((formation_tf, trigger_tf)):
        health = _frame_health(raw_frames.get(tf), frames.get(tf),
                               tf, as_of)
        if health is not None:
            return PlaybookResult(
                name=name, status="error", role_map=role_map,
                reason=health)
    # States-gated playbooks scan on real featurized MarketStates
    # for their formation frame (the runner's _scan_states shape);
    # every other playbook ignores the argument and keeps [].
    mstates: list = []
    if name in STATES_GATED:
        try:
            mstates = market_states_for(formation_tf, form_frame)
        except Exception as e:  # noqa: BLE001
            return PlaybookResult(
                name=name, status="blocked", role_map=role_map,
                reason=(f"{name} needs_states: featurization of the "
                        f"{formation_tf} formation frame failed "
                        f"({type(e).__name__}: {e}) — cannot scan "
                        f"without featurized MarketStates."))
    try:
        pb = spec.playbook_class()
        # Aux frames actually threaded must be healthy clocks:
        # a stale/corrupt H4/M5/H1/D1 handed to set_h4_frame /
        # set_frames (or narrative's attrs) silently informed
        # the scan with a 2020 read.  Absent aux stays absent
        # (optional threading); present-but-unhealthy is error.
        aux_tfs = []
        if hasattr(pb, "set_h4_frame"):
            aux_tfs.append("H4")
        if hasattr(pb, "set_frames"):
            aux_tfs += ["M5", "H1", "H4", "D1"]
        if name == "narrative":
            aux_tfs += [tf for tf in NINE_TFS if tf in frames]
        for tf in dict.fromkeys(aux_tfs):
            if tf in (formation_tf, trigger_tf) \
                    or tf not in raw_frames:
                continue
            health = _frame_health(raw_frames.get(tf),
                                   frames.get(tf), tf, as_of)
            if health is not None:
                return PlaybookResult(
                    name=name, status="error", role_map=role_map,
                    reason=f"aux frame unhealthy: {health}")
        # Thread the family's own frame APIs (the runner's shape):
        # two-clock families get their formation frame; the range
        # family gets its H4 frame; vol gets its formation clock.
        if hasattr(pb, "set_formation"):
            pb.set_formation(form_frame, formation_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames.get("H4")
                            if isinstance(frames.get("H4"),
                                          pd.DataFrame) else None)
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf(formation_tf)
        if hasattr(pb, "set_frames"):
            try:
                pb.set_frames(frames.get("M5"), frames.get("H1"),
                              frames.get("H4"), frames.get("D1"))
            except TypeError:
                pb.set_frames(frames.get("M5"), frames.get("H1"),
                              frames.get("H4"))
        # Narrative reads the slice's frames from the trigger
        # frame's attrs (real M15/M5, never fabricated).  Copy so
        # the shared frame is not mutated.
        scan_frame = trig_frame
        if name == "narrative":
            scan_frame = trig_frame.copy()
            scan_frame.attrs["frames"] = {
                tf: frames[tf] for tf in NINE_TFS if tf in frames}
        from ..playbooks.base import EngineContext
        ctx = EngineContext(df=scan_frame, states=mstates, years=1.0,
                            instrument="XAUUSD")
        cands = pb.candidates(ctx)
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"{type(e).__name__}: {e}")
    # Latest candidate at or before as_of (by the signal's own
    # timestamp — the frame-independent fact).  A candidate with no
    # usable time is skipped, not placed.
    cand_list = _candidate_list(cands)
    if cand_list is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=(f"candidates() returned "
                    f"{type(cands).__name__}, not a list"))
    cands = _distinct_candidates(cand_list, trig_frame)
    at_or_before = []
    for cand in cands:
        ts = _aware(_candidate_ts(cand, trig_frame))
        if ts is None:
            continue
        if _fresh_candidate(ts, trig_frame, as_of, trigger_tf):
            at_or_before.append((ts, cand))
    if not at_or_before:
        return PlaybookResult(
            name=name, status="no_signal", role_map=role_map,
            n_candidates=0,
            reason=(f"no fresh {name} candidate at or before "
                    f"{as_of} ({len(cands)} in the full frame; "
                    "stale candidates are not current setups)"))
    at_or_before.sort(key=lambda pair: pair[0])
    latest_ts, latest = at_or_before[-1]
    thesis = _clean_thesis(getattr(latest, "thesis", ""))
    try:
        setup = _candidate_to_setup(
            name, latest, trig_frame, as_of,
            expected_ts=latest_ts)
    except ValueError as e:
        # Degenerate geometry (e.g. range_qm neckline break closing
        # past mid, target behind entry — battery 2026-12-13) is
        # not a tradeable setup and not an engine error: the live
        # geometry floor refuses it the same way. Named no_signal.
        return PlaybookResult(
            name=name, status="no_signal", role_map=role_map,
            n_candidates=0,
            reason=(f"latest {name} candidate formed {latest_ts} "
                    f"geometry refused: {e} "
                    f"({len(cands)} in the frame)"))
    except Exception as e:  # noqa: BLE001
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            n_candidates=len(cands),
            reason=f"setup conversion failed: {type(e).__name__}: {e}")
    return PlaybookResult(
        name=name, status="evaluated", role_map=role_map, setup=setup,
        n_candidates=len(cands),
        reason=(f"latest candidate formed {latest_ts} "
                f"({len(cands)} in the frame)"),
        thesis=thesis)


def evaluate_all(frames: dict[str, pd.DataFrame], states: dict,
                 as_of: pd.Timestamp) -> dict[str, PlaybookResult]:
    """Evaluate every registered playbook (PLAYBOOK_NAMES).
    A playbook that errors is reported as an error result, never an exception
    escaping the evaluation."""
    results: dict[str, PlaybookResult] = {}
    for name in PLAYBOOK_NAMES:
        try:
            results[name] = evaluate_playbook(
                name, frames, states, as_of)
        except Exception as e:  # noqa: BLE001
            results[name] = PlaybookResult(
                name=name, status="error", role_map=None,
                reason=f"evaluation failed: {type(e).__name__}: {e}")
    return results


def migration_status(results: dict[str, PlaybookResult]) -> dict:
    """The migration record: which playbooks are migrated (evaluated
    or honest no-signal through the intelligence interfaces) and
    which remain (blocked / error, with reasons).  Junk entries
    remain, named — never a crash, never counted migrated."""
    results = plain_dict(results) or {}
    migrated: list[str] = []
    remaining: dict[str, str] = {}
    evaluated: list[str] = []
    no_signal: list[str] = []
    for name, result in results.items():
        raw_key = plain_str(name) if isinstance(name, str) \
            else repr(name)
        # A secret-shaped key never rides the record verbatim.
        key = _redact_text(raw_key[:128])
        status = plain_str(getattr(result, "status", None))
        setup = getattr(result, "setup", None)
        # Honest = a REGISTERED playbook, filed under its exact
        # name, whose whole record revalidates (intel8c: an
        # unregistered/respelled name counted as migrated, and
        # forged clock records under an honest top level were
        # never looked at).  Reconstruction re-checks identity,
        # canonical clocks, setup/clock coherence and counts.
        honest = False
        if raw_key in PLAYBOOK_NAMES \
                and type(result) is PlaybookResult \
                and plain_str(result.name) == raw_key \
                and status in ("evaluated", "no_signal"):
            try:
                clean = PlaybookResult(
                    name=result.name, status=result.status,
                    role_map=result.role_map, setup=result.setup,
                    n_candidates=result.n_candidates,
                    reason=result.reason, thesis=result.thesis,
                    clocks=result.clocks)
                honest = clean.role_map is not None \
                    and clean.role_map == role_map_for(raw_key) \
                    and (status != "evaluated" or (
                        clean.setup is not None
                        and plain_str(clean.setup.state) not in (
                            "closed", "invalidated", "expired",
                            "rejected", "filled", "managed")
                        and clean.n_candidates >= 1))
            except (ValueError, TypeError, AttributeError):
                honest = False
        if honest:
            migrated.append(key)
            (evaluated if status == "evaluated"
             else no_signal).append(key)
        else:
            reason = _clean_reason(getattr(result, "reason", ""))
            if key in remaining:
                # Redacted/truncated keys must not merge two
                # remaining entries into one record line.
                suffix = 2
                while f"{key}#{suffix}" in remaining:
                    suffix += 1
                key = f"{key}#{suffix}"
            remaining[key] = (
                reason if reason
                and status not in ("evaluated", "no_signal") else
                f"invalid result (status {status!r}, "
                f"setup {'present' if setup is not None else 'absent'})")
    return {
        "total": len(results),
        "migrated": sorted(migrated),
        "n_migrated": len(migrated),
        "remaining": dict(sorted(remaining.items())),
        "n_remaining": len(remaining),
        "evaluated": sorted(evaluated),
        "no_signal": sorted(no_signal),
    }
