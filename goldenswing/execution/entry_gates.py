"""Entry gates for the live order path (base orders only).

- Trade-count caps (per NY trading day / hour — the daily cap
  rolls at the 18:00 ET open, never at UTC midnight mid-session),
- cooldowns after a close (per outcome),
- fingerprint dedup (the same trigger event cannot place twice).

State is in-memory per process run: a restart resets the counts,
the cooldown, and the fingerprint set.  That is the documented
trade-off for a gate that must never block startup on a corrupt
state file — the journal remains the durable record; these gates
pace entries, they do not reconstruct history.

Also in this module (same order path, same pure-function shape):
:func:`session_multiplier` (Feature 5) and :func:`is_friday_close`
(Feature 5) — pure time helpers, wired in their own commit.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..live.market_hours import _holiday_closed, _session_close, trading_day
from ..reader.session_timeframes import session_of

#: Session size multipliers (owner's session_multipliers mapped onto
#: the engine's DST-aware session names — ASIAN_LONDON has no engine
#: equivalent, it is a boundary point, not a bucket, so it is dropped).
DEFAULT_SESSION_MULTIPLIERS: dict[str, float] = {
    "asia": 0.8,
    "london": 1.0,
    "overlap": 1.2,   # LONDON_NY
    "newyork": 1.1,   # NY
    "off": 0.7,       # NY_CLOSE
    "unknown": 1.0,
}
#: Friday late-close hour, America/New_York wall clock — no new
#: base entries at/after this.  15:00 ET is 20:00Z in winter (the
#: owner's original fixed-UTC cutoff, two hours before the 17:00 ET
#: weekly close) and 19:00Z in summer, so the two-hour buffer holds
#: year-round instead of shrinking to one hour under EDT.
DEFAULT_FRIDAY_CLOSE_HOUR = 15


@dataclass(frozen=True)
class EntryGateConfig:
    max_daily_trades: int = 0   # 0 = unlimited (owner's default)
    max_hourly_trades: int = 0  # 0 = unlimited (owner's default)
    loss_cooldown_sec: float = 300.0  # owner's 300s
    win_cooldown_sec: float = 0.0
    # Retention window for placed-order (setup, trigger) records —
    # memory hygiene only.  It is NOT a refusal window: a setup
    # that re-forms under a NEW trigger trades again inside it
    # (survey finding 1.9 — the old fingerprint TTL refused that
    # re-form as a "duplicate").
    fingerprint_ttl_sec: float = 3600.0


# Cyrillic/Greek lookalikes folded to Latin (exec7c): a
# homoglyph identity ("hоt_scalp", "truе") was a second
# identity for one setup/trigger/word.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u03bf": "o", "\u03b1": "a", "\u043d": "h",
    "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u0454": "e", "\u0455": "s",
    "\u04bb": "h",
    "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h",
    "\u041e": "o", "\u0420": "p", "\u0421": "c",
    "\u0422": "t", "\u0425": "x",
}


_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}


def _leet_fold(decomposed: str) -> str:
    """Leet digits/symbols inside a word are that word
    (exec9c: "h0t_scalp" / "tr1gger" were fresh identities
    that re-fired dedup).  A leet char folds only in word
    position — preceded by a letter and not followed by a
    digit, or followed by a letter at a word start — so
    numeric identities (day/hour buckets, "t-1") keep their
    digits and the fold is idempotent."""
    # Fixpoint (exec9c): "S1@T1" folds @ only after 1->i
    # lands; a non-idempotent canon drifts in state sanitize
    # and refunds dedup/caps.
    for _pass in range(4):
        folded = _leet_fold_once(decomposed)
        if folded == decomposed:
            break
        decomposed = folded
    return decomposed


def _leet_fold_once(decomposed: str) -> str:
    out = []
    for i, c in enumerate(decomposed):
        if c in _LEET:
            prev = decomposed[i - 1] if i else ""
            nxt = decomposed[i + 1] if i + 1 < len(decomposed) \
                else ""
            if (prev.isalpha() and not nxt.isdigit()) or \
                    (nxt.isalpha()
                     and not (prev.isalpha() or prev.isdigit())):
                c = _LEET[c]
        out.append(c)
    return "".join(out)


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
    chr(0x2800 + v): c for c, v in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
# Forged-authority prefixes/suffixes in canon form (the
# i->l fold applied): official_hot_scalp is hot_scalp
# wearing authority dress, never a second identity.
_AUTHORITY15 = (
    "offlclal", "verlfled", "genulne", "actual",
    "authorltatlve", "certlfled", "canonlcal",
    "trusted", "authentlc", "deflnltlve",
    # Sizing16b: the feed16a/_dissent synonyms in canon
    # form — approved_/validated_/true_/real_ twins were
    # second identities that re-fired dedup and hid caps.
    "approved", "valldated", "authorlsed", "authorlzed",
    "attested", "endorsed", "sanctloned", "legltlmate",
    "leglt", "offlclally", "true", "real",
    # Round17 synonyms in canon form (sizing17b).
    "accepted", "ratlfled", "llcensed", "reglstered",
    "notarlzed", "wltnessed", "sealed", "stamped",
    # Round18 synonyms in canon form (sizing18b).
    "decreed", "ordalned", "blessed", "anolnted", "canonlzed", "enshrlned",
    "promulgated", "gazetted", "counterslgned", "sworn", "underwrltten",
    "guaranteed", "warranted", "crowned", "enthroned", "lnltlalled",
    "pledged", "bonded",
    # Round19 synonyms in canon form (sizing19b).
    "mandated", "commlssloned", "lnaugurated", "proclalmed", "chartered",
    "credentlaled", "legltlmlzed", "legltlmlsed", "concluslve",
    "lrrevocable", "blndlng", "soverelgn", "supreme", "lmperlal",
    "consecrated", "sanctlfled", "empowered", "deslgnated", "appolnted",
    "declared", "hallowed", "exalted", "entrusted", "delegated")
_AUTHORITY_PLAIN16 = frozenset((
    "official", "authoritative", "verified", "certified",
    "canonical", "true", "real", "actual", "genuine",
    "trusted", "definitive", "authentic", "approved",
    "validated", "authorised", "authorized", "attested",
    "endorsed", "sanctioned", "legitimate", "legit",
    "officially", "accepted", "ratified", "licensed",
    "registered", "notarized", "witnessed", "sealed",
    "stamped",
    "decreed", "ordained", "blessed", "anointed", "canonized", "enshrined",
    "promulgated", "gazetted", "countersigned", "sworn", "underwritten",
    "guaranteed", "warranted", "crowned", "enthroned", "initialled",
    "pledged", "bonded",
    "mandated", "commissioned", "inaugurated", "proclaimed", "chartered",
    "credentialed", "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign", "supreme", "imperial",
    "consecrated", "sanctified", "empowered", "designated", "appointed",
    "declared", "hallowed", "exalted", "entrusted", "delegated"))
_MORSE16 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}
_ATBASH16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_ROT13_16 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "nopqrstuvwxyzabcdefghijklm")


# Round17 seam dress (sizing17b): comma/space/semicolon/
# pipe/mixed seams chunked around b85/a85/uu/b64/hex/b32
# bodies (strip-one-separator beside an intrinsic separator
# char, double/mixed-codec dress) respelled stems, authority
# and secret assignments past every round16 decode.  Seam
# positions only, canonical re-encode downstream, so honest
# comma prose and telemetry spawn no reading that binds.
def _combinations17(items, size):
    if size == 0:
        yield ()
        return
    for i in range(len(items) - size + 1):
        for rest in _combinations17(
                items[i + 1:], size - 1):
            yield (items[i],) + rest


def _dechunk17(body):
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


def _inner17(text):
    """Case-preserved canonical decodings (sizing17b):
    the inner blob of double dress is recovered before
    any folding loses base64 case.  Canonical re-encode
    only; honest words decode to gibberish binding no
    sizing vocabulary."""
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
                (base64.b85decode, base64.b85encode),
                (base64.a85decode, base64.a85encode)):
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
            raw = binascii.a2b_uu(cand)
            word = raw.decode("ascii")
        except Exception:  # noqa: BLE001 - not uu
            raw = b""
        if raw and len(raw) <= 45 and binascii.b2a_uu(
                raw).decode().strip() == cand \
                and word.isprintable() and word not in out:
            out.append(word)
        body = cand.rstrip("=")
        for decoder, encoder, form, pad in (
                (base64.b64decode, base64.b64encode, body, 4),
                (base64.b32decode, base64.b32encode,
                 body.upper(), 8),
                (base64.b32hexdecode, base64.b32hexencode,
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



def _transform_readings16(text):
    """Rot13/reversed/atbash/caesar readings of a word
    dress (sizing16b), bounded to word-shaped text."""
    low = text.strip().casefold()
    if not 4 <= len(low) <= 128 or not all(
            c.isalpha() or c in "_ " for c in low):
        return set()
    out = {low.translate(_ROT13_16), low[::-1],
           low.translate(_ATBASH16)}
    for shift in range(1, 26):
        out.add("".join(
            chr((ord(c) - 97 - shift) % 26 + 97)
            if c.isalpha() else c for c in low))
    return out


def _morse_reading16(text):
    norm = text.translate(str.maketrans({
        "·": ".", "•": ".", "∙": ".",
        "−": "-", "–": "-", "—": "-"}))
    tokens = [t for t in re.split(r"[\s/|;:,¦｜]+", norm)
              if t]
    if len(tokens) >= 2 and all(
            t in _MORSE16 for t in tokens):
        return "".join(_MORSE16[t] for t in tokens)
    return None


def _puny_skeleton16(text):
    """Punycode label skeleton (sizing16b): xn--hotscalp-
    is hotscalp, xn--hotscalp-e6a is hotscalpü, the
    homoglyph label skeletons through confusables; the
    honest xn--mnchen-3ya skeletons to mnchen."""
    low = text.strip().casefold()
    if not low.startswith("xn--"):
        return None
    try:
        # Body punycode, not IDNA: xn--hotscalp- does not
        # IDNA round-trip, its body decodes plainly.
        decoded = low[4:].encode("ascii").decode(
            "punycode")
    except Exception:  # noqa: BLE001 - not punycode
        return None
    # Confusable skeleton first, ASCII projection drops
    # the -ova ü (sizing16b): xn--hotscalp-e6a is
    # hotscalp, never hotscalpu.
    folded = "".join(
        _CONFUSABLES.get(c, c) for c in decoded)
    skeleton = "".join(c for c in folded if c.isascii())
    return skeleton or None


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


def _decoded_word16(text):
    """Canonical encoded-word reading (sizing16b): uu /
    base85 / ascii85 / morse / punycode dress of a word
    identity, re-encode-verified so honest names never
    decode into a twin they are not."""
    plain = text.strip()
    if not plain or len(plain) > 512:
        return None
    # Sizing18 round18 identity dress: mixed/varying
    # seams, transform-of-encoded, codepoint,
    # doubled/skeleton/pig-latin, morse new
    # separators, authority-18 beside an entry stem
    # canonicalise to the identity they twin
    # (maxdailytrades/asia/hotscalp); honest
    # decreed_volume / sworn_session stand.
    _hit18 = _siz18_identity(plain)
    if _hit18 is not None:
        return _hit18
    # Round17 chunked/double dress (sizing17b): seam-
    # joined inner readings, canonical re-encode only.
    if any(c.isdigit() for c in plain) or any(
            c in ",;|/+=<>$&%#@!~`^()[]{}:*" for c in plain) \
            or (any(c.isupper() for c in plain)
                and any(c.islower() for c in plain)):
        for _word17 in _inner17(plain):
            for _deep17 in [_word17] + _inner17(_word17):
                if _deep17 and _deep17 != plain and all(
                        c.isalpha() or c in "_ "
                        for c in _deep17):
                    return _deep17
    if len(plain) > 128:
        return None
    morse = _morse_reading16(plain)
    if morse:
        return morse
    puny = _puny_skeleton16(plain)
    if puny and all(c.isalpha() or c in "_ "
                    for c in puny):
        # Sizing17b: homoglyph identity with an
        # underscore (xn--ht_scalp-nbh is hot_scalp)
        # canonicalises to the identity it dresses.
        return puny
    candidates = []
    try:
        raw = binascii.a2b_uu(plain.encode())
        if binascii.b2a_uu(raw).decode().strip() == plain:
            candidates.append(raw)
    except Exception:  # noqa: BLE001,S110 - not uu
        pass
    for decoder, encoder in (
            (base64.b85decode, base64.b85encode),
            (base64.a85decode, base64.a85encode)):
        try:
            raw = decoder(plain.encode())
            if encoder(raw).decode() == plain:
                candidates.append(raw)
        except Exception:  # noqa: BLE001,S110 - not encoded
            pass
    # Base64/hex segment dress (sizing16b).
    _stripped = plain.rstrip("=")
    if len(_stripped) >= 4 and all(
            c.isalnum() or c in "+/_-" for c in _stripped):
        try:
            raw = base64.urlsafe_b64decode(
                _stripped + "=" * (-len(_stripped) % 4))
            if base64.b64encode(raw).decode().rstrip("=") \
                    == _stripped or \
                    base64.urlsafe_b64encode(raw).decode(
                    ).rstrip("=") == _stripped:
                candidates.append(raw)
        except Exception:  # noqa: BLE001,S110 - not b64
            pass
    if len(plain) >= 8 and len(plain) % 2 == 0 and all(
            c in "0123456789abcdefABCDEF" for c in plain):
        try:
            candidates.append(bytes.fromhex(plain))
        except ValueError:
            pass
    for raw in candidates:
        try:
            word = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if word and word != plain and all(
                c.isalpha() or c in "_ " for c in word):
            return word
    return None


def _is_authority16(segment):
    """One segment wearing authority dress in any round16
    form (plain/synonym/transformed/encoded/NATO/morse)."""
    seg = segment.strip()
    if not seg:
        return False
    readings = {seg.casefold()}
    readings |= _transform_readings16(seg)
    decoded = _decoded_word16(seg)
    if decoded:
        readings.add(decoded.casefold())
    nato = _nato_reading15(seg)
    if nato:
        readings.add(nato.casefold())
    return bool(readings & _AUTHORITY_PLAIN16)


def _authority_stem16(text):
    """Stem beside a transformed/encoded authority
    segment (sizing16b): bssvpvny_hot_scalp and
    VQ_GAZ+2y5_max_daily_trades name their stem, never a
    second identity.  Every separator split is judged,
    so an encoded segment containing "_" still binds."""
    plain = text.strip()
    if len(plain) > 160:
        return None
    for cut, char in enumerate(plain):
        if char not in "_ " or cut == 0 \
                or cut == len(plain) - 1:
            continue
        left, right = plain[:cut], plain[cut + 1:]
        if _is_authority16(left) and right:
            return right
        if _is_authority16(right) and left:
            return left
    return None


class _pin_restore16:
    """Snapshot/restore module judges, vocab and cache
    around operator code (sizing16b): a clock, config
    descriptor, session callable or container iterator
    rebinding _canon_text/_AUTHORITY15 or poisoning the
    canon cache governed every later verdict.  Mutations
    never outlive the segment that ran them."""

    def __enter__(self):
        self._globals = dict(globals())
        self._mutables = [
            (self._globals[name], dict(self._globals[name]))
            for name in ("_CANON_TEXT_CACHE", "_CONFUSABLES",
                         "_LEET", "_NATO15", "_BRAILLE15")
            if type(self._globals.get(name)) is dict]
        self._classes = [
            (value, dict(vars(value)))
            for value in self._globals.values()
            if type(value) is type
            and value.__module__ == __name__]
        return self

    def __exit__(self, *exc):
        current = globals()
        for key in list(current):
            if key not in self._globals:
                del current[key]
        for key, value in self._globals.items():
            if current.get(key) is not value:
                current[key] = value
        for value, snap in self._mutables:
            try:
                if value != snap:
                    value.clear()
                    value.update(snap)
            except Exception:  # noqa: BLE001,S110
                pass
        for cls, snap in self._classes:
            try:
                for name in list(vars(cls)):
                    if name not in snap:
                        delattr(cls, name)
                for name, value in snap.items():
                    if vars(cls).get(name) is not value:
                        setattr(cls, name, value)
            except Exception:  # noqa: BLE001,S110
                pass
        return False


def _nato_reading15(text):
    """NATO-spelled identity reading (sizing15b): a run of
    >=2 NATO tokens ("hotel oscar tango scalp",
    "mike alfa xray daily trades") or a concatenated
    segmentation reads as the letters it spells; a lone
    desk word (delta/echo) stays itself."""
    tokens = [t for t in re.split(
        r"[^A-Za-z]+", text) if t]
    lowered = [t.casefold() for t in tokens]
    out = []
    i = 0
    changed = False
    while i < len(tokens):
        if lowered[i] in _NATO15:
            j = i
            while j < len(tokens) and lowered[j] in _NATO15:
                j += 1
            if j - i >= 2:
                out.append("".join(
                    _NATO15[t] for t in lowered[i:j]))
                changed = True
            else:
                out.append(tokens[i])
            i = j
        else:
            out.append(tokens[i])
            i += 1
    if changed:
        return " ".join(out)
    low = text.strip().casefold()
    if len(low) >= 9 and low.isalpha() and any(
            low.startswith(w) for w in _NATO15):
        states = {0: ""}
        for pos in range(len(low)):
            letters = states.get(pos)
            if letters is None:
                continue
            for word, letter in _NATO15.items():
                if low.startswith(word, pos):
                    states[pos + len(word)] = letters + letter
        joined = states.get(len(low))
        if joined and len(joined) >= 3:
            return joined
    return None


#: perf21c: _canon_text is a pure function of the stored
#: text; fingerprint/session checks re-canonicalised the
#: same playbook/session words per candidate.  Bounded
#: cache keyed on the exact plain text.
_CANON_TEXT_CACHE: dict = {}
import hashlib as _hashlib17
import secrets as _secrets17

_CANON_SEAL17 = _secrets17.token_bytes(32)


def _canon_seal17(key, value, _seal=_CANON_SEAL17,
                  _blake=_hashlib17.blake2b):
    # Sealed per-process cache (sizing17b): a planted
    # plain/old-checksum canon entry recomputes, never
    # widens identity past dedup/caps.
    return _blake(repr(key).encode()
                  + repr(value).encode(),
                  digest_size=16, key=_seal).digest()


def _canon_text(text: str) -> str:
    """One canonical identity spelling (exec7c): NFKD, format
    chars (zero-width, word joiner, soft hyphen, bidi
    controls, variation selectors) and combining marks
    stripped, homoglyphs and leet folded, casefolded,
    whitespace / underscore / hyphen separators removed —
    respellings of one identity dedupe, never re-arm."""
    # Fixpoint over the WHOLE transform, not just the leet
    # fold (battery53): separator removal puts a digit in
    # word position ("hs-1" -> "hs1" -> "hsl" on re-canon),
    # so a one-pass canon was not idempotent and
    # _sanitize_state drifted stored identities away from
    # the check side — same-thesis revalidation (Step 17)
    # refused as a stranger.  Each pass only removes chars
    # or folds leet/i to letters, so this terminates.
    _plain = str.__str__(text)
    _cache_key = _plain if len(_plain) <= 256 else None
    if _cache_key is not None:
        _cached = _CANON_TEXT_CACHE.get(_cache_key)
        if type(_cached) is tuple and len(_cached) == 2 \
                and _cached[1] == _canon_seal17(
                    _cache_key, _cached[0]):
            return _cached[0]
    # Enclosed-alphanumeric letters with no NFKD fold
    # (sizing14b): negative-circled / negative-squared /
    # regional / parenthesized spellings were fresh
    # identities that re-fired dedup, hid a config cap twin
    # and oversized a session past its tighter twin.
    # Round16 dress (sizing16b): a uu/base85/morse/
    # punycode identity, or a transformed/encoded
    # authority segment beside the stem, canonicalises
    # to the identity it dresses — never a second one.
    for _ in range(3):
        _reading = _decoded_word16(_plain) \
            or _authority_stem16(_plain)
        if not _reading or _reading == _plain:
            break
        _plain = _reading
    _nato = _nato_reading15(_plain)
    if _nato is not None:
        _plain = _nato
    _enclosed = []
    for _c in _plain:
        # Braille identity dress (sizing15b).
        _c = _BRAILLE15.get(_c, _c)
        for _base in (0x249C, 0x1F110, 0x1F130, 0x1F150,
                      0x1F170, 0x1F1E6):
            if _base <= ord(_c) < _base + 26:
                _c = chr(ord("a") + ord(_c) - _base)
                break
        _enclosed.append(_c)
    current = unicodedata.normalize(
        "NFKD", "".join(_enclosed))
    for _pass in range(8):
        decomposed = _leet_fold(current)
        kept = []
        for c in decomposed:
            if unicodedata.category(c) in ("Cf", "Mn", "Me"):
                continue
            c = _CONFUSABLES.get(c, c)
            # Chunk separators (sizing15b): hot.scalp /
            # hot/scalp / hot:scalp / hot;scalp / hot|scalp
            # are hot_scalp, never a second identity.
            if c.isspace() or c in "_-./:;|":
                continue
            kept.append(c)
        # i/l are one letter in identity space (exec9c:
        # "fa1se"/"hot_sca1p" leet for false/hot_scalp).
        folded = "".join(kept).casefold().replace("i", "l")
        # Forged-authority dress (sizing15b) strips to the
        # identity it claims authority over.  Longest
        # first (sizing16b): officially must strip whole,
        # not as official + "ly".
        for _auth in sorted(_AUTHORITY15, key=len,
                            reverse=True):
            if folded.startswith(_auth) \
                    and len(folded) > len(_auth) + 1:
                folded = folded[len(_auth):]
                break
            if folded.endswith(_auth) \
                    and len(folded) > len(_auth) + 1:
                folded = folded[:-len(_auth)]
                break
        if folded == current:
            if _cache_key is not None:
                if len(_CANON_TEXT_CACHE) >= 4096:
                    _CANON_TEXT_CACHE.clear()
                _CANON_TEXT_CACHE[_cache_key] = (
                    folded,
                    _canon_seal17(_cache_key, folded))
            return folded
        current = folded
    if _cache_key is not None:
        if len(_CANON_TEXT_CACHE) >= 4096:
            _CANON_TEXT_CACHE.clear()
        _CANON_TEXT_CACHE[_cache_key] = (
            current, _canon_seal17(_cache_key, current))
    return current


_B85_ALPHABET = frozenset(
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~")


def _decoded_text_variants(text: str, _depth=0) -> set:
    """Texts an encoded twin key could be hiding
    (sizing14b): base85/ascii85/base64/base32/UTF-7/
    punycode spellings of a session or config field name
    were unknown keys — a tighter session twin was ignored
    and a cap twin read as missing (unlimited).  Only ever
    matched against known field/session names, so a decode
    landing on one can only fail closed."""
    plain = str.__str__(text)
    out = {plain}
    if len(plain) > 128:
        return out
    # Braille / NATO dress (sizing15b).
    if any(c in _BRAILLE15 for c in plain):
        out.add("".join(_BRAILLE15.get(c, c) for c in plain))
    _nato = _nato_reading15(plain)
    if _nato is not None:
        out.add(_nato)
    # Round16 dress (sizing16b): uu/morse/punycode-skeleton
    # readings, rot13/reversed/atbash/caesar transforms,
    # and the stem beside a transformed/encoded authority
    # segment.  Only ever matched against known names.
    _decoded16 = _decoded_word16(plain)
    if _decoded16:
        out.add(_decoded16)
    _hit18 = _siz18_identity(plain)
    if _hit18 is not None:
        out.add(_hit18)
        # Double dress: the inner blob decodes again.
        _deep17 = _decoded_word16(_decoded16)
        if _deep17:
            out.add(_deep17)
    out |= _transform_readings16(plain)
    if _depth < 2:
        _stem16 = _authority_stem16(plain)
        if _stem16:
            out.add(_stem16)
            out |= _decoded_text_variants(
                _stem16, _depth=_depth + 1)
    if not plain.isascii():
        return out
    compact = "".join(plain.split())
    # Chunked encoded dress (sizing15b): separators
    # _ . / : ; | inside the blob join before decoding;
    # hex dress decodes too.
    joined = re.sub(r"[\s\-_\/.:;|,]+", "", plain)
    candidates = []
    if joined and joined != compact:
        # The joined form decodes in its own right; the
        # original compact keeps its own decodes (a base85
        # blob legitimately contains _ ; | characters).
        out |= _decoded_text_variants(joined)
    if len(joined) >= 6 and len(joined) % 2 == 0 and \
            re.fullmatch(r"[0-9a-fA-F]+", joined):
        try:
            candidates.append(
                bytes.fromhex(joined).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if "+" in plain:
        try:
            candidates.append(
                plain.encode("ascii").decode("utf-7"))
        except (ValueError, UnicodeDecodeError):
            pass
    if "-" in plain:
        _puny = plain[4:] if plain.lower().startswith(
            "xn--") else plain
        try:
            candidates.append(
                _puny.encode("ascii").decode("punycode"))
        except (ValueError, UnicodeDecodeError):
            pass
    if 4 <= len(compact) <= 128 and all(
            c in _B85_ALPHABET for c in compact):
        try:
            candidates.append(
                base64.b85decode(compact).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if 4 <= len(compact) <= 128 and all(
            33 <= ord(c) <= 117 for c in compact):
        try:
            candidates.append(
                base64.a85decode(compact).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    stripped = compact.rstrip("=")
    if len(stripped) >= 4 and len(stripped) % 4 != 1 \
            and all(c.isalnum() or c in "+/_-"
                    for c in stripped):
        try:
            candidates.append(base64.urlsafe_b64decode(
                stripped + "=" * (-len(stripped) % 4)
            ).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    upper = compact.upper()
    if len(upper) >= 8 and all(
            c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567="
            for c in upper):
        try:
            candidates.append(base64.b32decode(
                upper + "=" * (-len(upper) % 8)
            ).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if len(upper) >= 8 and all(
            c in "0123456789ABCDEFGHIJKLMNOPQRSTUV="
            for c in upper):
        try:
            candidates.append(base64.b32hexdecode(
                upper + "=" * (-len(upper) % 8)
            ).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    for cand in candidates:
        if cand and len(cand) <= 128 and all(
                c.isalnum() or c in "_- " for c in cand):
            out.add(cand)
    return out


def _stored_float(value) -> float | None:
    """Stored numeric value or None (exec7c lying subclass:
    a cap storing 1 while claiming 0 read as unlimited)."""
    if isinstance(value, (bool, str, bytes)):
        return None
    try:
        if isinstance(value, float):
            v = float.__float__(value)
        elif isinstance(value, int):
            v = float(int.__int__(value))
        else:
            return None
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return v if math.isfinite(v) else None


def _finite_nonneg(value, default: float) -> float:
    v = _stored_float(value)
    return v if v is not None and v >= 0 else default


_MISSING = object()
_UNREADABLE16 = object()


def _container_entries(value):
    """Stored (key, value) entries of a container dress
    (sizing15b): dict / mappingproxy / ChainMap (every
    map — conflicting twins all judge, the tighter
    governs) / deque-or-list of pairs.  None when the
    value is not such a container; bounded.  A lying or
    raising container (sizing16b) reads its STORED
    entries or the unreadable sentinel — never an empty
    book that refunds a cap, never a crash; iterator
    consumption is operator code under pin/restore."""
    try:
        if isinstance(value, dict):
            return list(dict.items(value))[:256]
        if type(value).__name__ == "mappingproxy":
            return list(value.items())[:256]
        if type(value).__name__ == "ChainMap":
            out = []
            maps = object.__getattribute__(value, "maps")
            if isinstance(maps, list):
                maps = list(list.__iter__(maps))[:16]
            else:
                with _pin_restore16():
                    maps = list(maps)[:16]
            for m in maps:
                entries = _container_entries(m)
                if entries is _UNREADABLE16:
                    return _UNREADABLE16
                if entries:
                    out.extend(entries)
            return out[:256]
        from collections import deque as _deque_type
        if isinstance(value, (_deque_type, list, tuple)):
            # Stored iteration: a deque/list subclass whose
            # __iter__ lies about its entries.
            base = next(
                b for b in (list, tuple)
                if isinstance(value, b)) \
                if isinstance(value, (list, tuple)) else None
            if base is not None:
                items = list(base.__iter__(value))[:256]
            else:
                from collections import deque as _deque
                items = list(_deque.__iter__(value))[:256]
            if all(isinstance(item, (list, tuple))
                   and len(item) == 2 for item in items):
                return [(item[0], item[1]) for item in items]
            return _UNREADABLE16
        if hasattr(value, "__next__") \
                and hasattr(value, "__iter__"):
            with _pin_restore16():
                items = []
                for item in value:
                    items.append(item)
                    if len(items) > 256:
                        break
            if all(isinstance(item, (list, tuple))
                   and len(item) == 2 for item in items):
                return [(item[0], item[1])
                        for item in items[:256]]
            return _UNREADABLE16
    except Exception:  # noqa: BLE001 - unreadable container
        return _UNREADABLE16
    return None


def _cfg_field(cfg, name):
    """Config field or _MISSING; a raising property is present-
    but-unreadable (None), never an AttributeError (size4c).
    A respelled twin field (exec9c: ``max_daily_trade5``) is
    present-but-unreadable too — reading it as missing made
    the cap unlimited; beside the exact field it is an
    ambiguous twin and likewise unreadable."""
    # Container config (sizing15b): a mappingproxy /
    # ChainMap / deque-of-pairs config stated its caps
    # where getattr never looked — unreadable twin caps
    # bind tight, an exact stated cap governs.
    entries = _container_entries(cfg)
    if entries is _UNREADABLE16:
        return None
    if entries is not None:
        canon = _canon_text(name)
        exact = _MISSING
        for key, value in entries:
            if not isinstance(key, str):
                continue
            if key == name:
                exact = value
            elif canon in {
                    _canon_text(variant)
                    for variant in
                    _decoded_text_variants(key)}:
                return None
        return exact
    try:
        with _pin_restore16():
            stored = vars(cfg)
    except Exception:  # noqa: BLE001 - no stored fields
        stored = None
    canon = _canon_text(name)
    if isinstance(stored, dict):
        for key in list(dict.keys(stored)):
            if isinstance(key, str) and key != name \
                    and canon in {
                        _canon_text(variant)
                        for variant in
                        _decoded_text_variants(key)}:
                return None
    # Descriptor twin (sizing15b): a class property named
    # official_max_daily_trades / chunked / NATO / braille
    # beside the exact field was never read.
    for klass in type(cfg).__mro__:
        if klass in (object, EntryGateConfig):
            continue
        for key in list(vars(klass))[:128]:
            if isinstance(key, str) and key != name \
                    and not key.startswith("__") \
                    and canon in {
                        _canon_text(variant)
                        for variant in
                        _decoded_text_variants(key)}:
                return None
    try:
        # Descriptor getter is operator code (sizing16b):
        # rebinding the judges/vocab mid-read never
        # outlives the read.
        with _pin_restore16():
            return getattr(cfg, name, _MISSING)
    except Exception:  # noqa: BLE001 - unreadable config field
        return None


def _cap_value(value) -> int:
    """Trade-count cap: 0 = unlimited is the owner's explicit
    setting, so a fractional cap must never TRUNCATE to it —
    max_daily_trades=0.5/0.9 int()-truncated to 0 and silently
    disabled the cap (exec3).  A positive fractional cap rounds
    UP to the next whole trade (the nearest enforceable cap).
    A PRESENT but unreadable cap (NaN/inf/negative/bool/str)
    is not the owner's explicit 0: it fell back to unlimited
    and the cap silently vanished (size4c) — it now reads as
    the tightest enforceable cap, 1.  Only a missing field
    (object() config) keeps the unlimited default."""
    if value is _MISSING:
        return 0
    v = _stored_float(value)
    if v is None or v < 0:
        return 1
    return math.ceil(v) if v > 0 else 0


def _cooldown_value(value, default: float,
                    unreadable: float) -> float:
    if value is _MISSING:
        return default
    v = _finite_nonneg(value, -1.0)
    return v if v >= 0 else unreadable


def _sanitize_config(cfg) -> EntryGateConfig:
    """Degenerate config falls back to defaults, never fail-open:
    a NaN cooldown/TTL/cap compared False everywhere and silently
    disabled the gate it was meant to enforce.  A non-config cfg
    (EntryGate(object())) reads as all-defaults via getattr,
    never an AttributeError in the order path (exec3)."""
    d = EntryGateConfig()
    _ttl_raw = _cfg_field(cfg, "fingerprint_ttl_sec")
    ttl = _finite_nonneg(
        None if _ttl_raw is _MISSING else _ttl_raw,
        d.fingerprint_ttl_sec)
    return EntryGateConfig(
        max_daily_trades=_cap_value(
            _cfg_field(cfg, "max_daily_trades")),
        max_hourly_trades=_cap_value(
            _cfg_field(cfg, "max_hourly_trades")),
        loss_cooldown_sec=_cooldown_value(
            _cfg_field(cfg, "loss_cooldown_sec"),
            d.loss_cooldown_sec, d.loss_cooldown_sec),
        # Present-but-unreadable win cooldown read as the 0s
        # default — immediate re-entry after a win (size4c);
        # unreadable takes the loss cooldown, the safe side.
        win_cooldown_sec=_cooldown_value(
            _cfg_field(cfg, "win_cooldown_sec"),
            d.win_cooldown_sec, d.loss_cooldown_sec),
        # TTL is retention hygiene: cap it so a huge finite TTL
        # cannot retain fingerprints (memory) forever.
        fingerprint_ttl_sec=min(ttl, 7 * 86400.0)
        if ttl > 0 else d.fingerprint_ttl_sec)


def _bounded_identity(text: str) -> str:
    if len(text) <= 1024:
        return text
    digest = hashlib.sha256(text.encode("utf-8", "replace"))
    return f"{text[:1000]}#{digest.hexdigest()[:16]}"


def _identity_key(value) -> str:
    """Setup/trigger identity as one canonical string on BOTH
    the record and check sides.  Exec7c: homoglyph, word-
    joiner, soft-hyphen, combining-mark, case and separator
    respellings were fresh identities — a respelled trigger
    re-fired the dedup and lifted the loss cooldown as a
    "new event".  Stored text only; a non-str/non-number
    identity is unreadable WITHOUT invoking its __str__
    (a hostile hook mutated gate state mid-check)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "<unreadable:bool>"
    if isinstance(value, (int, float)):
        v = _stored_float(value)
        if v is None:
            return f"<unreadable:{type(value).__name__}>"
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return repr(v)
    if not isinstance(value, str):
        return f"<unreadable:{type(value).__name__}>"
    if not str.__str__(value):
        return ""
    return _bounded_identity(_canon_text(value))


def _fingerprint_key(value) -> str:
    return _identity_key(value)


def _state_identity_key(value) -> str:
    """Re-canonicalize a STORED identity (battery53): the
    unreadable sentinel is already canonical — running it
    through _canon_text again drifted "<unreadable:list>"
    to "<unreadable:llst>" (i->l fold), so the recorded
    duplicate never matched the check-side sentinel and
    the same unhashable trigger re-fired."""
    if isinstance(value, str) \
            and str.__str__(value).startswith("<unreadable:") \
            and str.__str__(value).endswith(">"):
        return str.__str__(value)
    return _identity_key(value)


def _identity_variants16(identity: str) -> set:
    """Transform readings of a canonical identity
    (sizing16b): rot13/reversed/atbash/caesar dress of
    one fingerprint/trigger is that identity, judged by
    variant intersection on BOTH sides — a one-sided
    representative cannot commute the i/l fold with a
    caesar shift, intersection can."""
    if not identity or len(identity) > 256:
        return {identity}
    out = {identity}
    bases = (identity, identity[::-1],
             identity.translate(_ATBASH16),
             identity.translate(_ATBASH16)[::-1])
    for base in bases:
        for shift in range(26):
            out.add("".join(
                chr((ord(c) - 97 - shift) % 26 + 97)
                if "a" <= c <= "z" else c
                for c in base).replace("i", "l"))
    return out


def _identity_match16(left: str, right: str) -> bool:
    if not left or not right:
        return left == right
    if left == right:
        return True
    return bool(_identity_variants16(left)
                & _identity_variants16(right))


def _fingerprint_name16(canon: str) -> str:
    """Stable fingerprint name (sizing16b): the orbit
    minimum over transform dress, iterated to a
    fixpoint so re-canonicalising the name is itself;
    short names keep their canon spelling."""
    if len(canon) < 6 or not canon.isalpha():
        return canon
    current = canon
    for _ in range(8):
        variants = _identity_variants16(current)
        stripped = []
        for variant in variants:
            for auth in sorted(_AUTHORITY15, key=len,
                               reverse=True):
                if variant.startswith(auth) \
                        and len(variant) > len(auth) + 1:
                    stripped.append(variant[len(auth):])
                    break
                if variant.endswith(auth) \
                        and len(variant) > len(auth) + 1:
                    stripped.append(variant[:-len(auth)])
                    break
        nxt = min(stripped) if stripped else min(variants)
        if nxt == current:
            return current
        current = nxt
        if len(current) < 6 or not current.isalpha():
            return current
    return current


def _trading_day_key(now: float) -> str:
    """Daily-cap bucket: the NY trading day ``now`` belongs to.

    UTC midnight falls mid-session (one hour after the Sunday
    open in winter), so a UTC-date bucket refunded the daily
    cap mid-trading-day and split Sunday evening across two
    buckets (dayroll lane 2026-12-13 — the risk guard's halt
    had the same shape, monday2 lane).  A degenerate epoch
    (out of datetime range) reads as its own bucket, never a
    guessed day shared with real trades."""
    try:
        day = trading_day(
            datetime.fromtimestamp(now, tz=timezone.utc))
    except (OverflowError, OSError, ValueError):
        day = None
    return day.isoformat() if day is not None else f"bad:{now!r}"


def _valid_now(now) -> bool:
    # bool is not a clock; a finite-but-absurd epoch (1e308)
    # crashed datetime.fromtimestamp in check/record — the
    # gate's clock must be a real, representable instant.
    stored = _stored_float(now)
    if stored is None:
        return False
    try:
        datetime.fromtimestamp(stored, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return False
    return True


class EntryGate:
    """Pacing gate for new base entries.  Clock-injectable."""

    def __init__(self, cfg: EntryGateConfig | None = None, *,
                 clock=None):
        self.cfg = _sanitize_config(
            cfg if cfg is not None else EntryGateConfig())
        self._clock = clock or time.time
        self._day_counts: dict[str, int] = {}
        self._hour_counts: dict[str, int] = {}
        self._last_close_at: float | None = None
        self._last_close_won: bool = False
        # Step 17 (rulings 2026-10-30 §5): WHICH setup closed and
        # on which trigger — the identity the flat cooldown used
        # to throw away.  A same-thesis revalidation claim is
        # checked against these.
        self._last_close_setup_key: str = ""
        self._last_close_trigger_key: str = ""
        # Placed orders, keyed by (setup fingerprint, trigger
        # event): the dedup guards the EVENT, not the levels.  A
        # record with an empty trigger is an identity-less
        # placement — it guards the fingerprint alone.
        self._fingerprints: dict[tuple[str, str], float] = {}
        # Monotonic guard (exec3): the latest clock read ever
        # seen.  A backward clock jump must never prune the
        # day/hour counts or fingerprints it already recorded —
        # jump forward past midnight, jump back, and the daily
        # cap was refunded.  Effective time never goes backward.
        self._max_seen: float | None = None
        # Unreadable gate state (sizing16b) is sticky:
        # a raising/lying container replaced by a clean
        # book must not refund the cap/dedup it hid.
        self._state_unreadable16 = False

    def _effective_now(self, now: float) -> float:
        if self._max_seen is None or now > self._max_seen:
            self._max_seen = now
        return self._max_seen

    def _future_poison(self, now: float) -> bool:
        # Exec5: one far-future check (future tick / miscalibrated
        # server offset) advanced _max_seen forever, refunding
        # cap/cooldown/dedup for all real-time entries.  A clock
        # read beyond the injected wall clock + skew (broker
        # server offsets are hours, never days) is bad_clock and
        # must not advance monotonic state.
        # Callback dissent (sizing15b): the injected clock
        # is operator code — a clock flipping cfg / counts /
        # fingerprints mid-check refunded the cap and the
        # dedup it was asked to time.  Snapshot the gate
        # facts and restore them whatever the clock did.
        def _stored_copy(value):
            # Stored entries only (sizing16b): dict() on a
            # raising dict subclass crashed the check.
            if isinstance(value, dict):
                return dict(dict.items(value))
            return value

        _snap = (
            self.cfg,
            _stored_copy(self._day_counts),
            _stored_copy(self._hour_counts),
            _stored_copy(self._fingerprints),
            self._last_close_at, self._last_close_won,
            self._last_close_setup_key,
            self._last_close_trigger_key, self._max_seen)
        try:
            # Clock is operator code (sizing16b): judge/
            # vocab/cache rebinding never outlives it.
            with _pin_restore16():
                wall = self._clock()
        except Exception:  # noqa: BLE001 - junk injected clock
            return False
        finally:
            (self.cfg, self._day_counts, self._hour_counts,
             self._fingerprints, self._last_close_at,
             self._last_close_won, self._last_close_setup_key,
             self._last_close_trigger_key,
             self._max_seen) = _snap
        return _valid_now(wall) and _stored_float(now) is not None \
            and _stored_float(now) > _stored_float(wall) + 48 * 3600

    def _record_now(self, now) -> float:
        # Exec5: record_open/close with a NaN clock silently
        # dropped the placement/loss — same trigger re-fired.
        # Fall back to last seen / wall clock so the record lands.
        if _valid_now(now) and not self._future_poison(now):
            return self._effective_now(_stored_float(now))
        if self._max_seen is not None:
            return self._max_seen
        try:
            with _pin_restore16():
                wall = self._clock()
        except Exception:  # noqa: BLE001
            wall = None
        return self._effective_now(_stored_float(wall)) \
            if _valid_now(wall) else 0.0

    # ------------------------------------------------------------ check
    def check_new_entry(self, now: float, fingerprint: str, *,
                        setup_key: str = "",
                        trigger_key: str = "",
                        ) -> tuple[bool, str]:
        """(ok, reason) — reason is "" when ok, else the gate name.

        Step 17: when the flat cooldown would refuse, a
        same-thesis REVALIDATION claim lifts it — the caller
        presents the candidate's parent setup identity
        (``setup_key``) and its own trigger-event identity
        (``trigger_key``); the lift requires the setup to be the
        one whose trade just closed and the trigger to be a NEW
        event (a re-fire of the same trigger keeps the closed
        trade's trigger_key and stays refused).  A lifted check
        returns (True, "revalidated") so the caller can journal
        the lift; caps are never lifted.  The fingerprint dedup
        is per trigger event: it refuses only the same event
        re-firing — a NEW trigger at the same levels is a re-form
        (a second trade), never a duplicate, so the dedup never
        vetoes a revalidation claim (survey finding 1.9)."""
        if not _valid_now(now) or self._future_poison(now):
            return False, "bad_clock"
        now = self._effective_now(_stored_float(now))
        # Re-sanitize at use: config mutated after construction
        # (frozen dataclass or not) must not re-open a gate.
        self.cfg = cfg = _sanitize_config(self.cfg)
        fingerprint = _fingerprint_key(fingerprint)
        setup_key = _identity_key(setup_key)
        trigger_key = _identity_key(trigger_key)
        day = _identity_key(_trading_day_key(now))
        hour = _identity_key(datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H"))
        self._sanitize_state()
        self._prune(now, day, hour)
        if self._state_unreadable16:
            return False, "duplicate"
        if cfg.max_daily_trades > 0 and \
                self._day_counts.get(day, 0) >= cfg.max_daily_trades:
            return False, "cap_daily"
        if cfg.max_hourly_trades > 0 and \
                self._hour_counts.get(hour, 0) >= cfg.max_hourly_trades:
            return False, "cap_hourly"
        revalidated = False
        if self._last_close_at is not None:
            cd = cfg.win_cooldown_sec if self._last_close_won \
                else cfg.loss_cooldown_sec
            if cd > 0 and now - self._last_close_at < cd:
                if setup_key and trigger_key \
                        and _identity_match16(
                            setup_key,
                            self._last_close_setup_key) \
                        and self._last_close_trigger_key \
                        and not _identity_match16(
                            trigger_key,
                            self._last_close_trigger_key):
                    revalidated = True
                else:
                    return False, "cooldown"
        # Identity-less legs (order4a, per the dedup contract):
        # an empty-trigger record guards the fingerprint alone
        # against an empty-trigger check, and vice versa an
        # empty-trigger check cannot prove a new event against
        # a recorded trigger — exact-pair lookup let that
        # re-fire.  Symmetrically for an empty fingerprint.
        # A NAMED check leg after an identity-less record is
        # identifiable as a new event and passes (the pinned
        # contract); two named legs must both match — a new
        # trigger at the same levels is a re-form.
        for (rec_fp, rec_trigger), seen in \
                self._fingerprints.items():
            if now - seen >= cfg.fingerprint_ttl_sec:
                continue
            fp_match = _identity_match16(
                rec_fp, fingerprint) or not fingerprint
            trigger_match = _identity_match16(
                rec_trigger, trigger_key) or not trigger_key
            if fp_match and trigger_match:
                return False, "duplicate"
        return True, "revalidated" if revalidated else ""

    # ----------------------------------------------------------- record
    def record_open(self, now: float, fingerprint: str, *,
                    trigger_key: str = "") -> None:
        now = self._record_now(now)
        self.cfg = _sanitize_config(self.cfg)
        day = _identity_key(_trading_day_key(now))
        hour = _identity_key(datetime.fromtimestamp(
            now, tz=timezone.utc).strftime("%Y-%m-%dT%H"))
        self._sanitize_state()
        self._prune(now, day, hour)
        self._day_counts[day] = self._day_counts.get(day, 0) + 1
        self._hour_counts[hour] = self._hour_counts.get(hour, 0) + 1
        self._fingerprints[(_fingerprint_key(fingerprint),
                            _identity_key(trigger_key))] = now

    def record_close(self, now: float, won: bool, *,
                     setup_key: str = "",
                     trigger_key: str = "") -> None:
        now = self._record_now(now)
        self._last_close_at = now
        # won is True ONLY: won="false"/NaN/1 read truthy and
        # took the win cooldown (0s) after a loss — immediate
        # re-entry (exec3).  Anything not exactly True is a loss
        # for cooldown purposes, the conservative side.
        self._last_close_won = won is True
        # Step 17: remember the closed trade's parent setup +
        # trigger identity — the next same-thesis claim is
        # validated against them.  (The parent's risk history
        # itself lives in RiskGuards/RiskPool and is never reset
        # by anything here.)
        self._last_close_setup_key = _identity_key(setup_key)
        self._last_close_trigger_key = _identity_key(trigger_key)

    # ------------------------------------------------------------ prune
    def _sanitize_state(self) -> None:
        """Mutated gate state reads fail-closed (exec6c), and
        respelled state keys re-canonicalize (exec7c: a
        fingerprint stored under "fp\\u2060" or a day count
        under a respelled day key refunded the cap/dedup —
        the record side canonicalizes, so the state must
        too).  Hostile dict subclasses are snapshotted from
        stored items and replaced with plain dicts."""
        for name in ("_day_counts", "_hour_counts"):
            counts = getattr(self, name, None)
            # Container stored dissent (sizing15b): counts
            # behind mappingproxy / ChainMap / deque read
            # as no counts and refunded the cap.
            entries = _container_entries(counts)
            if entries is None or entries is _UNREADABLE16:
                if entries is _UNREADABLE16:
                    self._state_unreadable16 = True
                setattr(self, name, {})
                continue
            clean: dict[str, int] = {}
            for key, v in entries:
                canon = _identity_key(key) \
                    if isinstance(key, str) else ""
                if not canon:
                    continue
                if isinstance(v, bool) or not isinstance(v, int) \
                        or int.__int__(v) < 0:
                    val = 10 ** 9  # cap reached, never refunded
                else:
                    val = int.__int__(v)
                clean[canon] = max(clean.get(canon, 0), val)
            setattr(self, name, clean)
        fps = getattr(self, "_fingerprints", None)
        fp_entries = _container_entries(fps)
        if fp_entries is None or fp_entries is _UNREADABLE16:
            if fp_entries is _UNREADABLE16:
                self._state_unreadable16 = True
            self._fingerprints = {}
        else:
            clean_fps: dict[tuple[str, str], float] = {}
            for key, seen in fp_entries:
                if not (isinstance(key, tuple) and len(key) == 2):
                    continue
                canon = (_state_identity_key(key[0]),
                         _state_identity_key(key[1]))
                stamp = _stored_float(seen)
                if stamp is None or not _valid_now(stamp):
                    stamp = float("inf")  # never expires open
                prev = clean_fps.get(canon)
                clean_fps[canon] = stamp if prev is None \
                    else max(prev, stamp)
            self._fingerprints = clean_fps
        if self._last_close_at is not None:
            stamp = _stored_float(self._last_close_at)
            self._last_close_at = stamp \
                if stamp is not None and _valid_now(stamp) \
                else self._max_seen
        self._last_close_won = self._last_close_won is True
        self._last_close_setup_key = _state_identity_key(
            self._last_close_setup_key)
        self._last_close_trigger_key = _state_identity_key(
            self._last_close_trigger_key)
        if self._max_seen is not None:
            seen_max = _stored_float(self._max_seen)
            self._max_seen = seen_max \
                if seen_max is not None and _valid_now(seen_max) \
                else None

    def _prune(self, now: float, day: str, hour: str) -> None:
        for key in list(self._day_counts):
            if key != day:
                del self._day_counts[key]
        for key in list(self._hour_counts):
            if key != hour:
                del self._hour_counts[key]
        ttl = self.cfg.fingerprint_ttl_sec
        for key, seen in list(self._fingerprints.items()):
            if now - seen >= ttl:
                del self._fingerprints[key]


# ------------------------------------------------------------- fingerprint
def signal_fingerprint(playbook: str, direction: int, entry_ref: float,
                       invalidation: float) -> str:
    """Stable identity of a setup: same playbook + direction + levels
    (cent precision for XAUUSD).  The fingerprint names the SETUP,
    not the event — the trigger event is the caller's trigger_key,
    and the dedup keys on the pair: the same levels under a new
    trigger are a re-form, a second trade (survey finding 1.9)."""
    def _lvl(v) -> str:
        # Degenerate identity stays distinct (geo4b): every
        # junk shape collapsed to "invalid", so a NaN-geometry
        # setup and a string-geometry setup shared one
        # fingerprint and deduped against each other.  Numeric
        # junk keeps the pinned "invalid"; non-numeric shapes
        # carry their class (+ a digest for str/bytes values).
        if isinstance(v, bool):
            return "invalid:bool"
        if isinstance(v, (str, bytes)):
            raw = v.encode("utf-8", "replace") \
                if isinstance(v, str) else v
            digest = hashlib.sha256(raw).hexdigest()[:8]
            return f"invalid:{type(v).__name__}:{digest}"
        if v is None:
            return "invalid:none"
        f = _stored_float(v)
        if f is None:
            # Numeric magnitude keeps the pinned shape; a
            # lying subclass is judged on its stored value.
            if isinstance(v, (int, float)):
                return "invalid"
            return f"invalid:{type(v).__name__}"
        return f"{f:.3f}" if math.isfinite(f) \
            and 1e-4 <= f <= 1e7 else "invalid"

    def _pair(entry_v, inv_v) -> tuple[str, str]:
        # Epsilon geometry distinct (geo4b): entry 3700.004 /
        # stop 3699.996 (0.008 stop) and entry == stop both
        # rounded to 3700.00:3700.00 — one fingerprint for a
        # sub-cent stop and a zero stop.  When cent rounding
        # would erase a real difference, keep full precision.
        e_lvl, i_lvl = _lvl(entry_v), _lvl(inv_v)
        e_f, i_f = _stored_float(entry_v), _stored_float(inv_v)
        if e_f is None or i_f is None:
            return e_lvl, i_lvl
        if e_lvl != "invalid" and i_lvl != "invalid" \
                and e_f != i_f and f"{e_f:.3f}" == f"{i_f:.3f}":
            return repr(e_f), repr(i_f)
        return e_lvl, i_lvl
    # Exact int direction (size4c: a hostile __eq__ raised on
    # `direction in (1, -1)`; 1.0 read as BUY via ==).
    d = 0
    if isinstance(direction, int) \
            and not isinstance(direction, bool):
        iv = int.__int__(direction)
        d = iv if iv in (1, -1) else 0
    # Exec6c: respelled playbook (case/whitespace/zero-width/
    # fullwidth) was a second fingerprint for one setup.
    _name = _canon_text(playbook) if isinstance(playbook, str) \
        else ""
    # Transform dress (sizing16b) names the same setup:
    # the orbit-minimum name is dress-invariant.
    _name = _fingerprint_name16(_name)
    name = _name if 0 < len(_name) <= 128 else "invalid"
    e_lvl, i_lvl = _pair(entry_ref, invalidation)
    return f"{name}:{d:+d}:{e_lvl}:{i_lvl}"


# ------------------------------------------------------------ session / friday
def session_multiplier(
        now: datetime,
        multipliers: dict[str, float] | None = None) -> float:
    """Size multiplier for the session ``now`` falls in (DST-aware
    session names from ``reader.session_timeframes``).  Unknown
    sessions default to 1.0 (no-op); a missing map entry never
    sizes above 1.0 or above the session default (size4c); a
    SUPPLIED-but-unreadable multiplier for a known session falls
    back to that session's default — junk for "off" previously
    read 1.0, oversizing against the 0.7 off-hours default
    (exec3)."""
    # Container table dress (sizing15b): mappingproxy /
    # ChainMap / deque-of-pairs stated a tighter session
    # multiplier that read as the default table.
    _entries = _container_entries(multipliers)
    table = multipliers if isinstance(multipliers, dict) \
        else DEFAULT_SESSION_MULTIPLIERS
    if not isinstance(now, datetime):
        return 1.0  # unreadable clock: pinned no-op (exec2)
    try:
        session, _kz = session_of(now)
    except Exception:
        return 1.0
    fallback = DEFAULT_SESSION_MULTIPLIERS.get(session, 1.0)
    if _entries is _UNREADABLE16:
        return min(fallback, 1.0)
    try:
        # Hostile mapping protocol (size4c): a dict subclass
        # whose __contains__ raises is unreadable as a map —
        # its stored 0.5 for "off" must not size trades when
        # the map itself refuses membership questions.  The
        # probe's ANSWER is ignored (a lying False must not
        # hide a stored entry, exec7c); only a raise counts.
        if _entries is None:
            session in table  # noqa: B015 - hostility probe
        elif isinstance(multipliers, dict):
            session in multipliers  # noqa: B015 - probe
        # Stored items + canonical keys (exec7c): a respelled
        # session key or a lying mapping read as missing.
        # Canon-duplicate keys (exec9c: {"ASIA": 0.1,
        # "asia": 2.0} / leet twin) are one session wearing
        # two spellings — the minimum governs, never the
        # dict-order last writer oversizing the session.
        canon_table: dict[str, list] = {}
        for k, v in (_entries if _entries is not None
                     else list(dict.items(table))):
            if isinstance(k, str):
                # Encoded twin keys (sizing14b) join the
                # same session bucket; minimum governs.
                for variant in _decoded_text_variants(k):
                    canon_table.setdefault(
                        _canon_text(variant), []).append(v)
        present = _canon_text(session) in canon_table
        _raws = canon_table.get(_canon_text(session)) or []

        def _resolve(v):
            # Callback / descriptor multiplier (sizing15b):
            # a callable or descriptor stating 0.1 read as
            # unreadable and sized at the session default.
            for _ in range(4):
                if callable(v) and not isinstance(v, type):
                    # Operator code (sizing16b): judge/vocab
                    # rebinding never outlives the resolve.
                    with _pin_restore16():
                        v = v()
                elif hasattr(v, "__get__"):
                    with _pin_restore16():
                        v = v.__get__(None, type(v))
                else:
                    break
            return _stored_float(v)

        _vals = [_resolve(v) for v in _raws]
        raw_mult = min(_vals) if _vals and all(
            v is not None for v in _vals) else None
    except Exception:  # noqa: BLE001 - hostile mapping
        return min(fallback, 1.0)
    if not present:
        # Missing entry in a supplied map (size4c): read as the
        # 1.0 no-op even off-hours, oversizing against the 0.7
        # default.  Never above 1.0 on a missing entry, never
        # above the session default when that is tighter.
        return min(fallback, 1.0)
    mult = _stored_float(raw_mult)
    return min(mult, 2.0) if mult is not None and mult >= 0 \
        else fallback


def is_friday_close(now: datetime,
                    close_hour: int = DEFAULT_FRIDAY_CLOSE_HOUR) -> bool:
    """Late-session cutoff — no new base entries into a close
    the position would have to hold over.  Naive datetimes are
    UTC (repo convention).

    The ordinary case is Friday at/after ``close_hour``
    America/New_York (15:00 ET, two hours before the 17:00 ET
    weekly close).  Holiday early closes consult the market
    calendar's session close (``live.market_hours`` — feed4
    lane): on an early-close day (Dec 24 14:00, July observed
    13:00, Thanksgiving 15:00) the two-hour buffer runs from
    that close, whatever the weekday; a no-session Friday
    (Good Friday, Christmas) is closed all day; and the eve of
    a no-session Friday (Good Friday eve, Dec 31 into a Friday
    New Year) takes the Friday cutoff.  But the 18:00 ET reopen
    on a Mon-Thu holiday (New Year / Christmas) or Thanksgiving
    starts the NEXT session — entries then are not holding over
    that close, so the calendar-date cutoff must not refuse the
    whole reopened evening (battery30: Jan 1 21:42 ET refused).
    A degenerate clock fails CLOSED (True) — base read it False
    and let entries flow on garbage time."""
    try:
        from zoneinfo import ZoneInfo
        if not isinstance(now, datetime):
            return True
        # Stored fields (exec7c): a datetime subclass with
        # lying weekday()/hour properties claimed Friday.
        plain = datetime(
            datetime.year.__get__(now), datetime.month.__get__(now),
            datetime.day.__get__(now), datetime.hour.__get__(now),
            datetime.minute.__get__(now),
            datetime.second.__get__(now),
            datetime.microsecond.__get__(now),
            tzinfo=now.tzinfo)
        ts = plain if plain.tzinfo is not None \
            else plain.replace(tzinfo=timezone.utc)
        ts = ts.astimezone(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001 — degenerate clock, closed
        return True
    try:
        hour = int.__int__(close_hour) \
            if isinstance(close_hour, int) \
            and not isinstance(close_hour, bool) \
            and 0 <= int.__int__(close_hour) <= 23 \
            else DEFAULT_FRIDAY_CLOSE_HOUR
    except Exception:  # noqa: BLE001 - hostile int subclass
        hour = DEFAULT_FRIDAY_CLOSE_HOUR
    from datetime import time as _time, timedelta as _td
    day = ts.date()
    try:
        session_close = _session_close(day)
        tomorrow_close = _session_close(day + _td(days=1))
    except Exception:  # noqa: BLE001 — calendar unreadable, closed
        return True
    if ts.weekday() < 4 and ts.time() >= _time(18, 0) \
            and not _holiday_closed(ts) \
            and (session_close is None
                 or session_close < _time(17, 0)):
        # 18:00 ET reopen after a Mon-Thu no-session / early-
        # close holiday (Jan 1, Dec 25, Thanksgiving): this is
        # the NEXT session's open, not a hold over today's
        # close.  No-reopen eves (Dec 24, July observed, Good
        # Friday eve, Dec 31) stay _holiday_closed and refuse;
        # Friday evening is the weekend, never a reopen.
        return False
    if session_close is None:
        # No session today: a weekday holiday (Good Friday /
        # Christmas / New Year) is closed all day; a weekend
        # is the market-open gate's business, not this one's.
        return day.weekday() < 5
    cutoff = None
    if day.weekday() == 4:
        cutoff = hour
    if session_close < _time(17, 0):
        # Early close: buffer two hours before THAT close
        # (Dec 24: 12:00 ET; July observed: 11:00 ET), and
        # never later than the configured Friday cutoff.
        early = session_close.hour - 2
        cutoff = min(hour, early) if cutoff is None \
            else min(cutoff, early)
    if tomorrow_close is None and (day + _td(days=1)).weekday() == 4:
        # Eve of a no-session Friday: tonight's close is the
        # weekly close in effect.
        cutoff = hour if cutoff is None else min(cutoff, hour)
    if cutoff is None:
        return False
    return ts.hour >= cutoff
