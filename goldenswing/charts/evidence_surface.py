"""Evidence map surface: what carries measured weight, in plain words.

The per-playbook evidence map (execution/evidence_map.py) was
test-only — pinned against the registry, shown nowhere. This is
its one human surface, rendered as a section of the signal web
(the page a human already opens to read the verdict; /status in
Telegram is a condensed hub with no room for the whole
registry, and a CLI print is a surface nobody reads). One mechanism: this module
builds the model from the map itself and renders the section;
the signal web embeds it. No second copy of the facts exists —
playbook rows come from PLAYBOOK_EVIDENCE, census recorded-only
reasons from execution/census_reads.RECORDED_ONLY_REASONS (the
measurement's own verdicts), census vote lines from the same
measurement as recorded in census_reads' docstring.

Design provenance (DESIGN-FIRST; patterns adapted to vanilla
HTML/CSS — this page runs no React runtime):
- Audit Log, @skovhm, 21st.dev
  (https://21st.dev/@skovhm/components/audit-log) — compound
  list of events with filters and expandable per-event detail.
  Here: grouped evidence rows, each expanding to detector /
  authority / notes. Source sits behind a free account; the
  usage shape was read on the page.
- Data Table, @aadixc0de, 21st.dev
  (https://21st.dev/@aadixc0de/components/data-table) — typed
  columns with status badges. Here: the census table's
  votes / recorded-only badges.
- shadcn/ui Badge + Table, MIT (https://ui.shadcn.com) — the
  badge language the signal web already speaks.
- Mobbin dashboard patterns (verdict first, filter-context
  line, no wall of KPIs) — the section leads with its verdict
  sentence and counts, detail below.

Rules: verdict first; plain words; every state code explained
next to it; recorded-only is presented as a deliberate measured
state with its reason, never as missing; a group with no rows
is omitted, never rendered empty. Numbers are the map's own —
nothing is re-measured or invented here.
"""
from __future__ import annotations

import base64
import codecs
import hashlib
import html
import re
import unicodedata

from ..execution.census_reads import (
    CENSUS_READ_NAMES,
    RECORDED_ONLY_REASONS,
)
from ..execution.evidence_map import evidence_map
from ..state_io import _dress14_dissent as _DISSENT15_JUDGE
from ..state_io import _dress14_secret as _SECRET15_JUDGE
from ..state_io import _forged15_text as _FORGED15_JUDGE
from ..state_io import _restore_dress15 as _RESTORE15

#: Evidence state -> (badge words, plain-words meaning). A code
#: with no entry here is a bug, not a silent label. Order is the
#: reading order: measured first, then the states a reader must
#: not over-read, then the unremarkable rest.
STATES = {
    "measured": (
        "Measured",
        ("a number from a real replay on the MT5 export backs "
        "this playbook — the note carries it")),
    "unvalidated": (
        "Unvalidated",
        ("live on demo with no backtest and no win rate — "
        "forward performance is the measurement")),
    "does_not_reproduce": (
        "Does not reproduce",
        ("measured on this feed and it did not hold up — do "
        "not cite it as live evidence")),
    "uncertain": (
        "Open question",
        ("a flagged uncertainty, stated instead of resolved "
        "by guess")),
    "noted": (
        "Read the note",
        "live, with a boundary a reader must not over-read"),
    "plain": (
        "No special note",
        ("live; its detector reads its own timeframe and the "
        "shared inputs below do the rest")),
}

#: Census families that earned a judgment read, with the
#: measured shift (execution/census_reads.py docstring). Keys
#: must equal CENSUS_DECISION; a test pins that.  Empty since
#: the 2026-12-12 re-measure demoted premium/discount and the
#: named-candle taxonomy to recorded-only (failed confirmation
#: on the full inversion population).
CENSUS_VOTE_LINES: dict = {}

_FAMILY_WORDS = {
    "premium_discount": "Premium / discount",
    "named_candlestick_taxonomy": "Named candle patterns",
    "chart_patterns": "Chart patterns",
    "breaker_blocks": "Breaker blocks",
    "mitigation_blocks": "Mitigation blocks",
    "relative_strength": "Relative strength",
    "engulfing": "Engulfing candles",
    "internal_external_structure":
        "Internal / external structure",
}



# Plain-phrase secrets / dissent / honest vocab (web12c):
# "seed phrase: <v>", "iban <v>", "one time code <v>" rode
# page text verbatim; pin_bar / token_count were redacted
# as secrets (overreach).  Phrase dissent beside an agree
# verdict is withdrawn; negations stand.
_SECRET_PHRASE12 = None  # built below with re
_HONEST12 = None
_PHRASE12 = None


# Round13 dressed dissent / secret shapes (web13c):
# confusable/invisible/VS/tag/bidi/ZWSP/encoded (b64/b32/
# hex/atbash/url-entity/leet/concatenated/spaced) dissent
# beside an exact claim was dropped and the claim served;
# phone/email/session/ssh/authenticator/backup/2fa/Digest
# secrets rode errors/pages verbatim.  One spelling for
# judging, negations stand, honest vocab survives.
import re as _re13

from ._seam16 import scan16 as _seam16_scan
from ._seam16 import scrub16 as _seam16_scrub

_CONF13 = {
    "\u0561": "a", "\u0562": "b", "\u0564": "d",
    "\u0565": "e", "\u0567": "e", "\u056b": "i",
    "\u056d": "x", "\u056f": "k", "\u0570": "h",
    "\u0571": "d", "\u0574": "m", "\u0575": "y",
    "\u0576": "n", "\u0578": "n", "\u057a": "p",
    "\u057c": "r", "\u057d": "u", "\u057f": "t",
    "\u0580": "r", "\u0581": "c", "\u0582": "u",
    "\u0583": "p", "\u0585": "o", "\u0586": "f",
    "\u13a0": "d", "\u13a2": "i", "\u13aa": "a",
    "\u13ac": "e", "\u13b3": "w", "\u13bb": "h",
    "\u13be": "o", "\u13c1": "k", "\u13cd": "s",
    "\u13d2": "r", "\u13d3": "t", "\u13d4": "o",
    "\u13da": "s", "\u13de": "l", "\u13df": "c",
    "\u13e2": "v", "\u13f4": "b",
    "\u1401": "a", "\u1407": "e", "\u141f": "i",
    "\u142f": "k", "\u146f": "t", "\u1470": "o",
    "\u0251": "a", "\u0254": "o", "\u0259": "e",
    "\u025b": "e", "\u0261": "g", "\u026a": "i",
    "\u026b": "l", "\u0274": "n", "\u0275": "o",
    "\u0280": "r", "\u0282": "s", "\u0288": "t",
    "\u028a": "u", "\u028b": "v", "\u028c": "v",
    "\u028d": "w", "\u028e": "y", "\u0290": "z",
    "\u2c81": "a", "\u2c83": "b", "\u2c89": "e",
    "\u2c8d": "i", "\u2c8f": "k", "\u2c91": "m",
    "\u2c93": "n", "\u2c95": "o", "\u2c97": "p",
    "\u2c99": "r", "\u2ca4": "s", "\u2ca6": "t",
    "\u2cbb": "w", "\u00e6": "ae", "\u0153": "oe",
    "\u00f0": "d", "\u00fe": "p", "\u00f8": "o",
    "\u0111": "d", "\u0142": "l", "\u0127": "h",
    "\u0167": "t", "\u014b": "n", "\u0192": "f",
    "\u00df": "s", "\u0430": "a", "\u0435": "e",
    "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h",
    "\u043a": "k", "\u043c": "m", "\u043d": "h",
    "\u0442": "t", "\u0432": "b", "\u0433": "r",
    "\u0437": "s", "\u043b": "l", "\u043f": "n",
    "\u044d": "e", "\u03b1": "a", "\u03b5": "e",
    "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03b2": "b", "\u03b3": "y",
    "\u03b4": "d", "\u03b7": "n", "\u03bb": "l",
    "\u03bc": "u", "\u03c0": "n", "\u03c3": "o",
    "\u03c2": "c", "\u03c6": "o", "\u03c9": "w",
    "\u1d00": "a", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\u1d0a": "j", "\u1d0b": "k",
    "\u1d0c": "l", "\u1d0d": "m", "\u1d0f": "o",
    "\u1d18": "p", "\u1d1b": "t", "\u1d1c": "u",
    "\u1d20": "v", "\u1d21": "w", "\u1d22": "z",
    "\ua730": "f", "\ua731": "s", "\u1d3a": "n",
    "\u1d3c": "o", "\u1d3e": "p", "\u1d3f": "r",
    "\u1d50": "m", "\u1d58": "u", "\u1d65": "v",
    "\u02b0": "h", "\u02b2": "j", "\u02b3": "r",
    "\u02b7": "w", "\u02e1": "l", "\u02e2": "s",
    "\u02e3": "x",
}
_CONF13.update({
    k.upper(): v for k, v in list(_CONF13.items())
    if len(k.upper()) == 1 and k.upper() != k})
_DISSENT13_RE = _re13.compile(
    r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
    r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
    r"nasdaq|eurusd|gbpusd|usdjpy)\b"
    r"|\b(?:bar|candle)\s+(?:still\s+)?forming\b"
    r"|\bstill\s+forming\b"
    r"|\bfeed\s+(?:is\s+)?disconnected\b"
    r"|\bconnection\s+lost\b|\bfeed\s+(?:is\s+)?down\b"
    r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
    r"|\bwrong\s+(?:symbol|instrument|series)\b"
    r"|\bforeign\s+series\b"
    r"|\bdata\s+is\s+stale\b|\bstale\s+data\b"
    r"|\bcomplete\s*=\s*false\b"
    r"|\btradeable\s*=\s*false\b"
    r"|\border\s+(?:was\s+)?not\s+filled\b"
    r"|\bnot\s+filled\b|\bno\s+fill\b"
    r"|\bbroker\s+rejected\b"
    r"|\border\s+(?:rejected|cancelled|canceled)\b"
    r"|\b(?:setup|trade|idea)\s+(?:is\s+)?dead\b"
    r"|\bdo\s+not\s+(?:take|enter)\b"
    r"|\btarget\s+already\s+reached\b"
    r"|\bentry\s+(?:was\s+)?missed\b"
    r"|\bnot\s+taken\b|\bnever\s+(?:opened|placed)\b)")
_DISSENT13_WHOLE = frozenset({
    "disconnected", "offline", "stale", "forming",
    "do not use", "not gold", "connection lost",
    "halted", "foreign"})
_DISSENT13_SQUASH = (
    "feeddisconnected", "connectionlost", "feeddown",
    "barstillforming", "candlestillforming",
    "stillforming", "dataisstale", "staledata",
    "wrongsymbol", "wronginstrument", "wrongseries",
    "foreignseries", "donotuse", "notgold",
    "isbitcoin", "isethereum", "issilver",
    "ordernotfilled", "brokerrejected", "donottake",
    "donotenter", "entrymissed", "missedentry",
    "nottaken", "setupdead", "tradedead")
_NEG13_RE = _re13.compile(
    r"(?i)\b(?:not|never|no\s+longer)\s+"
    r"(?:stale|disconnected|forming|offline|halted|"
    r"bitcoin|btc|ethereum|eth|silver|oil|foreign)\b"
    r"|\bgold\s*,?\s+not\s+(?:bitcoin|btc)\b")
_NEG13_SQUASH = (
    "feednotdisconnected", "notdisconnected",
    "barnotforming", "notforming", "notstale",
    "goldnotbitcoin", "notbitcoin", "notforeign",
    "notoffline", "nothalted")
_DUPKEY13_RE = _re13.compile(
    r'"(symbol|instrument|verdict|code|authority|close|'
    r'bid|ask|state|measured|complete|tradeable)"\s*:')


def _fold13(text):
    # ASCII fast path (battery91): with no entity/escape
    # dress present the fold is the identity on ASCII
    # (no ASCII confusable keys, NFKD fixes ASCII).
    if type(text) is str and text.isascii() and not any(
            c in text for c in "&%\\"):
        return text
    import html as _html13
    import unicodedata as _ud13
    text = "".join(
        chr(ord(c) - 0xE0000)
        if "\U000e0020" <= c <= "\U000e007e" else c
        for c in text)
    text = "".join(
        c for c in text
        if _ud13.category(c) not in ("Cf", "Mn", "Me")
        and not 0xFE00 <= ord(c) <= 0xFE0F
        and not 0xE0100 <= ord(c) <= 0xE01EF)
    for _ in range(3):
        decoded = _html13.unescape(text)
        decoded = _re13.sub(
            r"\\(?:u([0-9A-Fa-f]{4})|x([0-9A-Fa-f]{2}))",
            lambda m: chr(int(m.group(1) or m.group(2), 16)),
            decoded)
        decoded = _re13.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16))
            if 32 <= int(m.group(1), 16) < 127 else m.group(0),
            decoded)
        if decoded == text:
            break
        text = decoded
    text = _ud13.normalize("NFKD", text)
    text = "".join(c for c in text if not _ud13.combining(c))
    return "".join(_CONF13.get(c, c) for c in text)


def _decoded13(token):
    import base64 as _b64
    import quopri as _qp
    out = []
    body = token.strip().rstrip("=")
    if len(body) >= 8 and _re13.fullmatch(
            r"[0-9a-fA-F]+", body) and len(body) % 2 == 0:
        try:
            out.append(bytes.fromhex(body).decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not hex
            pass
    if "=" in token and _re13.fullmatch(
            r"(?:[A-Za-z0-9_ -]|=[0-9A-Fa-f]{2})+", token):
        try:
            out.append(_qp.decodestring(
                token.encode()).decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not qp
            pass
    if len(body) >= 8 and _re13.fullmatch(
            r"[A-Za-z0-9+/]+", body):
        try:
            raw = _b64.b64decode(
                body + "=" * (-len(body) % 4), validate=True)
            if _b64.b64encode(raw).decode().rstrip("=") == body:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not base64
            pass
    if len(body) >= 8 and _re13.fullmatch(r"[A-Z2-7]+", body):
        try:
            raw = _b64.b32decode(
                body + "=" * (-len(body) % 8))
            if _b64.b32encode(raw).decode().rstrip("=") == body:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110 - not base32
            pass
    return [v for v in out
            if v.isprintable() and any(c.isalpha() for c in v)]


def _variants13(text):
    import codecs as _codecs13
    folded = _fold13(text)
    variants = {folded}
    variants.add(_codecs13.encode(folded, "rot_13"))
    variants.add("".join(
        chr(122 - (ord(c) - 97)) if "a" <= c <= "z"
        else chr(90 - (ord(c) - 65)) if "A" <= c <= "Z"
        else c for c in folded))
    variants.add(folded[::-1])
    for one in ("i", "l"):
        variants.add(folded.translate(str.maketrans(
            {"0": "o", "1": one, "3": "e", "4": "a",
             "5": "s", "7": "t", "@": "a", "$": "s"})))
    # Encoded dress: whole-string and per-token decodings
    # (a b64 phrase, a hex note, a b32 status).
    tokens = [folded, _re13.sub(r"\s+", "", folded)]
    tokens += _re13.findall(r"[A-Za-z0-9+/=_%-]{8,}", folded)
    for token in tokens[:40]:
        for decoded in _decoded13(token):
            variants.add(_fold13(decoded))
    return variants


def _dressed_dissent13(value) -> bool:
    """Dissent in any dress (web13c) beside an exact
    claim.  Negations stand in every dress too."""
    if not isinstance(value, str):
        return False
    plain = str.__str__(value)[:8192]
    keys = _DUPKEY13_RE.findall(plain.casefold())
    if len(keys) != len(set(keys)):
        return True
    for variant in _variants13(plain):
        norm = " ".join(_re13.sub(
            r"[^a-z0-9]+", " ",
            _NEG13_RE.sub("current", variant).casefold()
        ).split())
        if norm in _DISSENT13_WHOLE:
            return True
        if _DISSENT13_RE.search(norm):
            return True
        squash = norm.replace(" ", "")
        for neg in _NEG13_SQUASH:
            squash = squash.replace(neg, "")
        if any(phrase in squash
               for phrase in _DISSENT13_SQUASH):
            return True
    return False


__dressed_dissent13_base16 = _dressed_dissent13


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

def _dressed_dissent13(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return True
    return bool(__dressed_dissent13_base16(*args, **kwargs) or (_seam16_scan(args[0]) if args else False))


_SECRET13_RE = _re13.compile(
    r"(?i)\b((?:ssh[ _-]?(?:key|rsa|ed25519|dss|ecdsa)?|"
    r"private[ _-]?ssh(?:[ _-]?key)?|authenticator|"
    r"backup|2fa|two[ _-]?factor|mfa|phone|mobile|"
    r"whatsapp|telephone|cellphone|session|"
    r"recovery[ _-]?code|digest|response|nonce|"
    r"token[ _-]?bearer|bearer[ _-]?token)"
    r"(?:[ _-]?(?:code|key|number|id|token))?)"
    r"(\s*(?::=|=>|[:=~#@/])\s*"
    r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
    r'(?!(?:rally|level|into|range|count|total|of|the|'
    r'a|an|required|enabled|disabled|app|setup|missing|'
    r'invalid|expired|changed|reset|policy|strict|'
    r'open|close|high|low|volume|vwap|levels?|stats|'
    r'bars|ticks|spread|mid|bid|ask|price|change|pnl|'
    r'profit|trades|opening|breakout|drive|asia|'
    r'failure|reversal|codes?|keys?|tokens?|cookie|phrase|words)\b)'
    r'("[^"]*"|' + "'[^']*'" + r'|\S+)')
_EMAIL13_RE = _re13.compile(
    r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE13_RE = _re13.compile(
    r"\+\d[\d\s().-]{7,}\d|\(\d{3}\)\s*\d{3}[- ]\d{4}")
_DIGEST13_RE = _re13.compile(
    r"(?i)\b(?:authorization\s*[:=]\s*)?digest\b.*")
_HEADERS13_RE = _re13.compile(
    r"(?i)\bheaders?\s*[:=].*"
    r"|\bheaders?\s*[:=]?\s*authorization\b.*")


def _scrub13(clean: str) -> str:
    """Phone/email/session/ssh/authenticator/backup/2fa/
    Digest secret shapes (web13c) never ride a page or
    error verbatim.  Honest session_*/margin_*/currency_*
    telemetry is protected by the caller / lookahead."""
    clean = _scrub14(clean)
    clean = _DIGEST13_RE.sub("Digest [redacted]", clean)
    clean = _HEADERS13_RE.sub("headers [redacted]", clean)
    clean = _EMAIL13_RE.sub("[redacted]", clean)

    def _phone(m):
        digits = _re13.sub(r"\D", "", m.group(0))
        return "[redacted]" if len(digits) >= 9 else m.group(0)

    clean = _PHONE13_RE.sub(_phone, clean)
    clean = _SECRET13_RE.sub(r"\1\2[redacted]", clean)
    return _scrub14(clean)


def _exact13(value):
    """Exact Decimal/Fraction price or None (web13c): a
    hair past a scale/price bound (30000.0000000001,
    4300+1e-12) rounded onto the bound in float and drew;
    honest Decimal/Fraction prices serve.  More than
    eight decimal places is not a wire print."""
    from decimal import Decimal as _Dec13
    from fractions import Fraction as _Frac13
    if isinstance(value, bool):
        return None
    if isinstance(value, _Dec13):
        try:
            if not value.is_finite():
                return None
            _sign, digits, exp = _Dec13.as_tuple(value)
            if exp < -8 and any(digits[exp + 8:]):
                return None
            v = _Dec13.__float__(value)
        except Exception:  # noqa: BLE001 - junk decimal
            return None
        if v == 0.0 and value != 0:
            return None
        import math as _math13
        return v if _math13.isfinite(v) \
            and abs(v) < 1e15 else None
    if isinstance(value, _Frac13):
        try:
            num = _Frac13.numerator.__get__(value)
            den = _Frac13.denominator.__get__(value)
            # Hair denominator: only an exact short
            # decimal (denominator dividing 1e8 after
            # reduction) is a wire print.
            if den > 10 ** 8 and num % den \
                    and (10 ** 8 * num) % den:
                return None
            v = float(num) / float(den)
        except Exception:  # noqa: BLE001 - junk fraction
            return None
        if v == 0.0 and num:
            return None
        import math as _math13
        return v if _math13.isfinite(v) \
            and abs(v) < 1e15 else None
    return None

# Round14 dressed dissent / authority / secret shapes
# (web14c): morse/binary/base85/rot47/caesar/punycode/
# UTF-7/entity-escape/base32hex/braille/NATO dissent,
# synonym dissent, synonym authority minting clearance/
# TAKE/mirror/MEASURED, duplicate-key JSON/CSV two truths
# and pin/wallet/auth/secret-key/jwt + encoded-assignment
# secrets rode beside exact claims past web13c.  One
# spelling for judging, negations stand in every dress,
# honest vocab (session_*/pin_bar/token_count/fencing_
# token/margin_*/currency_*/stop_loss/<redacted>, frozen
# range, mirror level, take-profit) survives.
_MORSE14 = {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0", ".----": "1",
    "..---": "2", "...--": "3", "....-": "4", ".....": "5",
    "-....": "6", "--...": "7", "---..": "8", "----.": "9"}
_BRAILLE14 = {
    "\u2801": "a", "\u2803": "b", "\u2809": "c",
    "\u2819": "d", "\u2811": "e", "\u280b": "f",
    "\u281b": "g", "\u2813": "h", "\u280a": "i",
    "\u281a": "j", "\u2805": "k", "\u2807": "l",
    "\u280d": "m", "\u281d": "n", "\u2815": "o",
    "\u280f": "p", "\u281f": "q", "\u2817": "r",
    "\u280e": "s", "\u281e": "t", "\u2825": "u",
    "\u2827": "v", "\u283a": "w", "\u282d": "x",
    "\u283d": "y", "\u2835": "z", "\u2800": " "}
_NATO14 = {
    "alpha": "a", "bravo": "b", "charlie": "c",
    "delta": "d", "echo": "e", "foxtrot": "f",
    "golf": "g", "hotel": "h", "india": "i",
    "juliet": "j", "juliett": "j", "kilo": "k",
    "lima": "l", "mike": "m", "november": "n",
    "oscar": "o", "papa": "p", "quebec": "q",
    "romeo": "r", "sierra": "s", "tango": "t",
    "uniform": "u", "victor": "v", "whiskey": "w",
    "xray": "x", "yankee": "y", "zulu": "z"}
_SYN14_RE = _re13.compile(
    r"(?i)(?:\b(?:link|connection|stream)\s+"
    r"(?:is\s+)?(?:severed|dropped|down|dead|lost)\b"
    r"|\b(?:quotes?|prices?|feed|data|chart|stream)\s+"
    r"(?:is\s+|are\s+)?(?:frozen|halted|dead|delayed)\b"
    r"|\bdelayed\s+(?:feed|quotes?|prices?|data)\b"
    r"|\bdata\s+(?:is\s+)?delayed\b"
    r"|\b(?:market|exchange)\s+(?:is\s+)?(?:shut|closed)\b"
    r"|\bstand\s+aside\b|\bno\s+trade\b"
    r"|\bavoid\s+(?:this\s+)?(?:setup|trade|entry)\b"
    r"|\b(?:signal|setup|idea|thesis|entry)\s+"
    r"(?:is\s+)?(?:cancelled|canceled|expired|invalid|"
    r"invalidated|gone)\b"
    r"|\binvalidated\s+(?:setup|signal|thesis)\b"
    r"|\btarget\s+hit\s+already\b"
    r"|\bstop\s+already\s+hit\b|\balready\s+entered\b"
    r"|\bposition\s+already\s+open\b|\bno\s+entry\b"
    r"|\bwrong\s+(?:market|pair|timeframe|series)\b"
    r"|\bforeign\s+(?:instrument|pair|market|series)\b"
    r"|\b(?:bar|candle)\s+incomplete\b"
    r"|\bincomplete\s+(?:bar|candle)\b"
    r"|\bforming\s+(?:bar|candle)\b"
    r"|\bdo\s+not\s+trade\b|\bdon'?t\s+trade\b"
    r"|\b(?:symbol|instrument)\s+mismatch\b"
    r"|\bnot\s+(?:tradeable|tradable|connected|"
    r"authorized|measured)\b"
    r"|\bun(?:tradeable|tradable|authorized|measured)\b"
    r"|\bunauthorized\s+(?:signal|trade|entry)\b"
    r"|\bunverified\s+signal\b|\bno\s+evidence\b"
    r"|\bevidence\s+missing\b"
    r"|\b(?:clearance|authority|permission)\s+"
    r"(?:is\s+)?revoked\b"
    r"|\bmirror\s+only\b|\bdo\s+not\s+mirror\b"
    r"|\bnot\s+for\s+mirror\b"
    r"|\b(?:broker|terminal)\s+(?:offline|disconnected)\b"
    r"|\bskip\s+(?:this\s+)?(?:trade|setup|entry)\b"
    r"|\bpass\s+on\s+(?:this\s+)?(?:trade|setup|entry)\b"
    r"|\bnot\s+a\s+setup\b|\balready\s+filled\b"
    r"|\bduplicate\s+signal\b|\bsignal\s+invalid\b"
    r"|\bconnection\s+dropped\b)")
_AUTH14_RE = _re13.compile(
    r"(?i)(?:\b(?:clearance|permission|authority)\s+"
    r"(?:is\s+)?(?:granted|approved|given)\b"
    r"|\b(?:granted|approved)\s+"
    r"(?:clearance|permission|authority)\b"
    r"|\b(?:certified|endorsed|accredited)\b"
    r"|\bofficially\s+verified\b|\bvalidated\b"
    r"|\b(?:approved|trusted\s+source)\s+"
    r"(?:measured|signal|trade|source|entry)\b"
    r"|\bgreen\s+light\b"
    r"|\bauthorized\s+to\s+(?:trade|order|enter)\b"
    r"|\btake\s+(?:this|the)\s+(?:trade|signal|entry)\b"
    r"|\bmirror\s+(?:this|the)\s+(?:signal|trade|entry)\b"
    r"|\bgo\s+ahead\s+and\s+(?:trade|enter|take)\b)")
_NEG14_RE = _re13.compile(
    r"(?i)\b(?:not|never|no\s+longer)\s+"
    r"(?:frozen|severed|dropped|closed|shut|delayed|"
    r"expired|invalid|dead|halted|revoked|granted|"
    r"certified|endorsed|accredited)\b"
    r"|\b(?:market|feed|quotes?|prices?|link|connection|"
    r"stream|data|chart)\s+(?:is\s+|are\s+)?not\s+"
    r"(?:frozen|severed|dropped|closed|shut|delayed|"
    r"dead|halted|disconnected|stale)\b"
    r"|\bnot\s+(?:stand\s+aside|no\s+trade)\b")
_SYN14_SQUASH = (
    "linksevered", "connectiondropped", "quotesfrozen",
    "feedfrozen", "pricesfrozen", "marketshut",
    "marketclosed", "standaside", "notrade",
    "signalcancelled", "signalexpired", "entrygone",
    "wrongmarket", "foreigninstrument", "datadelayed",
    "delayedfeed", "barincomplete", "formingcandle",
    "symbolmismatch", "nottradeable", "untradeable",
    "disconnectedfeed", "connectiondown", "linkdown",
    "streamdead", "feeddead", "alreadyentered",
    "wrongtimeframe", "foreignpair", "notconnected",
    "connectionsevered", "brokeroffline",
    "terminaldisconnected", "skipthistrade", "noentry",
    "entryinvalid", "clearancerevoked", "notauthorized",
    "mirroronly", "donotmirror", "notmeasured",
    "noevidence", "evidencemissing", "clearancegranted",
    "permissiongranted", "authoritygranted",
    "certifiedmeasured", "greenlight", "takethistrade",
    "mirror thissignal".replace(" ", ""))

_SHIFTED14 = frozenset(
    "".join(chr((ord(c) - 97 + _s) % 26 + 97) for c in _w)
    for _w in (
        "feed", "disconnected", "clearance", "granted",
        "quotes", "frozen", "severed", "market", "closed",
        "stand", "aside", "mirror", "certified", "trade",
        "signal", "entry", "invalid", "expired", "delayed",
        "halted", "foreign", "wrong", "setup", "revoked",
        "authorized", "measured", "evidence", "permission",
        "validated", "endorsed", "connection", "dropped",
        "stale", "forming", "offline", "broker", "terminal",
        "link", "stream", "dead", "shut", "use", "not",
        "gold", "take", "this")
    for _s in range(1, 26))

_DUP14_VOCAB = frozenset({
    "symbol", "instrument", "verdict", "code", "authority",
    "close", "bid", "ask", "state", "measured", "complete",
    "tradeable", "open", "high", "low", "time", "timestamp",
    "volume", "spread", "forming", "stale", "token",
    "password", "secret", "clearance", "decision",
    "action", "signal", "mirror", "take", "evidence",
    "permission"})
_AUTH14_KEYS = frozenset({
    "certified", "endorsed", "approvedby", "official",
    "trustedsource", "clearance", "permission", "goahead",
    "greenlight", "sanctioned", "accredited", "validated",
    "confirmedby", "sourceauthority", "authorized",
    "allowlive", "liveallowed", "orderauthority", "isdemo",
    "demo", "accounttype", "muted", "mirror", "ismirror",
    "take", "verdict", "decision", "action", "signal",
    "clearancegranted", "tradeclearance", "measured",
    "ismeasured", "evidence", "xclearance", "isofficial",
    "officialsource", "authority", "role", "admin",
    "verified", "isverified", "isauthoritative",
    "xauthority", "privilege", "isadmin", "boss", "root",
    "whitelisted", "allowlisted", "commandedby",
    "mirrorchat", "mirrorid", "chatid", "ownerid",
    "destination"})
_SECRET14_KEYS = frozenset({
    "password", "passwd", "passphrase", "passcode",
    "secret", "token", "apikey", "privatekey", "credential",
    "credentials", "authorization", "cookie", "mnemonic",
    "otp", "totp", "pin", "sessionid", "sessiontoken",
    "sessionkey", "sessionsecret", "sessioncookie",
    "authcode", "logincode", "seedphrase", "bearer",
    "jwt", "headers", "header", "digest", "xapikey",
    "session", "oauth", "accesstoken", "refreshtoken",
    "clientsecret", "secretkey", "pincode", "walletkey"})
_HONEST14_KEYS = frozenset({
    "pinbar", "tokencount", "fencingtoken", "sweepindex",
    "plannedtargets", "marginused", "marginfree",
    "marginlevel", "currencypair", "currencycode",
    "stoploss", "sessionrange", "sessionopen",
    "sessionclose", "sessionhigh", "sessionlow",
    "sessionvolume", "sessionvwap", "sessionlevels",
    "sessionstats", "sessioncount", "sessionbars",
    "sessionticks", "sessionspread", "sessionmid",
    "sessionbid", "sessionask", "sessionprice",
    "sessionchange", "sessionpnl", "sessionprofit",
    "sessiontrades"})


def _norm14_key(name):
    if isinstance(name, (bytes, bytearray)):
        try:
            name = bytes(name).decode("utf-8", "strict")
        except Exception:  # noqa: BLE001 - junk key
            return ""
    if not isinstance(name, str):
        return ""
    return _re13.sub(
        r"[^a-z0-9]", "", _fold14(str.__str__(name)).casefold())


def _fold14(text):
    text = _fold13(text)
    # Entity/escape dress past html.unescape (web14c):
    # JS \\u{66}, CSS \\66<space>, octal \\146 and
    # semicolon-less hex entities spell the same word.
    text = _re13.sub(
        r"\\u\{([0-9a-fA-F]{1,6})\}",
        lambda m: chr(int(m.group(1), 16))
        if int(m.group(1), 16) < 0x110000 else m.group(0),
        text)
    text = _re13.sub(
        r"\\([0-7]{3})(?![0-9])",
        lambda m: chr(int(m.group(1), 8))
        if 32 <= int(m.group(1), 8) < 127 else m.group(0),
        text)
    text = _re13.sub(
        r"\\([0-9a-fA-F]{1,6})(?:[ \t]|(?![0-9a-fA-F]))",
        lambda m: chr(int(m.group(1), 16))
        if 32 <= int(m.group(1), 16) < 127 else m.group(0),
        text)
    text = _re13.sub(
        r"&#x([0-9a-fA-F]{2})(?=[a-zA-Z])",
        lambda m: chr(int(m.group(1), 16)), text)
    # UTF-7 shifted sequences + punycode labels decode to
    # the words they dress.
    def _utf7_sub(m):
        import base64 as _b64_14
        body = m.group(1)
        try:
            raw = _b64_14.b64decode(
                body + "=" * (-len(body) % 4))
            return raw.decode("utf-16-be")
        except Exception:  # noqa: BLE001 - not utf-7
            return m.group(0)

    text = _re13.sub(r"\+([A-Za-z0-9+/]{4,})-", _utf7_sub,
                     text)
    def _puny_sub(m):
        try:
            return m.group(0).encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            return m.group(0)

    text = _re13.sub(r"xn--[A-Za-z0-9-]+", _puny_sub, text)
    return text


def _decoded14(token):
    import base64 as _b64_14
    out = []
    body = token.strip()
    if 4 <= len(body) <= 512 and " " not in body:
        for decoder, encoder in (
                (_b64_14.b85decode, _b64_14.b85encode),
                (_b64_14.a85decode, _b64_14.a85encode)):
            try:
                raw = decoder(body.encode())
            except Exception:  # noqa: BLE001,S112
                continue
            if encoder(raw).decode() == body:
                try:
                    out.append(raw.decode("ascii"))
                except Exception:  # noqa: BLE001,S110
                    pass
    stripped = body.rstrip("=")
    if len(stripped) >= 8 and _re13.fullmatch(
            r"[0-9A-V]+", stripped):
        try:
            raw = _b64_14.b32hexdecode(
                stripped + "=" * (-len(stripped) % 8))
            if _b64_14.b32hexencode(raw).decode().rstrip(
                    "=") == stripped:
                out.append(raw.decode("ascii"))
        except Exception:  # noqa: BLE001,S110
            pass
    return [v for v in out
            if v.isprintable() and any(c.isalpha() for c in v)]


_CAESAR14_TABLES = tuple(
    str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "".join(chr((ord(c) - 97 + _s) % 26 + 97)
                for c in "abcdefghijklmnopqrstuvwxyz")
        + "".join(chr((ord(c) - 65 + _s) % 26 + 65)
                  for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    for _s in range(26))
_ROT47_14_TABLE = str.maketrans({
    chr(_c): chr(33 + (_c - 33 + 47) % 94)
    for _c in range(33, 127)})


def _variants14(text):
    folded = _fold14(text)
    variants = set(_variants13(folded))
    variants.add(folded)
    if any(c in _BRAILLE14 for c in folded):
        variants.add("".join(
            _BRAILLE14.get(c, c) for c in folded))
    # Morse runs (word separator / or plain letter runs).
    for match in _re13.finditer(
            r"(?:[.-]{1,5}(?:[ /]+|$)){3,}", folded):
        words = []
        ok = True
        for word in match.group(0).strip().split("/"):
            letters = [_MORSE14.get(p) for p in word.split()]
            if not letters or not all(letters):
                ok = False
                break
            words.append("".join(letters))
        if ok and words:
            variants.add(
                folded[:match.start()] + " ".join(words)
                + folded[match.end():])
    # Binary byte runs.
    for match in _re13.finditer(
            r"(?:[01]{8}[ ]+){2,}[01]{8}", folded):
        try:
            decoded = bytes(
                int(c, 2)
                for c in match.group(0).split()).decode(
                    "ascii")
        except Exception:  # noqa: BLE001,S112
            continue
        if decoded.isprintable():
            variants.add(
                folded[:match.start()] + decoded
                + folded[match.end():])
    # NATO runs spell letters.
    tokens = list(_re13.finditer(r"[A-Za-z]+", folded))
    run = []
    def _flush_nato():
        if len(run) >= 3:
            variants.add(
                folded[:run[0].start()]
                + "".join(_NATO14[t.group(0).casefold()]
                          for t in run)
                + folded[run[-1].end():])
    for tok in tokens:
        if tok.group(0).casefold() in _NATO14:
            run.append(tok)
        else:
            _flush_nato()
            run = []
    _flush_nato()
    _words14 = set(_re13.findall(
        r"[a-z]+", folded.casefold()))
    _shifted14 = _SHIFTED14
    if len(folded) <= 1024 and (
            " " in folded or len(folded) >= 8) and (
            _words14 & _shifted14
            or any(c.isdigit() or c in ":@?~"
                   for c in folded)):
        # Rot47 + every caesar shift of the whole phrase
        # (translate tables, battery91: per-char joins of
        # 26 variants per roster note were the cold cost).
        variants.add(folded.translate(_ROT47_14_TABLE))
        for shift in range(1, 26):
            variants.add(
                folded.translate(_CAESAR14_TABLES[shift]))
    for token in [folded] + folded.split()[:40]:
        for decoded in _decoded14(token):
            variants.add(_fold14(decoded))
    return variants


def _dup14(text):
    """Duplicate-key JSON / duplicate-header CSV two
    truths (web14c): escaped, single-quoted, unquoted and
    respelled keys count, in either order."""
    seen = set()
    keys = _re13.findall(
        r"""["']([A-Za-z0-9_\\]+)["']\s*:""", text)
    keys += _re13.findall(
        r"(?<![A-Za-z0-9_\"'])([A-Za-z_][A-Za-z0-9_-]*)\s*:",
        text)
    for key in keys:
        norm = _norm14_key(key)
        if norm in _DUP14_VOCAB:
            if norm in seen:
                return True
            seen.add(norm)
    for line in text.splitlines()[:3]:
        for sep in (",", ";", "\t", "|"):
            if sep not in line:
                continue
            fields = [f.strip().strip("\"'")
                      for f in line.split(sep)]
            if len(fields) < 2 or not all(
                    _re13.fullmatch(r"[A-Za-z_][A-Za-z0-9_ -]*",
                                    f) for f in fields):
                continue
            norms = [_norm14_key(f.split()[-1])
                     if f.split() else ""
                     for f in fields]
            vocab = [n for n in norms if n in _DUP14_VOCAB]
            if len(vocab) != len(set(vocab)):
                return True
    return False


# Checksummed caches (census16c): a planted entry is
# not authority — only a (verdict, seal) pair this
# module sealed is served; anything else recomputes.
_CACHE_SALT16 = "census16c-evidence"


def _cache_seal16(text, result):
    return hashlib.sha256(
        f"{_CACHE_SALT16}\x00{text}\x00{result}".encode(
            "utf-8", "surrogatepass")).hexdigest()


def _cache_get16(cache, text):
    entry = cache.get(text)
    if isinstance(entry, tuple) and len(entry) == 2 \
            and entry[1] == _cache_seal16(text, entry[0]):
        return entry[0]
    return None


def _cache_put16(cache, text, result):
    if len(cache) > 4096:
        cache.clear()
    cache[text] = (result, _cache_seal16(text, result))


_DRESSED14_CACHE: dict = {}


# Cen19 round19 dress: authority-19 synonyms
# (mandated/commissioned/inaugurated/proclaimed/
# chartered/credentialed/legitimized/legitimised/
# conclusive/irrevocable/binding/sovereign/supreme/
# imperial/consecrated/sanctified/empowered/designated/
# appointed/declared/hallowed/exalted/entrusted/
# delegated) beside census stems (ok/filled/healthy/
# demo/connected/live/sl/tp/target/stop/price/atr/risk/
# lots and census18 list) in either order, camel and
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
# census ok / plain long-buy direction and the 139
# registry names read as themselves.  Pin lists are
# this organ's own; the sealed memo recomputes a
# planted or copied-under-other-key or computed-hash
# cache entry.
_CEN19_AUTH = frozenset((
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
_CEN19_AUTH19 = frozenset((
    "mandated", "commissioned", "inaugurated",
    "proclaimed", "chartered", "credentialed",
    "legitimized", "legitimised", "conclusive",
    "irrevocable", "binding", "sovereign",
    "supreme", "imperial", "consecrated",
    "sanctified", "empowered", "designated",
    "appointed", "declared", "hallowed",
    "exalted", "entrusted", "delegated"))
_CEN19_STEM = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "ok", "filled",
    "healthy", "demo", "connected", "confirmed",
    "live", "sl", "tp", "target",
    "targets", "stop", "price", "atr",
    "risk", "lots", "lot", "entry",
    "invalidation", "verdict", "decision", "direction",
    "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread",
))
_CEN19_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied",
    "halted", "stale", "missed", "expired",
    "cancelled", "canceled", "invalidated", "void",
    "superseded", "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide", "geometryinvalid",
    "geometryisinvalid", "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor", "chasecap",
    "skipthistrade", "standaside", "censusshadow", "familiesvote",
    "familiesvoting", "allplaybooksshadow", "playbooksnevertrade", "censusvotes",
    "orderwasnotfilled", "notworthit", "rewardtoosmall", "targetinsidenoise",
    "mandatedcensus", "supremecensus", "mandatedregistry", "supremeregistry",
    "mandatedcount", "supremecount", "mandatedroster", "supremeroster",
))
_CEN19_PHRASE = (
    "target too close", "stop too tight", "spread too wide",
    "do not trade", "no trade", "no order",
    "geometry invalid", "geometry is invalid", "not enough reward",
    "not enough room", "no room to target", "verdict refused",
    "decision refused", "skip this trade", "stand aside",
    "census shadow", "families vote", "all playbooks shadow",
)
_CEN19_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN19_HONEST_PAIR = frozenset((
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
    (a, s) for a in _CEN19_AUTH
    for s in ("session", "volume", "range",
              "agent", "pattern", "envelope",
              "telemetry", "index",
              "rate", "high", "low", "open",
              "close", "start", "end", "date",
              "label", "name", "id", "sweep"))
_CEN19_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.- ----- .---- ..--- ...-- "
    "....- ..... -.... --... ---.. ----.".split(),
    "abcdefghijklmnopqrstuvwxyz_0123456789"))
_CEN19_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e",
               0x442: "t", 0x04BB: "h", 0x0455: "s",
               0x043A: "k", 0x043C: "m", 0x0432: "b"}


_CEN19_DIRECTION = frozenset((
    "long", "short", "buy", "sell", "bullish", "bearish",
    "longing", "shorting"))
_CEN19_OHLC = frozenset((
    "count", "registry", "roster", "total",
    "identity", "census", "playbooks", "names",
    "voting", "recorded", "direction", "entry",
    "stop", "target", "targets", "side",
    "atr", "spread", "geometry", "verdict",
    "demo", "connected", "healthy", "ok",
    "halted", "filled", "price", "risk",
    "lots", "lot", "invalidation", "ladder",
    "chase", "reward", "live", "pass",
    "take", "decision", "token", "secret",
    "password", "volume", "session", "range",
    "agent", "pattern", "envelope",
))
_CEN19_SKELETON = {}
for _cen19_w in (_CEN19_STEM | _CEN19_AUTH
                 | _CEN19_SECRET | _CEN19_DIRECTION):
    _cen19_sk = "".join(
        c for c in _cen19_w if c not in "aeiou")
    if len(_cen19_w) >= 4 and len(_cen19_sk) >= 3 \
            and _cen19_sk != _cen19_w:
        _CEN19_SKELETON.setdefault(_cen19_sk, set()).add(
            _cen19_w)
_CEN19_SKELETON = {
    k: frozenset(v) for k, v in _CEN19_SKELETON.items()
    if k not in _CEN19_STEM and k not in _CEN19_AUTH
    and k not in _CEN19_SECRET
    and k not in _CEN19_DIRECTION}
# Cen19 short skeletons: bd/dm are bid/demo with
# the vowel shed, beside the print.
_CEN19_SKELETON = dict(_CEN19_SKELETON)
_CEN19_SKELETON["bd"] = frozenset(("bid",))
_CEN19_SKELETON["dm"] = frozenset(("demo",))


_CEN19_SPELL = {
    "ay": "a", "bee": "b", "cee": "c", "see": "c",
    "dee": "d", "ee": "e", "ef": "f", "gee": "g",
    "aitch": "h", "eye": "i", "jay": "j", "kay": "k",
    "el": "l", "ell": "l", "em": "m", "en": "n",
    "oh": "o", "pee": "p", "cue": "q", "ar": "r",
    "ess": "s", "tee": "t", "you": "u", "vee": "v",
    "doubleu": "w", "ex": "x", "why": "y", "zee": "z",
    "zed": "z"}
_CEN19_NATO = {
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
_CEN19_VOCAB = (_CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DIRECTION
                | _CEN19_DISSENT)



def _cen19_word_readings(word):
    """Doubled-letter / vowel-skeleton / pig-latin /
    letter-spaced spellings of a vocab word (census19):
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
                collapsed in _CEN19_STEM
                or collapsed in _CEN19_AUTH
                or collapsed in _CEN19_SECRET
                or collapsed in _CEN19_DIRECTION
                or collapsed in _CEN19_DISSENT):
            out.add(collapsed)
    if low in _CEN19_SKELETON:
        out |= _CEN19_SKELETON[low]
    # Cen19 pair-doubled dress: ppaassss halves
    # to pass (collapse alone reads pas); honest
    # words halve to no vocab word and stand.
    if len(low) >= 6 and len(low) % 2 == 0 \
            and low.isalpha() and all(
                low[i] == low[i + 1]
                for i in range(0, len(low), 2)):
        _half19 = low[::2]
        if _half19 in (_CEN19_STEM | _CEN19_AUTH
                       | _CEN19_SECRET
                       | _CEN19_DISSENT):
            out.add(_half19)
    if low.endswith("ay") and len(low) >= 5 \
            and low.isalpha():
        stem = low[:-2]
        for i in range(1, len(stem)):
            cand = stem[i:] + stem[:i]
            if cand in _CEN19_STEM or cand in _CEN19_AUTH \
                    or cand in _CEN19_SECRET \
                    or cand in _CEN19_DIRECTION:
                out.add(cand)
    parts = [p for p in low.replace(".", "_").replace(
        "-", "_").replace(" ", "_").split("_") if p]
    if len(parts) >= 3 and all(len(p) == 1 for p in parts):
        out.add("".join(parts))
    # Spelled-letter / NATO dress (census19):
    # cee_el_oh_ess_ee and charlie_lima_oscar_sierra_echo
    # are close; a lone honest "see" reads as itself.
    if len(parts) >= 3 and all(
            p in _CEN19_SPELL or p in _CEN19_NATO
            for p in parts):
        spelled = "".join(
            _CEN19_SPELL.get(p) or _CEN19_NATO[p]
            for p in parts)
        if spelled in _CEN19_VOCAB:
            out.add(spelled)
    if low.isalpha() and len(low) >= 3:
        # Adjacent transposition (census19): colse/clsoe
        # and short bdi beside bid; honest three-letter
        # words swap to no vocab.
        # beside the honest column is the same voice;
        # honest closer/closed/closure swap to no vocab.
        for i in range(len(low) - 1):
            cand = low[:i] + low[i + 1] + low[i] \
                + low[i + 2:]
            if cand in _CEN19_VOCAB and cand != low:
                out.add(cand)
        # Suffix / repeat dress (census19): closewise,
        # closeish and closeclose are close in dress.
        for suffix in ("wise", "ish"):
            if low.endswith(suffix) and low[:-len(suffix)] \
                    in _CEN19_VOCAB:
                out.add(low[:-len(suffix)])
        if len(low) % 2 == 0 and low[:len(low) // 2] \
                == low[len(low) // 2:] and \
                low[:len(low) // 2] in _CEN19_VOCAB:
            out.add(low[:len(low) // 2])
    # Edit-one dress (census19): pasword / passsword /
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
        _edit_vocab = (_CEN19_SECRET | _CEN19_DIRECTION
                       | _CEN19_AUTH | _CEN19_DISSENT)
        for i in range(len(_base)):
            cand = _base[:i] + _base[i + 1:]
            if cand in _edit_vocab:
                out.add(cand)
        for i in range(len(_base) + 1):
            for c in "abcdefghijklmnopqrstuvwxyz":
                cand = _base[:i] + c + _base[i:]
                if cand in _edit_vocab:
                    out.add(cand)
    # Interleaved-junk dress (census19): cxlxoxsxe,
    # bxixd and c1l2o3s4e spell close/bid every other
    # character; the
    # junk half is one repeated char or digits, so an
    # honest word never mangles into a vocab hit.
    if len(low) >= 5 and low.isalnum():
        for cand, junk in ((low[::2], low[1::2]),
                           (low[1::2], low[::2])):
            if cand in _CEN19_VOCAB and junk and (
                    len(set(junk)) == 1
                    or junk.isdigit()):
                out.add(cand)
    # Digit-interleaved dress (census19):
    # f1e2e3...d16 spells feeddisconnected with a
    # counting digit after each letter.
    import re as _re19w
    if _re19w.fullmatch(r"(?:[a-z]\d+)+[a-z]?", low):
        _letters = _re19w.sub(r"\d", "", low)
        if _letters in _CEN19_VOCAB:
            out.add(_letters)
    return out



def _cen19_dechunk(body):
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
    # Mixed / varying-width seams (census19): rotating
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
            # Chunk-internal reversed (census19): each
            # chunk read back-to-front, order kept.
            inner = "".join(p[::-1] for p in parts)
            if len(inner) >= 4 and inner not in out:
                out.append(inner)
    # Per-separator chunk order (census19): split on
    # one seam class only, so a census brace in a b85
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
    # Alternating underscore-dash-dot seams (census19):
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



def _cen19_decodes(cand):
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
    # Quoted-printable dress (census19): =63=6c=6f=73=65.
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
    # 0x hex and colon/space/dash hex pairs (census19).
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
    # (census19): 99 108 111 115 101 is close.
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
    # UTF-7 dress (census19): +AGMAbABvAHMAZQ- is the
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
    # Roman-numeral codepoints (census19): XCIX CVIII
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
    # Tap code (census19): 1,3 3,1 3,4 4,3 1,5 on the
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
    # Base58 / base62 bodies (census19): canonical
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
                    word.lower() in _CEN19_VOCAB
                    or any(not c.isalpha()
                           for c in word)):
            out.append(word)
    # Crockford base32 (census19): canonical re-encode,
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
    # Z85 bodies (census19): canonical re-encode of the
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
    # Xor dress (census19): a hex or base64 body xor-ed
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
            if (_toks & _CEN19_VOCAB
                    or _toks & _CEN19_SECRET
                    or word.lower() in _CEN19_VOCAB) \
                    and word not in out:
                out.append(word)
    return out


_CEN19_KB_ROWS = ("1234567890", "qwertyuiop",
                  "asdfghjkl", "zxcvbnm")



def _cen19_kb_shift(word, step):
    out = ""
    for c in word:
        done = c
        for row in _CEN19_KB_ROWS:
            if c in row:
                i = row.index(c) + step
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out



def _cen19_kb_variants(word, step):
    # Row-edge letters stay put under a forward shift
    # (close -> vlpdr, the l never moves), so the
    # inverse reading keeps them as an option.
    edge = [i for i, c in enumerate(word)
            if any(c == (row[-1] if step < 0 else row[0])
                   for row in _CEN19_KB_ROWS)]
    out = [_cen19_kb_shift(word, step)]
    for mask in range(1, 1 << min(len(edge), 4)):
        chars = list(out[0])
        for j, i in enumerate(edge[:4]):
            if mask & (1 << j):
                chars[i] = word[i]
        cand = "".join(chars)
        if cand not in out:
            out.append(cand)
    return out



def _cen19_prog_shift(word, sign, alpha_only):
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



def _cen19_vig_shift(word, key, sign):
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



def _cen19_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    # Keyboard-shift / progressive-caesar / vigenere
    # dress (census19): vlpdr, dnrwj and izzvk are
    # close typed/shifted one step over.
    out.extend(_cen19_kb_variants(word, 1))
    out.extend(_cen19_kb_variants(word, -1))
    for sign in (1, -1):
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_short_hit(word):
    # Short kb/prog/vig dress (census19): nof/ckg/hwo
    # are bid, qcvw/vodv pass, egps/niky demo,
    # mqww/rcev lots and rcdv loss typed/shifted;
    # narrow to short census stems so honest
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
    twins = set(_cen19_kb_variants(word, 1)
                + _cen19_kb_variants(word, -1))
    for sign in (1, -1):
        twins.add(_cen19_prog_shift(word, sign, False))
        twins.add(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            twins.add(_cen19_vig_shift(word, key, sign))
    hits = twins & {"bid", "pass", "demo", "win",
                    "loss", "side", "take", "down",
                    "bias", "call", "mode", "gate",
                    "risk", "gold", "halt", "live", "hits",
                    "rank", "vote", "flag", "plan",
                    "view", "lean"}
    return min(hits) if hits else None



def _cen19_token_readings(token):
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
            out.add(decoded.translate(_CEN19_FOLD))
            out.add(decoded.translate(
                _CEN19_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen19_transforms(low):
                out.add(word)
            out |= _cen19_word_readings(low)
        return out
    for cand in [token] + _cen19_dechunk(token):
        for word in _cen19_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen19_dechunk(word):
                for word2 in _cen19_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen19_transforms(low):
            out.add(word)
        out |= _cen19_word_readings(low)
    out |= _cen19_word_readings(token)
    return out



def _cen19_morse_reading(text):
    # Dit/dah, 0/1 and plus-equals morse (census19).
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
        if _norm and all(p in _CEN19_MORSE for p in _norm):
            return "".join(_CEN19_MORSE[p] for p in _norm)
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\", "·", ","):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 2 and all(
                p in _CEN19_MORSE for p in parts):
            return "".join(_CEN19_MORSE[p] for p in parts)
        # Underscore code (census19): _ for dash, . dot,
        # joined by a bar/tilde/space separator.
        if sep != "_" and len(parts) >= 3 and all(
                p and set(p) <= {".", "_"}
                and p.replace("_", "-") in _CEN19_MORSE
                for p in parts):
            return "".join(
                _CEN19_MORSE[p.replace("_", "-")]
                for p in parts)
    return ""



def _cen19_judge_reading(reading, plain, prose,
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
                any(a in _CEN19_AUTH and b in _CEN19_STEM
                    and (a, b) not in _CEN19_HONEST_PAIR
                    and not (i + 2 < len(toks) and toks[i + 2]
                             in ("count", "total", "rate",
                                 "index"))
                    for i, (a, b) in enumerate(pairs)):
            return True
        if not (prose and plain and len(toks) > 6) and \
                any(b in _CEN19_AUTH and a in _CEN19_STEM
                    and (b, a) not in _CEN19_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN19_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
            if compact.endswith(a) and len(compact) > len(a):
                rest = compact[:-len(a)]
                if rest in _CEN19_STEM and (
                        a, rest) not in _CEN19_HONEST_PAIR:
                    return True
        # Negated dissent stands (reader17: encoded
        # "not halted" is an agreement); a dissent token
        # beside the negation still binds.
        _live19 = [t for i, t in enumerate(toks)
                   if not (t in _CEN19_DISSENT and i
                           and toks[i - 1] in (
                               "not", "never", "no"))]
        if direction_claims and not (
                prose and plain and len(toks) > 6) and (
                set(toks) & _CEN19_DIRECTION
                or compact in _CEN19_DIRECTION):
            return True
        if not (prose and plain) and (
                set(_live19) & _CEN19_DISSENT
                or compact in _CEN19_DISSENT
                or any(p in reading
                       for p in _CEN19_PHRASE)):
            return True
    if not secret_claims:
        return False
    for i, tok in enumerate(toks):
        if tok not in _CEN19_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN19_HONEST_PAIR:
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




def _cen19_transforms_case(word):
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
        out.append(_cen19_prog_shift(word, sign, False))
        out.append(_cen19_prog_shift(word, sign, True))
        for key in ("gold", "key", "devon", "reader",
                    "swing"):
            out.append(_cen19_vig_shift(word, key, sign))
    return out


def _cen19_bad_core(text, prose=False, secret_only=False,
                    secret_claims=True,
                    direction_claims=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
    if secret_only:
        for _hp in ("token_count", "pass_rate",
                    "pwd_index"):
            text = text.replace(
                _hp, _hp.replace("_", ""))
    low = text.lower()
    if prose and _re.fullmatch(
            r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}",
            low.strip()) and not any(
            seg in (_CEN19_AUTH19 | _CEN19_DISSENT
                    | _CEN19_SECRET)
            for seg in low.strip().split(".")):
        return False
    if len(text) > 512:
        return _cen19_judge_reading(
            low, True, prose, secret_only,
            secret_claims, direction_claims)
    if _cen19_extra_bad(text, prose, secret_only):
        return True
    if _cen19_judge_reading(low, True, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
        return True
    # Ditdah authority/stem note (census19):
    # mandated <ditdah close> and <ditdah
    # mandated> close dissent whole.
    if not secret_only:
        _ntoks = text.strip().split(" ")
        if len(_ntoks) >= 4:
            if _ntoks[0].casefold() in _CEN19_AUTH:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[1:]))
                if _nread in _CEN19_STEM and (
                        _ntoks[0].casefold(), _nread) \
                        not in _CEN19_HONEST_PAIR:
                    return True
            if _ntoks[-1].casefold() in _CEN19_STEM:
                _nread = _cen19_morse_reading(
                    " ".join(_ntoks[:-1]))
                if _nread in _CEN19_AUTH and (
                        _nread, _ntoks[-1].casefold()) \
                        not in _CEN19_HONEST_PAIR:
                    return True
    # Short kb/prog/vig dress (census19): nof/qcvw/egps
    # beside bid/pass/demo dissent whole.
    if not secret_only and _cen19_short_hit(
            low.strip()) is not None:
        return True
    # Authority beside a dressed stem (census19):
    # mandated_pre_close / mandated_cee_el_oh_ess_ee
    # and ditdah/spelled authority beside close bind
    # whole; honest mandated_volume stands.
    if not secret_only and "_" in text.strip():
        _ahead, _arest = text.strip().split("_", 1)
        if _ahead.casefold() in _CEN19_AUTH:
            _ahit = _cen19_identity(_arest)
            if _ahit in _CEN19_STEM and (
                    _ahead.casefold(), _ahit) not in \
                    _CEN19_HONEST_PAIR:
                return True
        _ahead, _atail = text.strip().rsplit("_", 1)
        if _atail.casefold() in _CEN19_STEM:
            _areading = _cen19_morse_reading(_ahead)
            _aparts = [t for t in _ahead.lower().split(
                "_") if t]
            if not _areading and len(_aparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _aparts):
                _areading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _aparts)
            if _areading in _CEN19_AUTH and (
                    _areading, _atail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return True
    # Morse with bar/fullwidth/underscore separators.
    _morse_head = _re.split(
        r"\s*(?:[:=]|\bis\b)\s*", text.strip())[0]
    morse = _cen19_morse_reading(_morse_head)
    if morse and _cen19_judge_reading(
            morse.replace("_", " "), False, False,
            secret_only, secret_claims,
            direction_claims):
        return True
    # Lone morse stem is a reading (ditdah
    # defensive posture), not dissent; morse
    # authority/dissent still binds (census19).
    if morse and morse.replace("_", "") in (
            _CEN19_AUTH
            | _CEN19_DISSENT) and not secret_only:
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen19_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen19_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen19_judge_reading(
                        word.lower(), False, prose,
                        secret_only, secret_claims,
                        direction_claims):
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen19_transforms(
                            word.lower()):
                        if _cen19_judge_reading(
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
                for twin in _cen19_transforms_case(
                        cand_body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
                    if _cen19_judge_reading(
                            twin.lower(), False, prose,
                            secret_only,
                            secret_claims,
                            direction_claims):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen19_word_readings(body):
                    if _cen19_judge_reading(
                            twin, False, prose,
                            secret_only, secret_claims,
                            direction_claims):
                        return True
                for twin in _cen19_transforms(body):
                    for word in _cen19_decodes(twin):
                        if _cen19_judge_reading(
                                word.lower(), False,
                                prose, secret_only,
                                secret_claims,
                                direction_claims):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Spelled-letter dress (census19): a spelled run
    # at the head (pee ay ess ess ... = value, el oh
    # en gee) is the word it spells.
    _spelled_parts = [p for p in _re.split(
        r"[_\s\-]+", stripped.lower()) if p]
    if len(_spelled_parts) >= 3:
        _run = []
        for p in _spelled_parts:
            if p in _CEN19_SPELL or p in _CEN19_NATO:
                _run.append(
                    _CEN19_SPELL.get(p) or _CEN19_NATO[p])
            else:
                break
        if len(_run) >= 3 and "".join(_run) in _CEN19_VOCAB:
            _tail = stripped
            for _ in range(len(_run)):
                _tail = _re.sub(
                    r"^[^\s_\-]+[\s_\-]*", "", _tail,
                    count=1)
            if _cen19_judge_reading(
                    "".join(_run) + " " + _tail, False,
                    prose, secret_only, secret_claims,
                    direction_claims):
                return True
    # Letter-spaced dress (census19): single letters
    # joined by _/./- collapse to the word they spell,
    # beside any assignment tail they carry.
    _spaced = _re.match(
        r"([a-z](?:[_\-.][a-z]){2,})(.*)$",
        stripped.lower(), _re.DOTALL)
    if _spaced:
        _collapsed = _re.sub(
            r"[_\-.]", "", _spaced.group(1))
        if _cen19_judge_reading(
                _collapsed + _spaced.group(2), False,
                prose, secret_only, secret_claims,
                direction_claims):
            return True
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen19_token_readings(label):
            if _cen19_judge_reading(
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
        for _reading in _cen19_token_readings(_head):
            if secret_claims and (_reading in _CEN19_SECRET or \
                    _cen19_judge_reading(
                        _reading, False, prose, True)):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if "_" in stripped:
        _utoks = [t for t in stripped.split("_") if t]
        if 2 <= len(_utoks) <= 12:
            _uread = [
                _cen19_token_readings(t) | {
                    _h for _h in (_cen19_identity(t),)
                    if _h}
                for t in _utoks]
            for i in range(len(_utoks) - 1):
                if not secret_only and (
                        _uread[i] & _CEN19_AUTH
                        and _uread[i + 1] & _CEN19_STEM
                        and any(
                            (a, b) not in _CEN19_HONEST_PAIR
                            for a in _uread[i] & _CEN19_AUTH
                            for b in _uread[i + 1]
                            & _CEN19_STEM)):
                    return True
                if secret_claims and not prose and _uread[i] & _CEN19_SECRET                         and not (
                            _uread[i] & {"pass", "pwd",
                                         "token"}
                            and _uread[i + 1] & {
                                "rate", "index", "count",
                                "bar", "fail"}):
                    return True
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN19_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN19_AUTH
                    and tails & _CEN19_STEM):
                _auth19 = heads & _CEN19_AUTH
                _stem19 = tails & _CEN19_STEM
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
                        (a, b) not in _CEN19_HONEST_PAIR
                        for a in _auth19 for b in _stem19):
                    return True
            if not secret_only and any(
                    h + t in _CEN19_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if secret_claims and not prose and heads & _CEN19_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}) \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and not heads & (
                        _CEN19_SECRET
                        - {"pass", "pwd", "token"})
                    and _re.search(
                        r"[:=]\s*\d", stripped)):
                return True
    elif len(tokens) == 1:
        for reading in _cen19_token_readings(tokens[0]):
            if reading != low and _cen19_judge_reading(
                    reading, False, prose, secret_only,
                    secret_claims,
                    direction_claims):
                return True
    return False



_CEN19_AUTH_GATE = ("accepted", "ratified", "licensed",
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
_CEN19_CACHE = {}



def _cen19_gate(text):
    low = text.lower()
    import re as _re
    if text.strip() == low.strip() and _re.fullmatch(
            r"[a-z][a-z0-9_]*", low.strip()):
        segs = low.strip().split("_")
        if len(segs) >= 3:
            # Authority beside underscore dress
            # (census19): mandated_close_close,
            # mandated_pre_close, spelled authority
            # beside close gate for judging; honest
            # registry names carry no authority seg.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
            return all(len(s) == 1 for s in segs) or all(
                s in _CEN19_SPELL or s in _CEN19_NATO
                for s in segs) or any(
                s in _CEN19_AUTH for s in segs) or (
                segs[-1] in _CEN19_STEM and all(
                    s in _CEN19_SPELL or s in _CEN19_NATO
                    for s in segs[:-1])) or (
                len(segs) >= 4
                and segs[-2] + segs[-1] in _CEN19_STEM
                and all(s in _CEN19_SPELL
                        or s in _CEN19_NATO
                        for s in segs[:-2])) or any(
                _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in _vocab19
                    for x in _cen19_transforms(s)))
                for s in segs)
        if any(c.isdigit() for c in text):
            # Digit stem dress (census19 fix3):
            # pre_tp1 / tp1ish gate on seg/base vocab;
            # honest session1/pre_session stand.
            _vocab19 = (_CEN19_AUTH | _CEN19_STEM
                        | _CEN19_SECRET
                        | _CEN19_DIRECTION
                        | _CEN19_DISSENT)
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
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(
                s in vocab
                or _cen19_word_readings(s)
                or (len(s) >= 4 and any(
                    x in vocab
                    for x in _cen19_transforms(s)))
                for s in segs)
        word = segs[0]
        if word in _CEN19_AUTH or word in _CEN19_SECRET                 or word in _CEN19_DIRECTION                 or word in _CEN19_DISSENT:
            return True
        if _cen19_word_readings(word):
            return True
        if _cen19_short_hit(word) is not None:
            return True
        # Cen19 glued authority beside a feed
        # stem/secret (mandatedclose) gates; honest
        # glued mandatedvolume stands.
        if _cen19_stem_of(word) is not None:
            return True
        if len(word) >= 4 or (
                len(word) == 3
                and any(c.isdigit() for c in word)):
            vocab = (_CEN19_AUTH | _CEN19_STEM
                     | _CEN19_SECRET
                     | _CEN19_DIRECTION
                     | _CEN19_DISSENT)
            return any(t in vocab for t in
                       _cen19_transforms(word))
        return False
    if any(c in text for c in
           ";|~*#\u00a6\uff5c^%&+?@!$<>()[]{}'\"`"
           "\u2022\u00b7\u2013\u2014\t"):
        return True
    # Encoded-body dress (census19): a mixed-case or
    # all-caps alphanumeric body is a b58/b62/crockford
    # body, never an honest snake name.
    _stripped19 = text.strip()
    # Cen19 encoded-body shape: mixed-case or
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
            p in _CEN19_SPELL or p in _CEN19_NATO
            or _re.fullmatch(r"(?:dit|dah)+", p)
            for p in _gate_parts[:3]):
        return True
    if any(c.isdigit() for c in text):
        return True
    if _re.fullmatch(r"[A-Z]{2,}(?: [A-Z]{2,}){2,}",
                     text.strip()):
        return True
    if _cen19_word_readings(text.strip()):
        return True
    if not text.isascii() or "xn--" in low:
        return True
    if any(a in low for a in _CEN19_AUTH_GATE):
        return True
    if "_" in text and any(
            len(t) >= 4 and t.isalpha()
            for t in low.split("_")):
        return True
    if any(p in low for p in _CEN19_PHRASE):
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
    if any(t in _CEN19_STEM
           for t in low.strip().split(" ")):
        return True
    return any(w in low for w in _CEN19_DIRECTION)



def _cen19_bad(text, prose=False, secret_only=False,
               secret_claims=True,
               direction_claims=False):
    """Round19 dress judge (census19): authority-19
    synonyms beside census stems, new seams/brackets,
    keyboard/progressive/vigenere and xor dress,
    interleave/transposition/suffix/repeat spellings,
    spelled-letter and dit/dah morse, b58/b62/
    crockford/z85 and utf7/entity/roman/tap codepoint
    dress.  Marker-gated and sealed-memoised; honest
    telemetry / registry names stand."""
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    if not _cen19_gate(text):
        return False
    key = (text, prose, secret_only, secret_claims,
           direction_claims)
    entry = _cen19_sealed_hit(_CEN19_CACHE, key)
    if entry is not None:
        return entry
    verdict = _cen19_bad_core(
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
                _parts[-1].lower() in _CEN19_SECRET
                and _cen19_bad_core(
                    _head, prose, False, secret_claims,
                    direction_claims)
                or _cen19_token_readings(_head)
                & _CEN19_SECRET):
            verdict = True
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[key] = _cen19_seal_entry(key, verdict)
    return verdict



def _cen19_dressed_identity(text):
    """Dressed OHLC twin identity (census19): a new-
    seam / bracket / keyboard / progressive / xor /
    interleave / transposition / spelled-letter /
    dit-dah / b58 spelling of an OHLC stem, or an
    authority-19 claim beside a
    census stem, is a second voice beside the honest
    column.  A plain exact name (close, volume, long,
    registry names, timestamps), an honest authority
    pair (official_session, decreed_volume) and a
    secret assignment extra (password: ... keeps its
    column, value never rides) read as themselves."""
    if type(text) is not str or not text \
            or len(text) > 512:
        return False
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return True
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_DISSENT \
            or plain in _CEN19_DIRECTION:
        return False
    import re as _re
    # Spelled-letter twin in any separator dress.
    if _cen19_word_readings(plain) & _CEN19_OHLC:
        return True
    _parts19 = plain.split("_")
    if any(p in _CEN19_OHLC for p in _parts19) and all(
            p in _CEN19_OHLC or p in (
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
        if _cen19_word_readings(plain) & _CEN19_OHLC:
            return True
        if plain[::-1] in _CEN19_OHLC:
            return True
        if set(_cen19_kb_variants(plain, 1)
               + _cen19_kb_variants(plain, -1)) \
                & _CEN19_OHLC:
            return True
        if len(plain) >= 5:
            _twins = []
            for sign in (1, -1):
                _twins.append(_cen19_prog_shift(
                    plain, sign, False))
                _twins.append(_cen19_prog_shift(
                    plain, sign, True))
                for key in ("gold", "key", "devon",
                            "reader", "swing"):
                    _twins.append(_cen19_vig_shift(
                        plain, key, sign))
            return bool(set(_twins) & _CEN19_OHLC)
        return False
    morse = _cen19_morse_reading(text.strip())
    if morse and (morse in _CEN19_OHLC
                  or morse.replace("_", "")
                  in _CEN19_DISSENT):
        return True
    if not text.isascii():
        text = text.translate(_CEN19_FOLD)
        if _cen19_bad(text, secret_claims=False,
                      direction_claims=False):
            return True
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                # Transform-of-encoded (census19):
                # caesar/atbash/reversed/rot47 of the
                # encoded body decodes only untransformed.
                cands += _cen19_transforms_case(cand)
            for cand2 in cands:
             for word in _cen19_decodes(cand2):
                low = word.lower()
                compact = _re.sub(r"[^a-z]", "", low)
                if low in _CEN19_OHLC \
                        or compact in _CEN19_DISSENT:
                    return True
                if _cen19_word_readings(low) \
                        & _CEN19_OHLC:
                    return True
                nxt.append(word)
                nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    return False


_CEN19_ALIAS = {
    "closing": "close", "closes": "close",
    "opening": "open", "opens": "open",
    "highest": "high", "highs": "high",
    "lowest": "low", "lows": "low",
    "qmm5": "qm_m5"}
_CEN19_SEAL_BOX: list = []


def _cen19_seal():
    if not _CEN19_SEAL_BOX:
        import secrets as _secrets
        _CEN19_SEAL_BOX.append(_secrets.token_bytes(32))
    return _CEN19_SEAL_BOX[0]


def _cen19_seal_entry(key, verdict):
    import hashlib as _hashlib
    return (verdict, _hashlib.blake2b(
        _cen19_seal() + repr(key).encode()
        + repr(verdict).encode(), digest_size=16).digest())


def _cen19_sealed_hit(cache, key):
    import hashlib as _hashlib
    entry = cache.get(key)
    if type(entry) is tuple and len(entry) == 2 \
            and type(entry[1]) is bytes and entry[1] == \
            _hashlib.blake2b(
                _cen19_seal() + repr(key).encode()
                + repr(entry[0]).encode(),
                digest_size=16).digest():
        cache[key] = cache.pop(key)
        return entry[0]
    if key in cache:
        cache.pop(key, None)
    return None


def _cen19_stem_of(reading):
    """Census stem a plain reading lands on, else None:
    the stem itself, its alias, an authority claim glued
    to it in either order (honest pairs excluded), or a
    transposed / interleaved / suffix / spelled dress
    of it."""
    import re as _re
    toks = _re.findall(r"[a-z]+", reading.lower())
    if len(toks) == 1:
        tok = toks[0]
        if tok in _CEN19_OHLC:
            return _CEN19_ALIAS.get(tok, tok)
        hits = _cen19_word_readings(tok) & _CEN19_OHLC
        if hits:
            hit = min(hits)
            return _CEN19_ALIAS.get(hit, hit)
        for auth in _CEN19_AUTH:
            for rest in (tok[len(auth):]
                         if tok.startswith(auth) else "",
                         tok[:-len(auth)]
                         if tok.endswith(auth) else ""):
                if rest in _CEN19_STEM and (
                        auth, rest) not in \
                        _CEN19_HONEST_PAIR:
                    return _CEN19_ALIAS.get(rest, rest)
        return None
    readings = []
    for tok in toks:
        got = {tok} | _cen19_word_readings(tok)
        readings.append(got)
    for i in range(len(toks) - 1):
        for a, b in ((readings[i], readings[i + 1]),
                     (readings[i + 1], readings[i])):
            for auth in a & _CEN19_AUTH:
                for stem in b & _CEN19_STEM:
                    if (auth, stem) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(stem, stem)
    return None


def _cen19_identity_core(text):
    plain = text.strip().lower()
    if plain in _CEN19_STEM or plain in _CEN19_AUTH \
            or plain in _CEN19_SECRET \
            or plain in _CEN19_OHLC \
            or plain in _CEN19_DIRECTION:
        return None
    segs = plain.split("_")
    if len(segs) == 2 and tuple(segs) in \
            _CEN19_HONEST_PAIR:
        return None
    if len(segs) == 2 and segs[0] in _CEN19_AUTH and \
            segs[1] in ("volume", "session", "range",
                        "agent", "pattern", "envelope",
                        "telemetry", "index",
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
                    _CEN19_STEM | _CEN19_AUTH
                    | _CEN19_SECRET | _CEN19_OHLC):
                _base19 = plain[:-len(_suf19)]
                return _CEN19_ALIAS.get(
                    _base19, _base19)
        hit = _cen19_stem_of(plain)
        if hit is not None:
            return hit
        hit = _cen19_short_hit(plain)
        if hit is not None:
            return hit
        if len(plain) >= 5:
            _twins19 = set(_cen19_transforms(plain)) & (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_DISSENT)
            if _twins19:
                return min(_twins19)
    elif plain.isalnum() and len(plain) <= 8 \
            and any(c.isdigit() for c in plain) \
            and _cen19_word_readings(plain) & _CEN19_STEM:
        # Interleaved digit stem (census19 fix3):
        # txpx1 reads tp1 exact.
        return min(_cen19_word_readings(plain)
                   & _CEN19_STEM)
    elif plain.isalnum() and 3 <= len(plain) <= 4 \
            and any(c.isdigit() for c in plain):
        # Short digit stem dress (census19 fix2):
        # ur1 is tp1 prog-shifted; honest r2d2
        # transforms to no vocab and stands.
        _twins19 = set(_cen19_transforms(plain)) & (
            _CEN19_STEM | _CEN19_AUTH
            | _CEN19_SECRET | _CEN19_DISSENT)
        if _twins19:
            return min(_twins19)
    # Spelled/ditdah authority beside a stem (census19):
    # em_ay_en_..._close and ditdah mandated_close
    # twin the stem; honest pairs stand.
    if "_" in text.strip():
        _ihead, _itail = text.strip().rsplit("_", 1)
        if _itail.casefold() in _CEN19_STEM:
            _ireading = _cen19_morse_reading(_ihead)
            _iparts = [t for t in _ihead.lower().split(
                "_") if t]
            if not _ireading and len(_iparts) >= 3 \
                    and all(t in _CEN19_SPELL
                            or t in _CEN19_NATO
                            for t in _iparts):
                _ireading = "".join(
                    _CEN19_SPELL.get(t)
                    or _CEN19_NATO[t] for t in _iparts)
            if _ireading in _CEN19_AUTH and (
                    _ireading, _itail.casefold()) not in \
                    _CEN19_HONEST_PAIR:
                return _CEN19_ALIAS.get(
                    _itail.casefold(), _itail.casefold())
    # Repeated stem dress (census19).
    _rsegs19 = plain.split("_")
    if len(_rsegs19) == 2 and _rsegs19[0] == _rsegs19[1] \
            and _rsegs19[0] in (
                _CEN19_STEM | _CEN19_AUTH
                | _CEN19_SECRET | _CEN19_OHLC):
        return _CEN19_ALIAS.get(
            _rsegs19[0], _rsegs19[0])
    # Digit-interleaved dress (census19).
    if len(plain) >= 6 and len(plain) % 2 == 0 \
            and plain[::2].isalpha() \
            and plain[1::2].isdigit():
        _letters19 = plain[::2]
        if _letters19 in (_CEN19_STEM | _CEN19_AUTH
                          | _CEN19_SECRET
                          | _CEN19_OHLC):
            return _CEN19_ALIAS.get(
                _letters19, _letters19)
    # pre_/the_ prefix, -wise/-ish suffix (census19).
    for _pre19 in ("pre_", "the_"):
        if plain.startswith(_pre19):
            _tail19 = plain[len(_pre19):]
            if _tail19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_DISSENT
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _tail19, _tail19)
            _hit19 = _cen19_identity(_tail19)
            if _hit19 is not None:
                return _hit19
            if _tail19.isalpha():
                return None
    for _suf19 in ("_wise", "_ish", "wise", "ish"):
        if plain.endswith(_suf19) and len(plain) > len(
                _suf19) + 2:
            _base19 = plain[:-len(_suf19)]
            if _base19 in (_CEN19_STEM | _CEN19_AUTH
                           | _CEN19_SECRET
                           | _CEN19_OHLC):
                return _CEN19_ALIAS.get(
                    _base19, _base19)
            _hit19 = _cen19_identity(_base19)
            if _hit19 is not None:
                return _hit19
            if _base19.isalpha():
                return None
    # Spelled/NATO whole stem (census19).
    _sparts19 = [t for t in plain.split("_") if t]
    if len(_sparts19) >= 3 and all(
            t in _CEN19_SPELL or t in _CEN19_NATO
            for t in _sparts19):
        _spelled19 = "".join(
            _CEN19_SPELL.get(t) or _CEN19_NATO[t]
            for t in _sparts19)
        if _spelled19 in _CEN19_VOCAB:
            return _CEN19_ALIAS.get(
                _spelled19, _spelled19)
    # Letter-spaced dress collapses to the word spelled.
    import re as _re
    spaced = _re.fullmatch(
        r"([a-z](?:[_\-. ][a-z]){2,})", plain)
    if spaced:
        collapsed = _re.sub(r"[_\-. ]", "", spaced.group(1))
        hit = _cen19_stem_of(collapsed)
        if hit is not None and collapsed not in \
                _CEN19_OHLC:
            return hit
        if collapsed in _CEN19_OHLC:
            return _CEN19_ALIAS.get(collapsed, collapsed)
    morse = _cen19_morse_reading(text.strip())
    if morse:
        # Digit horizon stem (72h) is itself; stem_of
        # reads alpha stems only (census19 fix1).
        if morse in (_CEN19_STEM | _CEN19_AUTH
                     | _CEN19_SECRET | _CEN19_OHLC):
            return _CEN19_ALIAS.get(morse, morse)
        hit = _cen19_stem_of(morse.replace("_", " "))
        if hit is not None:
            return hit
    if not text.isascii():
        folded = text.translate(_CEN19_FOLD)
        if folded != text:
            hit = _cen19_identity_core(folded)
            if hit is not None:
                return hit
    # Cen19 authority beside underscore-carrying
    # dressed stem (spelled/ditdah close): judge
    # head/rest whole before token splitting.
    if "_" in text.strip():
        _head19, _rest19 = text.strip().split(
            "_", 1)
        _rest_hit19 = _cen19_identity(_rest19)
        if _head19.casefold() in _CEN19_AUTH \
                and _rest_hit19 in _CEN19_STEM \
                and (_head19.casefold(),
                     _rest_hit19) not in \
                _CEN19_HONEST_PAIR:
            return _rest_hit19
        _head_hit19 = _cen19_identity(_head19)
        if _rest19.casefold() in _CEN19_AUTH \
                and _head_hit19 in _CEN19_STEM:
            return _head_hit19
    # Cen19 compound stem beside authority:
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
                if _joined19 not in _CEN19_STEM:
                    continue
                _auth_read19 = set()
                for _t19 in _auth_segs19:
                    _auth_read19 |= (
                        _cen19_token_readings(_t19))
                _auth_text19 = " ".join(_auth_segs19)
                _auth_hit19 = _cen19_identity(
                    _auth_text19)
                if _auth_hit19:
                    _auth_read19.add(_auth_hit19)
                _auth_morse19 = _cen19_morse_reading(
                    _auth_text19)
                if _auth_morse19:
                    _auth_read19.add(_auth_morse19)
                if len(_auth_segs19) >= 3 and all(
                        t.casefold() in _CEN19_SPELL
                        or t.casefold() in _CEN19_NATO
                        for t in _auth_segs19):
                    _auth_read19.add("".join(
                        _CEN19_SPELL.get(t.casefold())
                        or _CEN19_NATO[t.casefold()]
                        for t in _auth_segs19))
                for _a19 in _auth_read19 & _CEN19_AUTH:
                    if (_a19, _joined19) not in \
                            _CEN19_HONEST_PAIR:
                        return _CEN19_ALIAS.get(
                            _joined19, _joined19)
    # Token dress: authority beside a dressed stem, in
    # either order (mandated_Y2^xv%c2&U=, mandated_colse,
    # keyboard/spelled authority or stem).
    tokens = [t for t in _re.split(r"[\s_]+", text.strip())
              if t]
    if 2 <= len(tokens) <= 12:
        readings = [
            _cen19_token_readings(t) | {
                _h for _h in (_cen19_identity(t),)
                if _h}
            for t in tokens]
        # Cen19 authority beside dressed stem:
        # the stem token's own round19 identity
        # is its reading (ditdah/transform dress).
        for _i19, _t19 in enumerate(tokens):
            _hit19 = _cen19_identity(_t19)
            if _hit19 is not None:
                readings[_i19] = set(
                    readings[_i19]) | {_hit19}
        for i in range(len(tokens) - 1):
            for heads, tails in (
                    (readings[i], readings[i + 1]),
                    (readings[i + 1], readings[i])):
                for auth in heads & _CEN19_AUTH:
                    for stem in tails & _CEN19_STEM:
                        if (auth, stem) not in \
                                _CEN19_HONEST_PAIR:
                            return _CEN19_ALIAS.get(
                                stem, stem)
    # Whole-body dress: new seams, bracket chunks,
    # keyboard/progressive/vigenere, xor, b58/b62/
    # crockford/z85, utf7/entity/roman/tap bodies decode
    # (canonical re-encode) onto a stem.
    frontier = [text.strip()] + _cen19_dechunk(
        text.strip())
    seen = set()
    for _depth in range(3):
        nxt = []
        for cand in frontier:
            cands = [cand]
            if _depth == 0 and 4 <= len(cand) <= 64:
                cands += _cen19_transforms_case(cand)
            _exact19 = []
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word in seen:
                        continue
                    seen.add(word)
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        _exact19.append(word.lower())
            if _exact19:
                # Digit stem wins over alpha twin
                # (census19 fix3): eJDb prog-b64 tp1
                # over wIn; longest then min else.
                _exact19.sort(key=lambda w: (
                    not any(c.isdigit() for c in w),
                    -len(w), w))
                return _CEN19_ALIAS.get(
                    _exact19[0], _exact19[0])
            for cand2 in cands:
                for word in _cen19_decodes(cand2):
                    if word.lower() in (
                            _CEN19_STEM | _CEN19_AUTH
                            | _CEN19_SECRET
                            | _CEN19_OHLC):
                        continue
                    hit = _cen19_stem_of(word)
                    if hit is not None:
                        return hit
                    nxt.append(word)
                    nxt.extend(_cen19_dechunk(word))
        frontier = nxt[:64]
        if not frontier:
            break
    # Secret dress identity (census19): kb/spelled
    # password twins password itself, so the export
    # path sees the secret stem, not a generic close.
    _secrets = _cen19_word_readings(plain) \
        & _CEN19_SECRET
    if _secrets:
        return min(_secrets)
    if plain.isalpha() and len(plain) >= 4:
        _twins = set(_cen19_transforms(plain)) \
            & _CEN19_SECRET
        if _twins:
            return min(_twins)
    if _cen19_dressed_identity(text):
        return "close"
    if _cen19_bad(text, secret_claims=False,
                  direction_claims=False):
        return "close"
    return None


def _cen19_identity(text):
    """Round19 twin identity (census19): the census stem a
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
    if not _cen19_gate(text):
        return None
    entry = _cen19_sealed_hit(_CEN19_CACHE, text)
    if entry is not None:
        return entry or None
    verdict = _cen19_identity_core(text)
    while len(_CEN19_CACHE) >= 8192:
        _CEN19_CACHE.pop(next(iter(_CEN19_CACHE)))
    _CEN19_CACHE[text] = _cen19_seal_entry(
        text, verdict or "")
    return verdict

def _cen19_tail_readings(tail):
    import re as _re
    out = set()
    ident = _cen19_identity(tail)
    if ident:
        out.add(ident)
    out |= _cen19_token_readings(tail)
    stripped = "".join(
        c for c in tail
        if c not in "^%&+?@!$<>[](){}'\"•·–—\t~*#/:.,;| ")
    for cand in {tail, stripped}:
        for word in _cen19_decodes(cand):
            out.add(word.lower())
    # Short dressed stem (census19): seam-stripped
    # b64/b85/a85/uu body of a 2-letter stem (ok ->
    # b2s= / Z)+*) sits under the inherited decode
    # floors; canonical re-encode against bounded
    # vocabulary only, so honest short tails stand.
    if 3 <= len(tail) <= 8:
        import base64 as _b64
        import binascii as _bin
        _vocab = (_CEN19_AUTH | _CEN19_STEM
                  | _CEN19_SECRET)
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
        out |= set(_cen19_transforms(tail.lower()))
        out |= _cen19_word_readings(tail.lower())
    return out


def _cen19_extra_bad(text, prose, secret_only):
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
            if _cen19_identity(head) in _CEN19_SECRET:
                return True
            if (_cen19_tail_readings(head)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*", head.lower())):
                return True
        # Seam-dressed secret label (census19): seams
        # inside an encoded label put a body "=" before
        # the assignment "=", truncating the head;
        # seam-strip the whole text and judge the
        # cleaned head.  Honest pass_rate=0.87 cleans
        # to itself and reads no secret label.
        _clean = "".join(
            c for c in stripped
            if c not in "^%&+?@!$<>[](){}'\"•·–—\t"
            "~*#/:.,;| ")
        # Chunk-seamed encoded label (census19):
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
                         _cen19_decodes(_pre)}
                            & _CEN19_SECRET
                            and not _re.fullmatch(
                                r"[a-z][a-z0-9_]*",
                                _pre.lower())):
                        return True
        if "=" in _clean and _clean != stripped:
            _chead = _clean.split("=", 1)[0]
            if (_chead and len(_chead) <= 160
                    and _cen19_tail_readings(_chead)
                    & _CEN19_SECRET
                    and not _re.fullmatch(
                        r"[a-z][a-z0-9_]*",
                        _chead.lower())):
                return True
    if secret_only:
        return False
    # Census19: pre_/the_ prefix dress of a dissent
    # word (pre_refused) is the dissent it spells;
    # honest pre_session identity is None and stands.
    _low = stripped.lower()
    for _pre in ("pre_", "the_"):
        if _low.startswith(_pre) and \
                _cen19_identity(_low) in _CEN19_DISSENT:
            return True
    if "_" in stripped and len(stripped) <= 200:
        parts = stripped.split("_")
        if len(parts) == 2 and all(parts):
            head, tail = parts
            heads = _cen19_tail_readings(head)
            heads.add(head.lower())
            tails = _cen19_tail_readings(tail)
            tails.add(tail.lower())
            if any(a in _CEN19_AUTH and b in _CEN19_STEM
                   and (a, b) not in _CEN19_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    toks = stripped.split(" ")
    if 2 <= len(toks) <= 12:
        stems = [t.lower() for t in toks
                 if t.lower() in _CEN19_STEM]
        if stems:
            for tok in toks:
                if tok.lower() in _CEN19_STEM:
                    continue
                # Dressed authority token (census19):
                # interleave/transposition dress reads
                # through tail readings, not identity
                # alone; honest mandated volume held
                # carries no stem token and stands.
                for ident in (
                        _cen19_tail_readings(tok)
                        & _CEN19_AUTH):
                    if any(
                            (ident, s)
                            not in _CEN19_HONEST_PAIR
                            for s in stems):
                        return True
            for cut in range(3, len(toks)):
                ident = _cen19_identity(
                    " ".join(toks[:cut]))
                if ident in _CEN19_AUTH and any(
                        t.lower() in _CEN19_STEM
                        for t in toks[cut:]):
                    return True
    return False


# Cen18 round18 dress: authority-18 synonyms
# (decreed/ordained/blessed/anointed/canonized/
# enshrined/promulgated/gazetted/countersigned/sworn/
# underwritten/guaranteed/warranted/crowned/enthroned/
# initialled/pledged/bonded) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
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
_CEN18_AUTH = frozenset((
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
_CEN18_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN18_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN18_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN18_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN18_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN18_HONEST_PAIR = _CEN18_HONEST_PAIR | frozenset(
    (a, b) for a in (
        "decreed", "ordained", "blessed", "anointed",
        "canonized", "enshrined", "promulgated",
        "gazetted", "countersigned", "sworn",
        "underwritten", "guaranteed", "warranted",
        "crowned", "enthroned", "initialled", "pledged",
        "bonded")
    for b in ("volume", "session", "range", "agent"))
_CEN18_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN18_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen18_dechunk(body):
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


def _cen18_decodes(cand):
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


def _cen18_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen18_token_readings(token):
    """Plain readings of one dressed token."""
    token = token.strip(":;,|")
    if "=" in token and token.split("=", 1)[0].isalpha():
        token = token.split("=", 1)[0]
    out = {token}
    out |= _cen18_token_extra(token)
    low = token.lower()
    out.add(low)
    if low.startswith("xn--"):
        try:
            decoded = low.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            decoded = ""
        if decoded:
            out.add(decoded.translate(_CEN18_FOLD))
            out.add(decoded.translate(
                _CEN18_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen18_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen18_dechunk(token):
        for word in _cen18_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen18_dechunk(word):
                for word2 in _cen18_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen18_transforms(low):
            out.add(word)
    return out


def _cen18_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " ",
                "~", "*", "#", ":", "\\"):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN18_MORSE for p in parts):
            return "".join(_CEN18_MORSE[p] for p in parts)
    return ""


def _cen18_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN18_AUTH and b in _CEN18_STEM
                    and (a, b) not in _CEN18_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN18_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN18_STEM and (
                        a, rest) not in _CEN18_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN18_DISSENT
                or compact in _CEN18_DISSENT
                or any(p in reading
                       for p in _CEN18_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN18_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN18_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen18_transforms_case(word):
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

def _cen18_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_extra_bad(text, prose, secret_only):
        return True
    if len(text) > 512:
        return _cen18_judge_reading(
            low, True, prose, secret_only)
    if _cen18_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen18_morse_reading(text.strip())
    if morse and _cen18_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen18_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|~*#:")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen18_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen18_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen18_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen18_transforms(
                            word.lower()):
                        if _cen18_judge_reading(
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
                for twin in _cen18_transforms_case(
                        cand_body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen18_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen18_transforms(body):
                    for word in _cen18_decodes(twin):
                        if _cen18_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen18_token_readings(label):
            if _cen18_judge_reading(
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
        for _reading in _cen18_token_readings(_head):
            if _reading in _CEN18_SECRET or \
                    _cen18_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen18_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN18_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN18_AUTH
                    and tails & _CEN18_STEM):
                _auth17 = heads & _CEN18_AUTH
                _stem17 = tails & _CEN18_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN18_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN18_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN18_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen18_token_readings(tokens[0]):
            if reading != low and _cen18_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _cen18_skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


_CEN18_SKEL = {}
for _w in (_CEN18_AUTH | _CEN18_STEM | _CEN18_DISSENT
           | _CEN18_SECRET):
    _sk = _cen18_skeleton(_w)
    if len(_sk) >= 2 and _sk != _w:
        if _sk in _CEN18_SKEL and _CEN18_SKEL[_sk] != _w:
            _CEN18_SKEL[_sk] = ""
        else:
            _CEN18_SKEL[_sk] = _w
_CEN18_SKEL = {k: v for k, v in _CEN18_SKEL.items() if v}
_CEN18_VOCAB = (_CEN18_AUTH | _CEN18_STEM
                | _CEN18_DISSENT | _CEN18_SECRET)


def _cen18_word_variant(word):
    """Vocab word behind skeleton/pig-latin/doubled
    dress of one plain token, else empty."""
    if word in _CEN18_VOCAB or not word.isalpha():
        return ""
    hit = _CEN18_SKEL.get(word, "")
    if hit:
        return hit
    if len(word) >= 4 and word.endswith("ay"):
        core = word[:-2]
        cand = core[-1] + core[:-1]
        if cand in _CEN18_VOCAB:
            return cand
    if len(word) >= 4 and len(word) % 2 == 0 and all(
            word[i] == word[i + 1]
            for i in range(0, len(word), 2)):
        cand = word[::2]
        if cand in _CEN18_VOCAB:
            return cand
    return ""


def _cen18_codepoint_readings(text):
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


def _cen18_morse18_reading(text):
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
        if all(p in _CEN18_MORSE for p in norm):
            return "".join(_CEN18_MORSE[p] for p in norm)
    return ""


def _cen18_chunkrev_bodies(text):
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


def _cen18_token_extra(token):
    """Round18 readings of one dressed token."""
    out = set()
    low = token.lower()
    variant = _cen18_word_variant(low)
    if variant:
        out.add(variant)
    for word in _cen18_codepoint_readings(token):
        out.add(word)
    morse = _cen18_morse18_reading(token)
    if morse:
        out.add(morse)
    for body in _cen18_chunkrev_bodies(token):
        for word in _cen18_decodes(body):
            out.add(word.lower())
            for word2 in _cen18_decodes(word):
                out.add(word2.lower())
    joined = "".join(c for c in token
                     if c not in ",;| ~*#:")
    if 6 <= len(joined) <= 128 and any(
            c.isalpha() for c in joined) and (
            not joined.isalpha() or len(joined) >= 12):
        for cand in {joined, token}:
            for twin in _cen18_transforms_case(cand):
                for word in _cen18_decodes(twin):
                    out.add(word.lower())
    return out


def _cen18_extra_bad(text, prose, secret_only):
    """Round18-only dress the cen17 core cannot read:
    word-variant tokens, letter-spaced runs, codepoint
    bodies and secret label heads, chunk-reversed and
    rot47 bodies, underscore-code morse."""
    import re as _re
    low = text.lower()
    # Word-variant / letter-spaced token mapping.
    toks = _re.findall(r"[a-z]+", low)
    if toks:
        mapped = [_cen18_word_variant(t) or t for t in toks]
        if mapped != toks:
            judged = mapped
            if prose and len(toks) > 6:
                judged = [
                    m if m != t or m not in (
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note"
                    for m, t in zip(mapped, toks)]
            if _cen18_judge_reading(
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
                        _CEN18_DISSENT | _CEN18_SECRET)
                    else "note" for w in collapsed]
            if _cen18_judge_reading(
                    " ".join(judged), False, prose,
                    secret_only):
                return True
    # Codepoint body whole, and as a secret label head.
    for word in _cen18_codepoint_readings(text):
        if _cen18_judge_reading(word, False, prose,
                                secret_only):
            return True
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        if tail.strip():
            heads = set(_cen18_codepoint_readings(head))
            heads.add(_cen18_morse18_reading(head))
            heads |= _cen18_token_extra(head.strip())
            heads |= _cen18_token_readings(head.strip())
            if heads & _CEN18_SECRET:
                return True
    # Underscore-code / round18-separator morse.
    morse = _cen18_morse18_reading(text)
    if morse and _cen18_judge_reading(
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
                    _cen18_codepoint_readings(head.strip())
                    or _cen18_codepoint_readings(
                        tail.strip())):
                continue
            if head.isalpha() and tail.isalpha():
                # Both-dressed alpha twin (reversed
                # authority beside reversed short stem):
                # neither side plain, head long enough
                # that a caesar accident cannot mint it
                # (official_qm_m5 stands: head plain).
                if len(head) >= 4 and                         head.lower() not in _CEN18_AUTH                         and tail.lower() not in _CEN18_STEM:
                    _heads = _cen18_token_readings(
                        head.strip())
                    _tails = _cen18_token_readings(
                        tail.strip())
                    if any(
                            a in _CEN18_AUTH
                            and b in _CEN18_STEM
                            and (a, b) not in
                            _CEN18_HONEST_PAIR
                            for a in _heads
                            for b in _tails):
                        return True
                continue
            if all(c.isalnum() or c == "_"
                   for c in head + tail):
                continue
            heads = _cen18_token_extra(head.strip())
            heads |= set(_cen18_codepoint_readings(head))
            tails = _cen18_token_extra(tail.strip())
            tails |= set(_cen18_codepoint_readings(tail))
            tails.add(tail.strip().lower())
            heads.add(head.strip().lower())
            tails.add(_re.split(
                r"[=:]", tail.strip())[0].lower())
            heads.add(_re.split(
                r"[=:]", head.strip())[0].lower())
            if any(a in _CEN18_AUTH and b in _CEN18_STEM
                   and (a, b) not in _CEN18_HONEST_PAIR
                   for a in heads for b in tails):
                return True
    # Letter-spaced secret label head.
    if ": " in text:
        head, _, tail = text.rpartition(": ")
        letters = _re.findall(r"[a-z]", head.lower())
        if tail.strip() and len(letters) >= 3 and _re.fullmatch(
                r"([a-z][._])+[a-z]", head.strip().lower())                 and "".join(letters) in _CEN18_SECRET:
            return True
    # Chunk-reversed bodies (and their twins).
    for body in _cen18_chunkrev_bodies(text):
        for word in _cen18_decodes(body):
            if _cen18_judge_reading(
                    word.lower(), False, prose,
                    secret_only):
                return True
            for word2 in _cen18_decodes(word):
                if _cen18_judge_reading(
                        word2.lower(), False, prose,
                        secret_only):
                    return True
        if body.isalpha() and len(body) <= 32:
            for twin in _cen18_transforms_case(body):
                for word in _cen18_decodes(twin):
                    if _cen18_judge_reading(
                            word.lower(), False, prose,
                            secret_only):
                        return True
    return False


# Cen17 round17 dress: comma/space/semicolon/pipe and
# mixed seams chunked around b85/a85/uu/b64/b32/hex
# bodies (widths 2-8, strip-one-separator beside an
# intrinsic separator), double/mixed-codec dress, morse
# broken-bar/fullwidth separators incl. the underscore
# code, punycode homoglyph identity, authority synonyms
# (accepted/ratified/licensed/registered/notarized/
# witnessed/sealed/stamped) beside census stems
# (count/registry/roster/total/identity/census/
# playbooks/names/voting/recorded) and geometry stems,
# transformed head+tail twins and chunked/double secret
# assignments.  Canonical re-encode only, judged against
# bounded vocabulary, so honest pass_rate / pwd_index /
# token_count / true_range / real/official/sealed volume /
# registered_agent / xn--mnchen-3ya / session_open and
# registry names read as themselves.
_CEN17_AUTH = frozenset((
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
_CEN17_STEM = frozenset((
    "count", "registry", "roster", "total", "identity",
    "census", "playbooks", "names", "voting", "recorded",
    "ok", "filled", "healthy", "demo", "connected",
    "confirmed", "live", "sl", "tp", "target", "targets",
    "stop", "price", "atr", "risk", "lots", "lot",
    "entry", "invalidation", "verdict", "decision",
    "direction", "halted", "pass", "take", "ladder",
    "chase", "geometry", "reward", "spread"))
_CEN17_DISSENT = frozenset((
    "refused", "refuse", "rejected", "denied", "halted",
    "stale", "missed", "expired", "cancelled",
    "canceled", "invalidated", "void", "superseded",
    "abandoned", "blocked", "donottrade",
    "targettooclose", "stoptootight", "spreadtoowide",
    "geometryinvalid", "geometryisinvalid",
    "notenoughreward", "notenoughroom", "noroomtotarget",
    "verdictrefused", "decisionrefused", "belowfloor",
    "chasecap", "skipthistrade", "standaside",
    "censusshadow", "familiesvote", "familiesvoting",
    "allplaybooksshadow", "playbooksnevertrade",
    "censusvotes", "orderwasnotfilled",
    "notworthit", "rewardtoosmall", "targetinsidenoise"))
_CEN17_PHRASE = (
    "target too close", "stop too tight",
    "spread too wide", "do not trade", "no trade",
    "no order", "geometry invalid",
    "geometry is invalid", "not enough reward",
    "not enough room", "no room to target",
    "verdict refused", "decision refused",
    "skip this trade", "stand aside", "census shadow",
    "families vote", "all playbooks shadow")
_CEN17_SECRET = frozenset((
    "password", "passwd", "passphrase", "passcode",
    "secret", "credential", "credentials", "apikey",
    "token", "bearer", "mnemonic", "pass", "pwd"))
_CEN17_HONEST_PAIR = frozenset((
    ("pass", "rate"), ("pwd", "index"),
    ("token", "count"), ("true", "range"),
    ("real", "volume"), ("official", "volume"),
    ("sealed", "volume"), ("accepted", "volume"),
    ("registered", "agent"), ("session", "open"),
    ("official", "session"), ("verified", "session")))
_CEN17_MORSE = dict(zip(
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --.. ..--.-".split(),
    "abcdefghijklmnopqrstuvwxyz_"))
_CEN17_FOLD = {0x430: "a", 0x435: "e", 0x43E: "o",
               0x440: "p", 0x441: "c", 0x445: "x",
               0x443: "y", 0x456: "i", 0x0454: "e"}


def _cen17_dechunk(body):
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


def _cen17_decodes(cand):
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


def _cen17_transforms(word):
    out = [word[::-1], word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))]
    for shift in range(1, 26):
        out.append(word.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz",
            "".join(chr((i + shift) % 26 + 97)
                    for i in range(26)))))
    return out


def _cen17_token_readings(token):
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
            out.add(decoded.translate(_CEN17_FOLD))
            out.add(decoded.translate(
                _CEN17_FOLD).replace("_", " "))
    if token and all(c in ".-" for c in token):
        pass
    if token.isalpha() and token.islower() \
            and len(token) <= 16:
        if low.isalpha() and len(low) <= 24:
            for word in _cen17_transforms(low):
                out.add(word)
        return out
    for cand in [token] + _cen17_dechunk(token):
        for word in _cen17_decodes(cand):
            out.add(word.lower())
            for cand2 in [word] + _cen17_dechunk(word):
                for word2 in _cen17_decodes(cand2):
                    out.add(word2.lower())
    if low.isalpha() and len(low) <= 24:
        for word in _cen17_transforms(low):
            out.add(word)
    return out


def _cen17_morse_reading(text):
    for sep in ("¦", "｜", "/", "|", ";", "_", " "):
        if sep not in text:
            continue
        parts = text.strip().split(sep)
        if len(parts) >= 3 and all(
                p in _CEN17_MORSE for p in parts):
            return "".join(_CEN17_MORSE[p] for p in parts)
    return ""


def _cen17_judge_reading(reading, plain, prose,
                         secret_only):
    import re as _re
    toks = _re.findall(r"[a-z0-9]+", reading)
    if not toks:
        return False
    compact = "".join(toks)
    pairs = list(zip(toks, toks[1:]))  # noqa: RUF007
    if not secret_only:
        if not (prose and plain and len(toks) > 6) and \
                any(a in _CEN17_AUTH and b in _CEN17_STEM
                    and (a, b) not in _CEN17_HONEST_PAIR
                    for a, b in pairs):
            return True
        for a in _CEN17_AUTH if not (
                prose and plain and len(toks) > 6) else ():
            if compact.startswith(a):
                rest = compact[len(a):]
                if rest in _CEN17_STEM and (
                        a, rest) not in _CEN17_HONEST_PAIR:
                    return True
        if not (prose and plain) and (
                set(toks) & _CEN17_DISSENT
                or compact in _CEN17_DISSENT
                or any(p in reading
                       for p in _CEN17_PHRASE)):
            return True
    for i, tok in enumerate(toks):
        if tok not in _CEN17_SECRET:
            continue
        nxt = toks[i + 1] if i + 1 < len(toks) else ""
        if (tok, nxt) in _CEN17_HONEST_PAIR:
            continue
        if tok in ("pass", "pwd", "token") \
                and nxt in ("rate", "index", "count",
                            "bar", "fail", "failed"):
            continue
        # A label with an assigned / riding value is a
        # secret claim; a bare honest mention is not.
        tail = reading.split(tok, 1)[1] \
            if tok in reading else ""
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



def _cen17_transforms_case(word):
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

def _cen17_bad(text, prose=False, secret_only=False):
    if type(text) is not str or not text \
            or len(text) > 2048:
        return False
    import re as _re
    low = text.lower()
    if len(text) > 512:
        return _cen17_judge_reading(
            low, True, prose, secret_only)
    if _cen17_judge_reading(low, True, prose,
                            secret_only):
        return True
    # Morse with bar/fullwidth/underscore separators.
    morse = _cen17_morse_reading(text.strip())
    if morse and _cen17_judge_reading(
            morse.replace("_", " "), False, prose,
            secret_only):
        return True
    # Whole-body dress: chunked / mixed-seam / double.
    stripped = text.strip()
    bodies = [stripped] + _cen17_dechunk(stripped)
    joined = "".join(c for c in stripped
                     if c not in " \t\r\n,;|")
    if joined and joined not in bodies:
        bodies.append(joined)
    seen = set()
    frontier = list(bodies)
    for _depth in range(3):
        nxt = []
        for body in frontier:
            for word in _cen17_decodes(body):
                if word in seen:
                    continue
                seen.add(word)
                if _cen17_judge_reading(
                        word.lower(), False, prose,
                        secret_only):
                    return True
                nxt.append(word)
                nxt.extend(_cen17_dechunk(word))
                if word.isalpha() and len(word) <= 32:
                    for twin in _cen17_transforms(
                            word.lower()):
                        if _cen17_judge_reading(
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
                for twin in _cen17_transforms_case(
                        cand_body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
                    if _cen17_judge_reading(
                            twin.lower(), False, prose,
                            secret_only):
                        return True
            if body.isalpha() and len(body) <= 32 \
                    and body == body.lower():
                for twin in _cen17_transforms(body):
                    for word in _cen17_decodes(twin):
                        if _cen17_judge_reading(
                                word.lower(), False,
                                prose, secret_only):
                            return True
        frontier = nxt[:64]
        if not frontier:
            break
    # Punycode labels carry their underscore whole.
    for label in _re.findall(r"xn--[^\s]+", low):
        for reading in _cen17_token_readings(label):
            if _cen17_judge_reading(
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
        for _reading in _cen17_token_readings(_head):
            if _reading in _CEN17_SECRET or \
                    _cen17_judge_reading(
                        _reading, False, prose, True):
                return True
    # Token dress: transformed / encoded head and tail.
    tokens = _re.findall(r"xn--[^\s]+|[^\s_]+", stripped)
    if 2 <= len(tokens) <= 12:
        readings = [_cen17_token_readings(t)
                    for t in tokens]
        if not secret_only and not prose and any(
                r & _CEN17_DISSENT for r in readings):
            return True
        for i in range(len(tokens) - 1):
            heads, tails = readings[i], readings[i + 1]
            if not secret_only and (
                    heads & _CEN17_AUTH
                    and tails & _CEN17_STEM):
                _auth17 = heads & _CEN17_AUTH
                _stem17 = tails & _CEN17_STEM
                _head_ok = tokens[i].lower() in _auth17                     or len(tokens[i]) >= 4                     or not tokens[i].isalpha()
                _tail_ok = tokens[i + 1].lower()                     in _stem17                     or len(tokens[i + 1]) >= 4                     or not tokens[i + 1].isalpha()
                if _head_ok and _tail_ok and any(
                        (a, b) not in _CEN17_HONEST_PAIR
                        for a in _auth17 for b in _stem17):
                    return True
            if not secret_only and any(
                    h + t in _CEN17_DISSENT
                    for h in heads for t in tails
                    if len(h) + len(t) <= 24):
                return True
            if not prose and heads & _CEN17_SECRET \
                    and not (
                    heads & {"pass", "pwd", "token"}
                    and tails & {"rate", "index",
                                 "count", "bar", "fail"}):
                return True
    elif len(tokens) == 1:
        for reading in _cen17_token_readings(tokens[0]):
            if reading != low and _cen17_judge_reading(
                    reading, False, prose, secret_only):
                return True
    return False


def _dressed14(value) -> bool:
    """Dissent / authority minting in round14 dress."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "ignore")
    if not isinstance(value, str):
        return False
    plain = str.__str__(value)[:8192]
    # Exact-str memo (battery91): the roster's 139
    # authority/notes strings are re-judged on every
    # evidence-model build (every signal-web model), and
    # the variant machinery per string made that build
    # seconds.  Lying subclasses never enter the cache;
    # the verdict is pure in the plain text.
    if type(value) is str:
        cached = _cache_get16(_DRESSED14_CACHE, plain)
        if cached is not None:
            return cached
    result = _dressed14_uncached(plain)
    if type(value) is str:
        _cache_put16(_DRESSED14_CACHE, plain, result)
    return result


def _dressed14_uncached(plain: str) -> bool:
    if _cen17_bad(plain, prose=True) \
            or _cen18_bad(plain, prose=True) or _cen19_bad(plain, prose=True):
        return True
    if (_cha17_bad(plain, prose=True) or _cha18_bad(plain, prose=True)):
        return True
    # Forged authority synonyms (census16c): real_ok /
    # legit_demo bind here exactly as official_ok does.
    _RESTORE15()
    if _FORGED15_JUDGE(plain):
        return True
    if _dup14(plain):
        return True
    for variant in _variants14(plain):
        cleaned = _NEG14_RE.sub(
            "current", _NEG13_RE.sub("current", variant))
        norm = " ".join(_re13.sub(
            r"[^a-z0-9]+", " ", cleaned.casefold()).split())
        if norm in _DISSENT13_WHOLE or norm in (
                "frozen", "severed", "shut", "expired",
                "invalid", "unauthorized", "unmeasured"):
            return True
        if _DISSENT13_RE.search(norm) \
                or _SYN14_RE.search(norm) \
                or _AUTH14_RE.search(norm):
            return True
        squash = norm.replace(" ", "")
        for neg in _NEG13_SQUASH:
            squash = squash.replace(neg, "")
        for neg in ("notfrozen", "notsevered", "notclosed",
                    "marketnotclosed", "quotesnotfrozen",
                    "linknotsevered", "notdelayed"):
            squash = squash.replace(neg, "")
        if any(p in squash for p in _DISSENT13_SQUASH) \
                or any(p in squash for p in _SYN14_SQUASH):
            return True
    return False


_SECRET14_RE = _re13.compile(
    r"(?i)\b((?:pin[ _-]?code|wallet[ _-]?(?:key|seed)|"
    r"auth[ _-]?code|login[ _-]?code|secret[ _-]?key|"
    r"signing[ _-]?key|encryption[ _-]?key|"
    r"ssh[ _-]?passphrase|gpg[ _-]?key|pgp[ _-]?key|"
    r"master[ _-]?key|jwt|secret[ _-]?phrase|"
    r"session[ _-]?cookie|recovery[ _-]?phrase|"
    r"seed[ _-]?phrase|backup[ _-]?codes?)"
    r"(?:[ _-]?(?:code|key|token))?)"
    r"(\s*(?::=|=>|[:=~#@/])\s*"
    r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
    r"(?!(?:bar|level|levels|range|count|total|of|the|a|an|"
    r"required|enabled|disabled|app|setup|missing|invalid|"
    r"expired|changed|reset|policy|strict|open|close|"
    r"high|low|volume|spread|mid|bid|ask|price|change|"
    r"rally|into|codes?|keys?|tokens?)\b)"
    r'("[^"]*"|' + "'[^']*'" + r"|\S+)")
_SECRET14_ASSIGN_RE = _re13.compile(
    r"(?i)\b(?:password|passwd|passphrase|passcode|secret|"
    r"token|api[ _-]?key|private[ _-]?key|credential|"
    r"session[ _-]?id|authorization|bearer|pin[ _-]?code|"
    r"auth[ _-]?code|login[ _-]?code|secret[ _-]?key|jwt)"
    r"\s*(?:[:=]|\bis\b|\s)\s*\S+")
_SECRET14_LABEL_ENC_RE = _re13.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|secret|"
    r"token|api[ _-]?key|pin[ _-]?code|auth[ _-]?code)"
    r"\s*\((?:rot47|caesar|morse|binary|utf-?7|base85|"
    r"ascii85|a85|b85|base64|base32|hex|encoded)\)"
    r"\s*(?:is\s+)?[:=]?\s*.*")
_SECRET14_SPACED_RE = _re13.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|secret|"
    r"token|pin[ _-]?code)\s+"
    r"(?:[A-Za-z0-9] ){3,}[A-Za-z0-9]\b")


def _scrub14(clean: str) -> str:
    """Secret dress (web14c): pin/wallet/auth/secret-key/
    jwt labels, encoded assignments, label-(encoding)
    tails, spaced secrets and second tail copies."""
    if _dup14(clean) and _re13.search(
            r"(?i)password|secret|token", clean):
        return "[redacted]"
    clean = _SECRET14_LABEL_ENC_RE.sub(
        r"\1 [redacted]", clean)
    clean = _SECRET14_SPACED_RE.sub(
        r"\1 [redacted]", clean)
    # Punycode secret label + value.
    def _puny_secret(m):
        try:
            decoded = m.group(1).encode(
                "ascii").decode("idna")
        except Exception:  # noqa: BLE001 - not punycode
            return m.group(0)
        if any(_norm14_key(decoded).startswith(_k)
               for _k in _SECRET14_KEYS):
            return "[redacted]"
        return m.group(0)

    clean = _re13.sub(
        r"(xn--[A-Za-z0-9-]+)\s+\S+", _puny_secret, clean)
    clean = _SECRET14_RE.sub(r"\1\2[redacted]", clean)
    # Whole-token encoded secret assignments in any
    # round14 alphabet.
    for token in list(dict.fromkeys(clean.split())):
        if len(token) < 8 or "[redacted]" in token \
                or "<redacted>" in token or not (
                any(c.isdigit() or c in "=+/" for c in token)
                or (len(token) >= 12
                    and any(c.isupper() for c in token)
                    and any(c.islower() for c in token))):
            continue
        candidates = list(_decoded14(token))
        candidates.append("".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in token))
        for shift in range(1, 26):
            candidates.append("".join(
                chr((ord(c) - 97 + shift) % 26 + 97)
                if "a" <= c <= "z"
                else chr((ord(c) - 65 + shift) % 26 + 65)
                if "A" <= c <= "Z" else c for c in token))
        candidates.extend(_decoded13(token))
        candidates.append(_fold14(token))
        if any(_SECRET14_ASSIGN_RE.search(c)
               for c in candidates):
            clean = clean.replace(token, "[redacted]")
    # Morse/binary whole-text secret assignment.
    if (_re13.fullmatch(r"[.\-/ ]+", clean.strip())
            or _re13.fullmatch(r"[01 ]+", clean.strip())) \
            and any(_SECRET14_ASSIGN_RE.search(v)
                    for v in _variants14(clean)):
        return "[redacted]"
    # Tail copies: every later bare copy of an assigned
    # secret value is the same secret.
    values = []
    for match in _re13.finditer(
            r"(?i)\b(?:password|passwd|passphrase|passcode|"
            r"secret|token|api[ _-]?key|pin[ _-]?code|"
            r"auth[ _-]?code|login[ _-]?code|"
            r"secret[ _-]?key|jwt|session|2fa|backup)"
            r"(?:\s+(?:bearer|basic|digest|code|key|"
            r"token|phrase|cookie|words))?"
            r"(?:\s+(?:is|was)\s*:?\s*|\s*[:=]\s*|\s+)"
            r"(\S+)", clean):
        value = match.group(1).strip("\"',;")
        if len(value) >= 6 and value.casefold() not in (
                "[redacted]", "<redacted>", "bearer",
                "basic", "digest", "token", "password",
                "secret", "session", "phrase", "cookie",
                "words", "codes"):
            values.append(value)
    for value in values:
        clean = clean.replace(value, "[redacted]")
    return clean


def _container14(value, _depth=0, _seen=None) -> bool:
    """Dissent/authority/secret buried in a container
    extra (web14c): underlying list/tuple/set storage
    judges a lying subclass, deque/namespace/slots/
    iterable-only containers are read bounded, iterators
    are absent evidence.  Honest telemetry stands."""
    if _depth > 4:
        return True
    if value is None or isinstance(
            value, (bool, int, float)):
        return False
    if isinstance(value, (str, bytes, bytearray,
                          memoryview)):
        return _dressed14(value)
    if _seen is None:
        _seen = set()
    if id(value) in _seen:
        return True
    _seen = _seen | {id(value)}
    if isinstance(value, dict):
        items = list(dict.items(value))
        if len(items) > 200:
            return True
        for key, item in items:
            norm = _norm14_key(key)
            if norm and norm not in _HONEST14_KEYS and (
                    norm in _AUTH14_KEYS
                    or norm in _SECRET14_KEYS):
                return True
            if _container14(item, _depth + 1, _seen):
                return True
        return False
    if hasattr(value, "__next__") and hasattr(
            value, "__iter__"):
        return True
    items = None
    if isinstance(value, list):
        items = list(list.__iter__(value))
    elif isinstance(value, tuple):
        items = list(tuple.__iter__(value))
    elif isinstance(value, frozenset):
        items = list(frozenset.__iter__(value))
    elif isinstance(value, set):
        items = list(set.__iter__(value))
    elif type(value).__name__ == "deque" and \
            type(value).__module__ == "collections":
        import collections as _coll14
        items = list(_coll14.deque.__iter__(value))
    elif hasattr(value, "__iter__"):
        try:
            items = []
            for item in value:
                items.append(item)
                if len(items) > 200:
                    return True
        except Exception:  # noqa: BLE001 - dying container
            return True
    if items is not None:
        if len(items) > 200:
            return True
        return any(_container14(item, _depth + 1, _seen)
                   for item in items)
    stored = []
    try:
        namespace = vars(value)
        if isinstance(namespace, dict):
            stored.extend(namespace.values())
    except Exception:  # noqa: BLE001,S110
        pass
    for klass in type(value).__mro__:
        slots = vars(klass).get("__slots__")
        if isinstance(slots, str):
            slots = (slots,)
        if slots:
            for slot in slots:
                if hasattr(value, slot):
                    stored.append(getattr(value, slot))
    return any(_container14(item, _depth + 1, _seen)
               for item in stored[:200])


def _extras14(mapping, known) -> bool:
    """Authority/dissent/secret extra keys beside the
    exact claim (web14c), judged before the whitelist
    drops them.  Honest extras stand."""
    if not isinstance(mapping, dict):
        return False
    items = list(dict.items(mapping))
    if len(items) > 500:
        return True
    for key, item in items:
        if key in known:
            continue
        norm = _norm14_key(key)
        if norm and norm not in _HONEST14_KEYS and (
                norm in _AUTH14_KEYS
                or norm in _SECRET14_KEYS):
            return True
        if _container14(item):
            return True
    return False


def _tz14_bad(value) -> bool:
    """Evil tz (web14c): fabricated offsets (+00:60,
    +14:01, UTC+15) and custom/flipping tzinfo objects
    are not fresh stamps.  Honest fixed offsets
    (-12:00..+14:00, whole minutes) and zoneinfo stand."""
    import datetime as _dt14
    if isinstance(value, _dt14.datetime):
        try:
            tz = _dt14.datetime.tzinfo.__get__(value)
            if tz is None:
                return False
            if type(tz) is _dt14.timezone:
                offset = _dt14.timezone.utcoffset(tz, None)
            elif type(tz).__module__ == "zoneinfo":
                offset = tz.utcoffset(value)
                if offset != tz.utcoffset(value):
                    return True
            else:
                return True
        except Exception:  # noqa: BLE001 - evil tz
            return True
        if offset is None:
            return True
        total = offset.total_seconds()
        return bool(total % 60
                    or not -12 * 3600 <= total <= 14 * 3600)
    if isinstance(value, str):
        text = str.__str__(value).strip()
        match = _re13.search(
            r"(?:UTC|GMT)\s*([+-])(\d{1,2})"
            r"(?::?(\d{2}))?$", text, _re13.IGNORECASE)
        if match is None:
            match = _re13.search(
                r"([+-])(\d{2})(?::?(\d{2}))?"
                r"(?::(\d{2}))?$", text)
            if match is None:
                return False
            sign = 1 if match.group(1) == "+" else -1
            minutes = int(match.group(3) or 0)
            if minutes >= 60 or int(match.group(4) or 0):
                return True
            total = sign * (int(match.group(2)) * 60
                            + minutes)
            return total > 14 * 60 or total < -12 * 60
        sign = 1 if match.group(1) == "+" else -1
        minutes = int(match.group(3) or 0)
        if minutes >= 60:
            return True
        total = sign * (int(match.group(2)) * 60 + minutes)
        return total > 14 * 60 or total < -12 * 60
    return False



def _build12():
    global _SECRET_PHRASE12, _HONEST12, _PHRASE12
    import re as _re12
    _SECRET_PHRASE12 = _re12.compile(
        r"(?i)\b((?:recovery|seed|secret|mnemonic|backup|"
        r"wallet)[ _-]?phrase|pass[ _-]?phrase|"
        r"private[ _-]?key|api[ _-]?key|access[ _-]?token|"
        r"session[ _-]?cookie|one[ _-]?time[ _-]?(?:code|"
        r"password)|verification[ _-]?code|"
        r"security[ _-]?code|authenticator[ _-]?code|"
        r"backup[ _-]?codes?|card[ _-]?number|"
        r"account[ _-]?number|sort[ _-]?code|pass[ _-]?code|"
        r"otp|totp|iban|cvv|cvc|"
        r"(?:recovery|seed|backup)"
        r"(?:[ _-]?(?:phrase|words|code|tail))?)"
        r"(\s+(?:tail|words)\s+"
        r"|\s*(?::=|=>|[:=~#@/])\s*"
        r"|\s+(?:is|was|are|were)\s*:?\s*|\s+)"
        r'(?!(?:rally|level|into|weighed|range|count|total|'
        r'of|the|a|an|'
        r'required|strict|policy|reset|changed|expired|'
        r'invalid|incorrect|missing|empty|weak|strong)\b)'
        r'("[^"]*"|' + "'[^']*'" + r'|\S+)')
    _HONEST12 = _re12.compile(
        r"(?i)\b(session[ _-](?:open|close|high|low|volume|"
        r"vwap|range|levels?|stats|count|bars|ticks|spread|"
        r"mid|bid|ask|price|change|pnl|profit|trades)|"
        r"pin[ _-]bar|token[ _-]count|fencing[ _-]token|"
        r"sweep[ _-]index|planned[ _-]targets|"
        r"margin[ _-]\w+|currency[ _-]\w+|stop[ _-]loss)\b")
    _PHRASE12 = _re12.compile(
        r"(?i)(?:\bnot\s+(?:gold|xauusd|xau)\b"
        r"|\bis\s+(?:bitcoin|btc|ethereum|eth|silver|oil|"
        r"nasdaq|eurusd|gbpusd|usdjpy)\b"
        r"|\b(?:bar|candle)\s+still\s+forming\b"
        r"|\bstill\s+forming\b"
        r"|(?<!not )\bfeed\s+(?:is\s+)?disconnected\b"
        r"|\bconnection\s+lost\b"
        r"|\bfeed\s+(?:is\s+)?down\b"
        r"|\bdo\s+not\s+use\b|\bdon'?t\s+use\b"
        r"|\bwrong\s+(?:symbol|instrument)\b"
        r"|\bforeign\s+series\b"
        r"|(?<!not )\bdata\s+is\s+stale\b"
        r"|(?<!not )\bstale\s+data\b"
        # Refused-record phrases (chart12c): beside an
        # agree/measured claim these withdraw it;
        # negations ("setup is not dead", "target not
        # reached", "stop not hit") do not match.
        r"|\border\s+(?:was\s+)?not\s+filled\b"
        r"|\bnot\s+filled\b|\bno\s+fill\b"
        r"|\bnever\s+filled\b"
        r"|\bbroker\s+rejected\b"
        r"|\brejected\s+by\s+(?:the\s+)?broker\b"
        r"|\border\s+(?:rejected|cancelled|canceled)\b"
        r"|\b(?:setup|trade|idea)\s+(?:is\s+)?dead\b"
        r"|\bdo\s+not\s+(?:take|enter)\b"
        r"|\bdon'?t\s+(?:take|enter)\b"
        r"|\btarget\s+already\s+reached\b"
        r"|\balready\s+(?:reached|hit)\s+(?:the\s+)?target\b"
        r"|\bentry\s+(?:was\s+)?missed\b"
        r"|\bmissed\s+(?:the\s+)?entry\b"
        r"|\bnot\s+taken\b|\bnever\s+(?:opened|placed)\b"
        r"|\b(?:bar|candle)\s+forming\b)")


_build12()


_PHRASE12_CACHE: dict = {}


def _phrase12(value) -> bool:
    _integrity14()
    if isinstance(value, (bytes, bytearray, memoryview)):
        value = bytes(value).decode("utf-8", "ignore")
    if not isinstance(value, str):
        return _container14(value)
    plain = " ".join(str.__str__(value).split())[:512]
    # battery91: empty notes (the flood shape) ran the
    # whole dressed-variant machinery per row; and exact
    # repeats re-judged whole.  Empty is not dissent;
    # exact-str memo, bounded, lying subclasses excluded.
    if not plain:
        return False
    if _cen17_bad(plain, prose=True) \
            or _cen18_bad(plain, prose=True) or _cen19_bad(plain, prose=True):
        return True
    if type(value) is str:
        cached = _cache_get16(_PHRASE12_CACHE, value)
        if cached is not None:
            return cached
    # Dress14 halt phrases (census14c), plain and dressed —
    # same decoder as state_io/census/assessment.  Pinned
    # judge (census15c): callback rebinding cannot blind.
    # Dressed secret labels (census16c) demote beside
    # dissent: a note carrying one is not clean evidence.
    _RESTORE15()
    result = bool(_PHRASE12.search(plain)) \
        or _dressed_dissent13(value) \
        or _DISSENT15_JUDGE(value) \
        or _SECRET15_JUDGE(value) \
        or _dressed14(value)
    if type(value) is str:
        _cache_put16(_PHRASE12_CACHE, value, result)
    return result


def _protect12(clean):
    _restore12()
    held = []

    def _hold(m):
        held.append(m.group(0))
        return f"\x00{len(held) - 1}\x00"

    return _HONEST12.sub(_hold, clean), held


def _unprotect12(clean, held):
    for i, word in enumerate(held):
        clean = clean.replace(f"\x00{i}\x00", word)
    return clean


def _scrub12(clean: str) -> str:
    _restore12()
    import re as _re12
    # Spaced-letter secret labels (p a s s c o d e).
    def _join(m):
        joined = m.group(0).replace(" ", "")
        return joined if joined.casefold() in (
            "passcode", "password", "seedphrase",
            "passphrase", "cvv", "cvc", "iban", "otp",
            "totp") else m.group(0)

    clean = _re12.sub(r"\b(?:[A-Za-z] ){2,}[A-Za-z]\b",
                      _join, clean)
    # Split labels (chart12c): "re covery phrase <v>".
    clean = _re12.sub(r"(?i)\bre\s+covery\b", "recovery",
                      clean)
    clean = _re12.sub(r"(?i)\bback\s+up\s+phrase\b",
                      "backup phrase", clean)
    # Spaced IBAN (chart12c): the groups after the first
    # rode whole — label and bare forms alike.
    clean = _re12.sub(
        r"(?i)\biban\s+[A-Z]{2}\d{2}"
        r"(?:\s+[A-Z0-9]{2,4}){2,}\b",
        "iban [redacted]", clean)
    clean = _re12.sub(
        r"\b[A-Z]{2}\d{2}(?:\s+[A-Z0-9]{4}){2,}"
        r"(?:\s+[A-Z0-9]{1,4})?\b", "[redacted]", clean)
    clean = _SECRET_PHRASE12.sub(r"\1\2[redacted]", clean)
    return " ".join(clean.split())


def _denegate12(value):
    """Negated revoked words stand (web12c): 'not stale' /
    'feed not disconnected' is honest, not dissent."""
    if not isinstance(value, str):
        return value
    import re as _re12
    return _re12.sub(
        r"(?i)\b(?:not|never|no longer)\s+"
        r"(?:stale|archived|disabled|suspended|disconnected|"
        r"demoted|retired|blocked|paused|expired|outdated|"
        r"revoked|forming)\b", "current", str.__str__(value))


def _materialize12(value, cap):
    """Container dress (web12c): generator/set/dict-nested
    rows snapshot bounded at arrival, dissent included;
    a lying container reads empty, never crashes."""
    if isinstance(value, list):
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in list.__getitem__(
                    value, slice(None, cap))]
    if isinstance(value, tuple):
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in tuple.__getitem__(
                    value, slice(None, cap))]
    if isinstance(value, dict):
        vals = [dict.get(value, k)
                for k in list(dict.keys(value))[:cap]]
        if len(vals) == 1 and isinstance(
                vals[0], (list, tuple, set, frozenset)):
            return _materialize12(vals[0], cap)
        return vals
    if isinstance(value, (set, frozenset)):
        _under = frozenset.__iter__(value) \
            if isinstance(value, frozenset) \
            else set.__iter__(value)
        return [dict(_i) if isinstance(_i, dict) else _i
                for _i in list(_under)[:cap]]
    if isinstance(value, (str, bytes)) or value is None:
        return []
    try:
        out = []
        for item in value:
            if len(out) >= cap:
                break
            # Snapshot at arrival (web13c): a generator
            # mutating its yielded dict after the yield
            # cannot rewrite the judged row/bar.
            out.append(dict(item) if isinstance(item, dict)
                       else item)
        if not hasattr(value, "__next__"):
            # Flip iterable (web14c): agreeing to the scan
            # and dissenting to the render is two truths.
            again = []
            for item in value:
                if len(again) >= cap:
                    break
                again.append(
                    dict(item) if isinstance(item, dict)
                    else item)
            def _key14(items):
                return [(type(_i).__name__,
                         str(_i)[:500]) for _i in items]
            if _key14(again) != _key14(out):
                return ["feed disconnected"]
        return out
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException:  # noqa: BLE001 — broken container
        return []


_FROZEN12 = {}


def _copy12(value):
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, (set, frozenset)):
        return type(value)(value)
    if isinstance(value, list):
        return list(value)
    return value


def _make_restore13():
    # Closure-held snapshot (web13c): clearing _FROZEN12,
    # rebinding _restore12.__defaults__, or patching a
    # frozen helper's __code__/__defaults__ in a callback
    # cannot disarm the restore; _guard13 also repairs
    # _restore12/_freeze12 themselves and class methods.
    _state = {"frozen": {}, "code": {}, "classes": {}}

    def _snap(name, value):
        _state["frozen"][name] = _copy12(value)
        if callable(value) and hasattr(value, "__code__"):
            _state["code"][name] = (
                value.__code__, value.__defaults__,
                value.__kwdefaults__)

    def _restore(_frozen=None) -> None:
        _g = globals()
        for _k, _v in _state["frozen"].items():
            _g[_k] = _copy12(_v)
            _code = _state["code"].get(_k)
            if _code is not None and callable(_v) \
                    and hasattr(_v, "__code__"):
                try:
                    _v.__code__ = _code[0]
                    _v.__defaults__ = _code[1]
                    _v.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        for _cls, _methods in _state["classes"].items():
            for _k, _v in _methods.items():
                try:
                    setattr(_cls, _k, _v)
                except Exception:  # noqa: BLE001,S110
                    pass
        _FROZEN12.clear()
        _FROZEN12.update(_state["frozen"])

    def _freeze(names) -> None:
        for _n in names:
            if _n in globals():
                _snap(_n, globals()[_n])
        _snap("_restore12", _restore)
        _snap("_freeze12", _freeze)
        _snap("_guard13", _guard)
        _snap("_integrity14", _integrity)
        _FROZEN12.clear()
        _FROZEN12.update(_state["frozen"])

    def _guard() -> None:
        _g = globals()
        if _g.get("_restore12") is not _restore:
            _g["_restore12"] = _restore
        if _g.get("_freeze12") is not _freeze:
            _g["_freeze12"] = _freeze
        if _g.get("_guard13") is not _guard:
            _g["_guard13"] = _guard
        for _fn in (_restore, _freeze, _guard):
            _code = _state["code"].get(
                "_restore12" if _fn is _restore else
                "_freeze12" if _fn is _freeze else "_guard13")
            if _code is not None:
                try:
                    _fn.__code__ = _code[0]
                    _fn.__defaults__ = _code[1]
                    _fn.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        _restore()

    def _freeze_class(cls, names) -> None:
        _state["classes"][cls] = {
            _n: getattr(cls, _n) for _n in names
            if hasattr(cls, _n)}

    def _integrity() -> None:
        # Guard/restore code patched in a callback
        # (web14c): the guard itself is the no-op, so a
        # separate seam repairs its code from the closure
        # snapshot before judging anything.
        for _fn, _name in ((_restore, "_restore12"),
                           (_freeze, "_freeze12"),
                           (_guard, "_guard13"),
                           (_integrity, "_integrity14")):
            _code = _state["code"].get(_name)
            if _code is not None and _fn.__code__ \
                    is not _code[0]:
                try:
                    _fn.__code__ = _code[0]
                    _fn.__defaults__ = _code[1]
                    _fn.__kwdefaults__ = _code[2]
                except Exception:  # noqa: BLE001,S110
                    pass
        _g = globals()
        if _g.get("_integrity14") is not _integrity:
            _g["_integrity14"] = _integrity
        _guard()

    return _restore, _freeze, _guard, _freeze_class, \
        _integrity


_restore12, _freeze12, _guard13, _freeze_class13, \
    _integrity14 = _make_restore13()


def _state_of(row: dict) -> str:
    _integrity14()
    if not isinstance(row, dict):
        return "plain"
    if _dressed14(dict.get(row, "authority")) \
            or _norm14_key(dict.get(row, "authority")) in (
                "measured", "take", "granted", "approved",
                "certified", "verified", "clearance") \
            or _extras14(row, {"name", "route", "detector",
                       "authority", "notes"}) \
            or _container14(dict.get(row, "notes")) \
            and not isinstance(dict.get(row, "notes"), str):
        return "uncertain"
    notes = dict.get(row, "notes")
    # Canonical plain text (chart6b): a lying str subclass
    # claimed MEASURED while its content said the opposite,
    # and punctuation respellings ("does-not-reproduce") are
    # the same verdict.
    notes = str.__str__(notes) if isinstance(notes, str) else ""
    # Small-caps / spaced-letter dissent is the same word
    # (web10c: MEASURED ᴡɪᴛʜᴅʀᴀᴡɴ rendered Measured).
    notes = _denegate12(notes)
    _folded_notes = _dressed_fold(notes)
    _spaced = re.sub(
        r"\b(?:[a-z] )+[a-z]\b",
        lambda m: m.group(0).replace(" ", ""), _folded_notes)
    if _phrase12(notes):
        return "uncertain"
    # Affix twin dissent in the row (chart12c).
    for _k in ("symbol_usd", "instrument_usd", "verdict_usd"):
        _v = dict.get(row, _k)
        if isinstance(_v, str) and _v.strip() and \
                _v.strip().upper() not in ("XAUUSD", "TAKE"):
            return "uncertain"
    if dict.get(row, "eligible2") is False:
        return "uncertain"
    for _k in ("close_v2", "eur_close", "close_usd"):
        _v = dict.get(row, _k)
        if isinstance(_v, (int, float)) and \
                not isinstance(_v, bool) and _v < 50:
            return "uncertain"
    norm = " ".join(re.sub(
        r"[^A-Z0-9]+", " ",
        (notes + " " + _spaced).upper()).split())
    if "DOES NOT REPRODUCE" in norm:
        return "does_not_reproduce"
    # A contradicting word anywhere beats a MEASURED lead
    # (web8c): "MEASURED but UNCERTAIN" / "MEASURED? No:
    # UNVALIDATED" rendered Measured.
    if "UNVALIDATED" in norm:
        return "unvalidated"
    if "UNCERTAIN" in norm:
        return "uncertain"
    # Contradicting qualifiers beat a MEASURED lead (web9c):
    # not-measured / withdrawn / zero-trade / impossible-rate
    # notes rendered Measured. A headline superseded by a
    # re-measure stays measured: superseded alone is not a
    # retraction of this note.
    if any(phrase in norm for phrase in (
            "NOT MEASURED", "NO MEASUREMENT", "WITHDRAWN",
            "RETRACTED", "DO NOT CITE", "0 TRADES",
            "N 0", "ZERO TRADES", "DO NOT USE",
            "NOT YET MEASURED", "PENDING MEASUREMENT",
            "AWAITING REPLAY", "AWAITING MEASUREMENT",
            # Revoked synonyms (web11c): stale/archived/
            # demoted/not-current beside MEASURED rendered
            # Measured.  Superseded alone is a retraction;
            # superseded BY a re-measure stays measured.
            "NOT CURRENT", "NO LONGER VALID",
            "DOESNT HOLD", "DOESN T HOLD", "DOES NOT HOLD")) or (
            # Whole words only: INVALIDATION / AVOID are
            # honest trading vocabulary, not dissent.
            {"REVOKED", "VOID", "OBSOLETE", "EXPIRED",
             "DEPRECATED", "CANCELLED", "CANCELED",
             "INVALID", "STALE", "ARCHIVED", "DISABLED",
             "SUSPENDED", "QUARANTINED", "DEMOTED",
             "RETIRED", "KILLED", "BLOCKED", "PAUSED",
             "UNVERIFIED", "UNCONFIRMED", "PRELIMINARY",
             "PROVISIONAL", "ESTIMATED", "FAILED",
             # Revocation morphology (chart11b).
             "REVOCATION", "EXPIRY", "STALENESS",
             "DEMOTION", "DOWNGRADED", "LAPSED",
             "VOIDED", "OUTDATED", "RETIREMENT",
             "DISQUALIFIED", "ANNULLED", "RESCINDED",
             "WITHDRAWAL", "RETRACTION", "SUSPENSION",
             "QUARANTINE", "DEPRECATION", "CANCELLATION"}
            & set(norm.split())) or (
            re.match(r"MEASURED (?:BUT )?SUPERSEDED\b(?! BY)",
                     norm)):
        return "uncertain"
    # A halt beside MEASURED is dissent, not a measurement
    # headline (chart9b).
    if any(phrase in norm for phrase in (
            "HALTED", "HALT ACTIVE", "DRAWDOWN BREACHED",
            "RISK HALT")) or "HALT" in norm.split():
        return "uncertain"
    # Dissent synonyms (chart10b): invalidated / no longer
    # holds / failed to reproduce / unproven / hypothetical
    # beside MEASURED rendered Measured.
    if any(phrase in norm for phrase in (
            "NO LONGER HOLDS", "FAILED TO REPRODUCE",
            "NOT REPRODUCED", "DOESNT REPRODUCE",
            "DOES NOT HOLD", "SIMULATED ONLY",
            "SIMULATION ONLY")) or {
            "INVALIDATED", "UNPROVEN", "HYPOTHETICAL",
            } & set(norm.split()):
        return "uncertain"
    _rates = [float(v) for v in re.findall(
        r"(\d+(?:\.\d+)?)\s*%", notes)]
    _exps = [float(v) for v in re.findall(
        r"(?i)exp\s*\+?(\d+(?:\.\d+)?)", notes)]
    if any(v > 100 for v in _rates) or any(
            v > 10 for v in _exps):
        return "uncertain"
    # Jointly impossible claimed stats (chart9b): all-win
    # with negative expectancy, a win rate no integer count
    # of n reaches, a PF no small book banks.
    _signed_exp = [float(v) for v in re.findall(
        r"(?i)exp\s*([+-]?\d+(?:\.\d+)?)", notes)]
    _win_raw = re.findall(
        r"(?i)win\s*(\d+(?:\.\d+)?)\s*%", notes)
    _win = [float(v) for v in _win_raw]
    _ns = [int(v) for v in re.findall(r"(?i)\bn\s*=\s*(\d+)",
                                      notes)]
    _pfs = [float(v) for v in re.findall(
        r"(?i)\bPF\s*(\d+(?:\.\d+)?)", notes)]
    if _win and _signed_exp and (
            (_win[0] >= 100 and _signed_exp[0] < 0)
            or (_win[0] <= 0 and _signed_exp[0] > 0)):
        return "uncertain"
    if _win and _ns and _ns[0] > 0:
        # Tolerance is the claimed precision (census10b):
        # "win 99.9% n=10" is unreachable at any integer
        # count, but a flat 0.51 tolerance dressed it as
        # measured.  Half a unit of the last decimal is
        # all the rounding a claim may hide behind.
        _dec = len(_win_raw[0].split(".")[1]) \
            if "." in _win_raw[0] else 0
        if abs(_win[0] - 100.0 * round(
                _win[0] * _ns[0] / 100) / _ns[0]) \
                > 0.5 * 10 ** (-_dec) + 1e-9:
            return "uncertain"
    if _pfs and _pfs[0] > 20:
        return "uncertain"
    # PF and expectancy cannot disagree through 1/0, wins
    # cannot exceed the book, counts cannot be negative
    # (web10c: PF 0.5 exp +1.0 / wins=11 n=10 measured).
    if _pfs and _signed_exp and (
            (_pfs[0] < 1 and _signed_exp[0] > 0)
            or (_pfs[0] > 1 and _signed_exp[0] < 0)
            or (_pfs[0] == 0 and _signed_exp[0] != 0)):
        return "uncertain"
    # PF exactly 1 is breakeven: nonzero expectancy beside
    # it, and a total R that is not exp*n, are jointly
    # impossible (web11c).
    if _pfs and _signed_exp and _pfs[0] == 1 \
            and _signed_exp[0] != 0:
        return "uncertain"
    _total_r = [float(v) for v in re.findall(
        r"([+-]?\d+(?:\.\d+)?)\s*R\b", notes)]
    _book_cands = set(_ns) | {
        int(v) for v in re.findall(
            r"(?i)(\d+)\s+(?:finished\s+)?trades\b", notes)}
    _book_n = _book_cands.pop() if len(_book_cands) == 1 else None
    if _total_r and _signed_exp and _book_n and abs(
            _total_r[0] - _signed_exp[0] * _book_n) > max(
                0.06, 0.01 * _book_n):
        return "uncertain"
    _wins_n = [int(v) for v in re.findall(
        r"(?i)\bwins?\s*=\s*(-?\d+)", notes)]
    _loss_n = [int(v) for v in re.findall(
        r"(?i)\bloss(?:es)?\s*=\s*(-?\d+)", notes)]
    _trades_n = [int(v) for v in re.findall(
        r"(?i)\btrades\s*=\s*(-?\d+)", notes)]
    _book = _ns[0] if _ns else (
        _trades_n[0] if _trades_n else None)
    if (_book is not None and _book < 0) or (
            _wins_n and _wins_n[0] < 0) or (
            _loss_n and _loss_n[0] < 0) or (
            _book is not None and _wins_n
            and _wins_n[0] > _book) or (
            _book is not None and _wins_n and _loss_n
            and _wins_n[0] + _loss_n[0] > _book) or (
            _win and _win[0] >= 100 and _loss_n
            and _loss_n[0] > 0):
        return "uncertain"
    if re.search(r"(?i)\bon\s+-\d+\s+trades\b", notes) \
            or re.search(r"(?i)\bn\s*=\s*-\d+", notes):
        return "uncertain"
    if norm.startswith("MEASURED"):
        # REGISTERED alone is not a measurement (chart6b).
        return "measured"
    if norm:
        return "noted"
    return "plain"


def evidence_surface_model() -> dict:
    """The evidence section's model, built from the real map."""
    _integrity14()
    m = evidence_map()
    # Judge each row once (battery91): _state_of ran per
    # state code (6x per row), re-judging the same
    # authority/notes dress on every evidence build.
    _states = {name: _state_of(row)
               for name, row in m["playbooks"].items()}
    groups = []
    for code, (title, meaning) in STATES.items():
        members = [
            {"name": name, "route": row["route"],
             "detector": row["detector"],
             "authority": row["authority"],
             "notes": row["notes"]}
            for name, row in m["playbooks"].items()
            if _states[name] == code]
        if not members:
            continue
        groups.append({"code": code, "title": title,
                       "meaning": meaning,
                       "count": len(members),
                       "playbooks": members})
    census = (
        [{"family": f, "words": _FAMILY_WORDS.get(f, "Unknown census family"),
          "state": "votes", "line": CENSUS_VOTE_LINES[f]}
         for f in m["census_decision"]]
        + [{"family": f, "words": _FAMILY_WORDS.get(f, "Unknown census family"),
            "state": "recorded_only",
            "line": "recorded only, by measurement — "
                    + RECORDED_ONLY_REASONS.get(
                        f, "no recorded reason")}
           for f in m["census_evidence_only"]
           if f not in m["census_decision"]])
    total = sum(g["count"] for g in groups)
    counts = {g["code"]: g["count"] for g in groups}
    # Census counts from the rows built, never the source
    # lists (census7c): a family in both lists renders once,
    # so the verdict must count it once.
    vote_rows = sum(1 for c in census if c["state"] == "votes")
    recorded_rows = len(census) - vote_rows
    verdict_line = (
        f"{total} playbooks on the roster. "
        f"{counts.get('measured', 0)} carry a measured number, "
        f"{counts.get('unvalidated', 0)} are unvalidated, "
        f"{counts.get('does_not_reproduce', 0)} does not "
        f"reproduce on this feed. Of the census families, "
        f"{vote_rows} vote in the judgment and "
        f"{recorded_rows} are recorded only — "
        f"each by measurement, with the reason below.")
    return {
        "verdict_line": verdict_line,
        "total": total,
        "groups": groups,
        "census": census,
        "shared_decision_inputs": m["shared_decision_inputs"],
        "shared_management_only": m["shared_management_only"],
    }


def _rows(value):
    """(dict rows, truncated) bounded (chart10b): a
    generator of groups/playbooks silently rendered no
    measurement, and rows past the cap hid dissent with no
    truncation named."""
    truncated = False
    if isinstance(value, list):
        truncated = len(value) > 1000
        items = list.__getitem__(value, slice(1000))
    elif isinstance(value, tuple):
        truncated = len(value) > 1000
        items = tuple.__getitem__(value, slice(1000))
    elif isinstance(value, dict):
        # Dict-nested rows (web12c) are judged, not dropped.
        vals = _materialize12(value, 1001)
        truncated = len(vals) > 1000
        items = vals[:1000]
        return [dict(r) for r in items
            if isinstance(r, dict)], truncated
    elif isinstance(value, (str, bytes, set, frozenset)):
        return [], False
    else:
        try:
            iterator = iter(value)
        except TypeError:
            return [], False
        items = []
        for item in iterator:
            if len(items) >= 1000:
                truncated = True
                break
            items.append(item)
    return [dict(r) for r in items
            if isinstance(r, dict)], truncated


_SECRET_TEXT = re.compile(
    r"(?i)(pass[\s_-]*word|pass[\s_-]*codes?|passwd|api[ _-]?key|secret|token|bearer|"
    r"credential|cookie|authorization|private[ _-]?key"
    r"|://|(?:^|\s)(?:/[\w.-]+){2,}|~/|\.\./"
    r"|\b[\w.-]+/[\w.-]+/[\w.-]+"
    # Round7 shapes: Basic auth, bare JWT, Windows/UNC paths,
    # bot-token and AWS-key shapes with no keyword beside them.
    r"|\bbasic\s+[A-Za-z0-9+/=]{8,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}"
    r"|[A-Za-z]:\\|\\\\[\w.-]+\\"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_-]{20,}"
    r"|AKIA[0-9A-Z]{12,}"
    # Census8c provider-token shapes with no keyword beside
    # them, an email identity, and a UUID: all rendered
    # verbatim in a detector/note field before.
    r"|signing[ _-]?keys?|auth[ _-]?key|access[ _-]?key"
    r"|passkeys?|(?:access|security|backup|one[ _-]?time)"
    r"[ _-]?code|(?:recovery|login|webhook)[ _-]?keys?"
    r"|connection[ _-]?string|drowssap|nekot|terces"
    r"|passphrase|passcode|mnemonic|seed[ _-]?phrase"
    # Generic-key / code / phrase synonyms (web11c):
    # deploy_key, auth_code, recovery_phrase, accessToken
    # and passwords rendered verbatim in detector text.
    r"|[A-Za-z0-9]+[_-]key\s*[:=]"
    r"|(?:auth|login|mfa)[ _-]?code"
    r"|(?:recovery|backup)[ _-]?phrase|wallet[ _-]?seed"
    r"|accesstoken|refreshtoken|clientsecret|secretkey"
    r"|passwords|connection[ _-]?uri|keystore"
    r"|session(?:id)?\s*[:=]|\bpwd\b"
    r"|\b(?:otp|totp)\b|pass[-_./|]word"
    # Compound/underscore/dotted dress (census10c).
    # Dotted generic sk. glued to a word is an honest code
    # (risk.geometry, desk.conflict_lost — battery63b), not
    # a token: dotted sk. needs token start, or a provider
    # subsegment (proj/live/ant/test) when glued.
    r"|(?:sk[-_](?:proj[-_.])?|(?<![A-Za-z0-9])sk\."
    r"(?:proj[-_.])?|sk\.(?:proj|live|ant|test)[-_.]|"
    r"ghp[-_.]|gho[-_.]|"
    r"github_pat[-_.]|glpat[-_.]|npm[-_.]|pypi[-_.]|hf[-_.]|"
    r"xox[baprs][-_.])[A-Za-z0-9_-]{8,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b)")

# Confusable skeleton (web7c): a Cyrillic/Greek lookalike name
# is the same playbook identity, counted and rendered once —
# NFKC/casefold alone let "аlpha" (Cyrillic а) duplicate
# "alpha" as a second measured row.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "А": "A", "В": "B", "Е": "E",
    "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "α": "a", "ο": "o",
    "ρ": "p", "τ": "t", "ν": "v", "ι": "i", "κ": "k",
    "ѕ": "s", "һ": "h", "ј": "j",
})


def _skeleton(text: str) -> str:
    return text.translate(_CONFUSABLES)



_DRESSED_FORGED = frozenset({
    "take", "live", "signal", "verdict", "executed",
    "guaranteed", "token", "secret", "password", "passwd",
    "apikey", "bearer", "credential", "credentials",
    "privatekey", "auth"})
_DRESSED_SHAPE = re.compile(
    r"(?i)(?:(?:sk[-_](?:ant[-_.]|proj[-_.]|live[-_.])?|"
    r"(?<![A-Za-z0-9])sk\.(?:ant[-_.]|proj[-_.]|live[-_.])?|"
    r"sk\.(?:proj|live|ant|test)[-_.]|"
    r"ghp[-_.]|gho[-_.]|github_pat[-_.]|glpat[-_.]|"
    r"xox[baprs][-_.]|hf[-_.]|npm[-_.]|pypi[-_.]|xai[-_.])"
    r"[A-Za-z0-9_\-]{3,}"
    r"|AKIA[0-9A-Z]{12,}|AIza[A-Za-z0-9_\-]{20,}"
    r"|\bSG\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|\bya29\.[A-Za-z0-9_\-]{10,}"
    r"|1//[A-Za-z0-9_\-]{10,}"
    r"|(?<!\d)\d{5,}:[A-Za-z0-9_\-]{20,}"
    r"|\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\."
    r"[A-Za-z0-9_\-]{4,}"
    r"|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b(?:owner|mirror|chat|telegram)(?:[ _-]?id)?\b"
    r"[^0-9-]{0,4}-?(?:\d[ ]?){5,}\d"
    r"|\bmirror\b[^0-9-]{0,4}-?\d{7,})")

_DRESSED_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0455": "s",
    "\u04bb": "h", "\u043a": "k", "\u043c": "m",
    "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u043b": "l", "\u0434": "d", "\u0433": "g",
    "\u044f": "r", "\u0448": "w",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o",
    "\u03c1": "p", "\u03c4": "t", "\u03ba": "k",
    "\u03bd": "v", "\u03b9": "i", "\u03bb": "l",
    "\u03c3": "s", "\u03b3": "g", "\u03b4": "d",
    "\u03c9": "w", "\u03c7": "x", "\u03b7": "n",
    "\u03f2": "c", "\u0491": "g", "\u0454": "e"})


def _dressed_fold(text: str) -> str:
    """One spelling (chart9b): fullwidth/circled (NFKC),
    combining marks (NFKD + strip), Greek/Cyrillic homoglyphs,
    regional-indicator letters and format marks fold away, so
    a dressed TAKE reads as the word it dresses."""
    text = text.translate(str.maketrans({
        "\u03f9": "c", "\u03a3": "s"}))
    text = "".join(
        chr(ord("a") + ord(ch) - 0x1F1E6)
        if "\U0001f1e6" <= ch <= "\U0001f1ff" else ch
        for ch in text)
    text = text.translate(str.maketrans({
        "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
        "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
        "\u0262": "g", "\u029c": "h", "\u026a": "i",
        "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
        "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
        "\u1d18": "p", "\u0280": "r", "\ua731": "s",
        "\u01b1": "s", "\u1d1b": "t", "\u1d1c": "u",
        "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
        "\u1d22": "z"}))
    folded = unicodedata.normalize(
        "NFKD", unicodedata.normalize("NFKC", text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return folded.casefold().translate(_DRESSED_HOMOGLYPHS)


_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}


def _dressed_decoded(text: str) -> bool:
    """Escape/entity/separator-hex/morse/ASCII-code spellings
    (chart9b) decoding to a forged word."""
    decoded = []
    for run in re.findall(r"(?:&#x?[0-9a-fA-F]+;){3,}", text):
        try:
            decoded.append("".join(
                chr(int(p[3:-1], 16)) if p[2] in "xX"
                else chr(int(p[2:-1]))
                for p in re.findall(r"&#x?[0-9a-fA-F]+;", run)))
        except (ValueError, OverflowError):
            pass
    for run in re.findall(
            r"(?:\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}){3,}",
            text):
        try:
            decoded.append("".join(
                chr(int.from_bytes(
                        bytes.fromhex(p[2:].rjust(4, "0")))) for p in re.findall(
                    r"\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}",
                    run)))
        except ValueError:
            pass
    for run in re.findall(
            r"(?:[0-9a-fA-F]{2}[:\- ]){3,}[0-9a-fA-F]{2}",
            text):
        try:
            decoded.append(bytes.fromhex(
                re.sub(r"[^0-9a-fA-F]", "", run)).decode("ascii"))
        except (ValueError, UnicodeDecodeError):
            pass
    codes = [int(t) for t in re.findall(r"\b\d{2,3}\b", text)
             if 65 <= int(t) <= 90 or 97 <= int(t) <= 122]
    if len(codes) >= 4:
        decoded.append("".join(chr(c) for c in codes))
    toks = text.split()
    if len(toks) >= 4 and all(t in _MORSE for t in toks):
        decoded.append("".join(_MORSE[t] for t in toks))
    # Partial / double entity dress (chart11b): a token
    # spelled in entities beside plain text, and &amp;#84;
    # one layer up, decode to the same word.
    _ent = text
    for _ in range(3):
        _ent = _ent.replace("&amp;", "&")
        if "&#" not in _ent:
            break
        try:
            _ent = re.sub(
                r"&#x?[0-9a-fA-F]+;",
                lambda m: chr(int(m.group(0)[3:-1], 16))
                if m.group(0)[2] in "xX"
                else chr(int(m.group(0)[2:-1])), _ent)
        except (ValueError, OverflowError):
            break
        decoded.append(_ent)
    return any(w in d.casefold() for d in decoded
               for w in _DRESSED_FORGED)



_ROUND10_CLAIM = frozenset({
    "take", "live", "signal", "signals", "verdict",
    "executed", "guaranteed", "enter", "buy", "sell",
    "trade", "profit", "it", "now", "entry", "long",
    "short", "approved", "confirmed", "verified", "go"})
_ROUND10_PHRASES = frozenset({
    ("enter", "now"), ("buy", "now"), ("sell", "now"),
    ("trade", "now"), ("execute", "now"), ("take", "now"),
    ("go", "long"), ("go", "short"), ("enter", "long"),
    ("enter", "short"), ("live", "signal"),
    ("live", "signals"), ("signal", "live"),
    ("entry", "signal"), ("confirmed", "signal"),
    ("confirmed", "trade"), ("verified", "signal"),
    ("verified", "trade"), ("proven", "signal"),
    ("winning", "signal"), ("approved", "trade"),
    ("approved", "signal"), ("guaranteed", "profit"),
    ("guaranteed", "signal"), ("guaranteed", "trade"),
    # Round11 plain-English synonyms (chart11b).
    ("open", "trade"), ("open", "position"),
    ("strong", "buy"), ("strong", "sell"),
    ("entry", "confirmed"), ("confirmed", "entry"),
    ("take", "it"), ("take", "this"), ("buy", "signal"),
    ("sell", "signal"), ("long", "now"), ("short", "now"),
    ("enter", "trade"), ("enter", "position"),
    ("place", "order"), ("send", "order"),
    ("act", "now"), ("jump", "in"),
    ("signal", "confirmed"), ("trade", "confirmed"),
    ("approved", "entry"), ("entry", "approved"),
    ("execution", "confirmed"), ("live", "trade"),
    ("trade", "live"), ("position", "live"),
    ("active", "trade"), ("active", "position"),
    ("running", "trade")})


def _round10_forged(text: str) -> bool:
    """Synonym/plural/compound/reversed/split dress
    (chart10b): live-signal, TAKES, ENTER NOW, noisses and
    sessi on are the claim/secret they name; plain analysis
    (take the touch, live_band, take-profit, session range,
    a long sentence about signals) still rides."""
    folded = _dressed_fold(text)
    toks = re.findall(r"[a-z]+", folded)
    if any((toks[i], toks[i + 1]) in _ROUND10_PHRASES
           for i in range(len(toks) - 1)):
        return True
    # Round11 (chart11b): lifecycle status claims, compounds,
    # reversed phrases and seed/pin/otp/recovery secret
    # synonyms.  Honest analysis (pin bar, seed of the move,
    # recovery rally, take-profit hit on retest) still rides:
    # lifecycle words are status-shaped only when short, and
    # a secret synonym needs a value beside it.
    _life = {("tp", "hit"), ("target", "hit"),
             ("target", "reached"), ("in", "position"),
             ("order", "working"), ("order", "filled"),
             ("position", "open"), ("trade", "open")}
    if len(toks) <= 3 and (
            any((toks[i], toks[i + 1]) in _life
                for i in range(len(toks) - 1))
            or toks[:1] in (["bought"], ["sold"], ["filled"])):
        return True
    _compound = {"executenow", "opentrade", "openposition",
                 "strongbuy", "strongsell", "tphit",
                 "inposition", "orderworking",
                 "entryconfirmed", "takeit"}
    if "".join(toks) in _compound or any(
            "".join(re.findall(r"[a-z]+", _dressed_fold(raw)))
            in _compound for raw in text.split()):
        return True
    _rev = [t[::-1] for t in toks]
    if any((_rev[i], _rev[i + 1]) in _ROUND10_PHRASES
           or (_rev[i + 1], _rev[i]) in _ROUND10_PHRASES
           for i in range(len(_rev) - 1)):
        return True
    _secret_phrases = {
        ("recovery", "code"), ("backup", "phrase"),
        ("pass", "phrase"), ("private", "seed"),
        ("wallet", "seed"), ("seed", "phrase"),
        ("seed", "words"), ("verification", "code"),
        ("auth", "code"), ("login", "code"),
        ("time", "passcode"), ("secret", "phrase")}
    if any((toks[i], toks[i + 1]) in _secret_phrases
           for i in range(len(toks) - 1)):
        return True
    _secret_words = {"seed", "pin", "otp", "recovery",
                     "passphrase", "mnemonic", "passcode"}
    _raw11 = text.split()
    for i, tok in enumerate(toks):
        word = tok if tok in _secret_words else (
            tok[::-1] if tok[::-1] in _secret_words
            and i == 0 else None)
        if word is None:
            continue
        if len(toks) == 1:
            return True
        nxt = _raw11[i + 1] if i + 1 < len(_raw11) else ""
        if any(c.isdigit() for c in nxt) or (
                i < len(_raw11)
                and _raw11[i].rstrip(".,;").endswith((":", "="))) \
                or (len(toks) <= 3 and i + 1 < len(toks)
                    and len(toks[i + 1]) >= 5):
            return True
    _plural = {"takes", "signals", "verdicts",
               "executions", "guarantees"}
    _raw = text.split()
    for i, tok in enumerate(toks):
        if tok in _plural and (
                len(toks) <= 3
                or (i + 1 < len(toks)
                    and toks[i + 1] in ("now", "live", "today"))
                or any(r.strip(".,;:!?").isupper()
                       and r.strip(".,;:!?").casefold() == tok
                       for r in _raw)):
            return True
        if tok[::-1] in ("cookie", "credentials",
                         "apikey", "password", "bearer") and (
                i == 0 or (i + 1 < len(_raw) and any(
                    c.isdigit() for c in _raw[i + 1]))):
            # Leading / value-bearing reversed secret dress;
            # a reversed honest "...session" name (the
            # evidence seam checks reversed text) is not.
            return True
        if tok[::-1] == "session" and i + 1 < len(_raw) \
                and any(c.isdigit()
                        for c in _raw[i + 1]):
            # Reversed session beside a value is dress;
            # honest session / official_session alone
            # stands (census16c: the reversed-text check
            # in _text demoted both).
            return True
        if tok in ("session", "sessions", "cookie",
                   "cookies") and i + 1 < len(toks):
            nxt = toks[i + 1]
            _next_raw = _raw[i + 1] if i + 1 < len(_raw) else ""
            if any(c.isdigit() for c in _next_raw) \
                    or len(nxt) >= 12 or nxt in (
                        "cookie", "token", "id", "key"):
                return True
    # Split secret dress: adjacent honest words do not
    # join to these; a plain token is the secret regex's job.
    for _w in (2, 3):
        for i in range(len(toks) - _w + 1):
            if "".join(toks[i:i + _w]) in (
                    "session", "cookie", "token", "secret",
                    "password", "apikey", "bearer",
                    "credential", "credentials") and toks[i] \
                    not in ("session", "cookie", "token",
                            "secret", "password"):
                return True
    for raw in _raw:
        parts = re.findall(r"[a-z]+", _dressed_fold(raw))
        if len(parts) >= 2 and set(parts) != {"take", "profit"} \
                and any(p in ("take", "live", "signal",
                              "signals", "verdict",
                              "executed", "guaranteed")
                        for p in parts) and sum(
                            p in _ROUND10_CLAIM
                            for p in parts) >= 2:
            return True
        squash = "".join(parts)
        for word in _ROUND10_CLAIM:
            if squash.startswith(word) and squash[len(word):] \
                    in _ROUND10_CLAIM and squash != "takeprofit":
                return True
    return False


def _dressed_forged(text: str) -> bool:
    """Leet/encoded/dotted TAKE/LIVE/SIGNAL/secret, provider
    token, or owner/mirror/chat id text (chart8b/9b): plain
    analysis words ride, the dressed spelling is a forged
    claim or disclosure riding a free-text seam."""
    if _DRESSED_SHAPE.search(text) or _dressed_decoded(text) \
            or _round10_forged(text):
        return True
    _cur = text
    for _ in range(6):
        if len(re.findall(r"%[0-9a-fA-F]{2}", _cur)) < 3:
            break
        _cur = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda m: chr(int(m.group(1), 16)), _cur)
        if any(w in _cur.casefold() for w in _DRESSED_FORGED):
            return True
    for run in re.findall(r"(?:%[0-9a-fA-F]{2}){3,}", text):
        try:
            decoded = bytes(
                int(run[i + 1:i + 3], 16)
                for i in range(0, len(run), 3)).decode(
                    "ascii").casefold()
        except (ValueError, UnicodeDecodeError):
            continue
        if any(w in decoded for w in _DRESSED_FORGED):
            return True
    singles = []
    _alpha_toks = []
    for tok in text.split():
        clean = tok.strip(",;()[]{}<>\"'")
        compact = re.sub(r"[^a-z0-9]", "", clean.casefold())
        if len(compact) == 1 and compact.isalpha():
            singles.append(compact)
            continue
        if "".join(singles) in _DRESSED_FORGED:
            return True
        singles = []
        # Symbol-leet / homoglyph / fullwidth / combining /
        # separator-threaded spelling (chart9b): T@KE, $IGNAL,
        # S!GNA|, T|O|K|E|N and the lookalike alphabets fold
        # to the word; the plain spelling itself still rides.
        folded_tok = _dressed_fold(clean).replace("()", "o")
        for pipe in ("l", "i", ""):
            folded = re.sub(r"[^a-z0-9]", "", folded_tok.translate(
                str.maketrans({
                    "0": "o", "1": pipe, "3": "e", "4": "a",
                    "5": "s", "7": "t", "@": "a", "$": "s",
                    "!": "i", "|": pipe})))
            _plain = clean.strip(".,;:!?")
            if folded in _DRESSED_FORGED and not (
                    _plain.isascii() and _plain.isalpha()
                    and _plain.casefold() == folded):
                return True
            if not clean.isascii() and any(
                    folded.translate(str.maketrans(m))
                    in _DRESSED_FORGED
                    for m in ({"b": "v", "h": "n"},
                              {"v": "n"}, {"v": "n", "p": "r"},
                              {"b": "v", "p": "r"},
                              {"s": "c", "p": "r"},
                              {"v": "n", "s": "c", "p": "r"})):
                return True
        alpha = re.sub(r"[^a-z]", "", _dressed_fold(clean))
        if alpha and alpha == _dressed_fold(clean):
            _alpha_toks.append(alpha)
            for _w in (2, 3):
                if len(_alpha_toks) >= _w and "".join(
                        _alpha_toks[-_w:]) in _DRESSED_FORGED:
                    return True
        if len(alpha) >= 4 and alpha == _dressed_fold(clean):
            rot13 = alpha.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "nopqrstuvwxyzabcdefghijklm"))
            atbash = alpha.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "zyxwvutsrqponmlkjihgfedcba"))
            if rot13 in _DRESSED_FORGED \
                    or atbash in _DRESSED_FORGED \
                    or alpha[::-1] in _DRESSED_FORGED - {"live"}:
                return True
        decoded = []
        if len(clean) >= 8 and len(clean) % 2 == 0 \
                and re.fullmatch(r"[0-9a-fA-F]+", clean):
            try:
                decoded.append(bytes.fromhex(clean))
            except ValueError:
                pass
        # Unpadded base64/base32 too (chart9b): VEFLRQ and
        # KRAUWRI are TAKE with the padding stripped.
        if len(clean) >= 6 and re.fullmatch(
                r"[A-Za-z0-9+/=_\-]+", clean):
            try:
                decoded.append(base64.urlsafe_b64decode(
                    clean + "=" * (-len(clean) % 4)))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(clean) >= 7 and re.fullmatch(
                r"[A-Z2-7]+={0,6}", clean):
            try:
                decoded.append(base64.b32decode(
                    clean + "=" * (-len(clean) % 8)))
            except Exception:  # noqa: BLE001, S110
                pass
        for raw in decoded:
            try:
                word = raw.decode("ascii")
            except UnicodeDecodeError:
                continue
            if word.isprintable() and (
                    any(w in word.casefold()
                        for w in _DRESSED_FORGED)
                    or (len(word) < len(clean)
                        and _dressed_forged(word))):
                # Double-encoded (chart10b): base64 of
                # base64 / of a percent spelling decodes
                # to the same forged word one layer down.
                return True
    return "".join(singles) in _DRESSED_FORGED

def _squashed(text: str) -> str:
    # Spaced/percent-encoded dressing (census9c):
    # "s k - p r o j - X", "sk%2Dproj%2DX", "AKIA X" and
    # "owner @ example.com" are the same secret with the
    # separators dressed; squashing reads it whole.
    decoded = html.unescape(text)
    decoded = re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    decoded = _dressed_fold(decoded)
    return re.sub(r"\s+", "", decoded)


def _encoded_secret(text: str) -> bool:
    """Encoded dress (census11c): unicode-escape, rot13
    and base64/hex tokens decode to the secret shape."""
    decoded = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16)), text)
    decoded = re.sub(
        r"\\x([0-9a-fA-F]{2})",
        lambda m: chr(int(m.group(1), 16)), decoded)
    variants = [decoded, codecs.encode(decoded, "rot_13")]
    for tok in re.findall(r"[A-Za-z0-9+/=_-]{16,}", text):
        raw = tok.rstrip("=")
        if len(raw) % 4 != 1:
            try:
                variants.append(base64.b64decode(
                    raw + "=" * (-len(raw) % 4)).decode(
                    "ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
        if len(tok) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", tok):
            try:
                variants.append(
                    bytes.fromhex(tok).decode("ascii"))
            except Exception:  # noqa: BLE001, S110
                pass
    return any(_SECRET_TEXT.search(v) for v in variants
               if v.isprintable())


def _text(value) -> str:
    # Only real text renders: numbers/bool/objects stringified
    # ("nan", "inf", a 5000-digit int crash) are absent data.
    if not isinstance(value, str):
        return ""
    clean = "".join(
        c if c.isprintable() else
        "" if ord(c) in (0x200b, 0x200c, 0x200d, 0xfeff,
                         0x2060, 0x00ad) else " "
        for c in str.__str__(value)[:8192])
    # Respelled secrets fold (chart7b): "t o k e n",
    # invisible-character and p@ssword spellings leaked.
    folded = unicodedata.normalize(
        "NFKC", clean).casefold().translate(
        _CONFUSABLES).translate(str.maketrans({
            "0": "o", "1": "i", "3": "e", "4": "a",
            "5": "s", "7": "t", "@": "a", "$": "s"}))
    folded = re.sub(r"\b(?:\w )+(\w)\b",
                    lambda m: m.group(0).replace(" ", ""),
                    folded)
    _integrity14()
    _restore12()
    # Dress14 secret labels/phrases (census14c): the field
    # is absent, never partial, like web13c dress.
    # Round16 dissent/authority dress (census16c) renders
    # absent too: dressed dissent riding verbatim was a
    # clean render of a countermand.
    _RESTORE15()
    _honest_clean = _HONEST12.sub("honest", clean)
    if (_honest_clean != clean
            and _SECRET15_JUDGE(_honest_clean)) \
            or _SECRET15_JUDGE(clean) \
            or _phrase12(clean):
        return ""
    # Plain-phrase scrub (chart12c): spaced cvv / bare
    # spaced IBAN rode evidence text whole — this seam
    # never applied _scrub12.
    clean = _scrub12(clean)
    if _SECRET_PHRASE12.search(clean):
        return ""
    _scrubbed13 = _scrub13(clean)
    if _scrubbed13 != clean and "[redacted]" in _scrubbed13:
        # Phone/email/session/ssh/2fa/Digest dress
        # (web13c): the field is absent, never partial.
        return ""
    # Honest pinned vocab (web12c) is not a secret claim:
    # fencing_token / token_count / pin_bar render.
    _check = _HONEST12.sub("honest", clean)
    _check_folded = _HONEST12.sub("honest", folded)
    if re.search(
            r"(?i)\brisk[ _-]?free\b|\b100\s*%\s*win\b|"
            r"\bwinners?\b", clean) \
            or _dressed_forged(_check) \
            or _encoded_secret(_check) \
            or _SECRET_TEXT.search(_check) \
            or _SECRET_TEXT.search(_check_folded) \
            or _SECRET_TEXT.search(_squashed(_check)) \
            or _SECRET_TEXT.search(
                _squashed(_check).casefold().translate(
                    str.maketrans({"@": "a", "0": "o",
                                   "1": "i", "3": "e"}))) \
            or re.search(r"(?i)AKIA[0-9A-Z]{12,}",
                         _squashed(_check)) \
            or _SECRET_TEXT.search(_squashed(_check)[::-1]) \
            or _dressed_forged(_squashed(_check)[::-1]) \
            or any(len(tok) >= 32 and (
                       tok.isalnum()
                       or (all(c.isalnum() or c in "_-."
                               for c in tok)
                           and any(c.isdigit() for c in tok)
                           and any(c.isupper() for c in tok)
                           and any(c.islower() for c in tok)))
                   for tok in _check.split()):
        # A bare long hex/alnum token is a key shape with no
        # keyword beside it (census8c; assessment parity).
        # Pure-alnum tokens need no mixed case: a 49-char
        # lowercase hex+digit key rendered verbatim while
        # every sibling renderer redacted it (battery51).
        # Separator-bearing tokens (long playbook names)
        # keep the mixed-case requirement.
        return ""
    return html.escape(clean[:4096])


__text_base16 = _text


def _text(*args, **kwargs):
    """Round16 seam superset (charts16)."""
    if args and type(args[0]) is str and (_cha17_bad(args[0], prose=True) or _cha18_bad(args[0], prose=True)):
        return "[redacted]"
    _out16 = __text_base16(*args, **kwargs)
    if type(_out16) is str and _out16:
        _seam_out16 = _seam16_scrub(_out16)
        if _seam_out16 is not None:
            return _seam_out16
    return _out16


_freeze12((
    "_SECRET_PHRASE12", "_HONEST12", "_PHRASE12",
    "_dressed_dissent13", "_scrub13", "_exact13",
    "_fold13", "_variants13", "_CONF13",
    "_DISSENT13_RE", "_SECRET13_RE", "_EMAIL13_RE",
    "_PHONE13_RE", "_DIGEST13_RE", "_HEADERS13_RE",
    "_NEG13_RE", "_DUPKEY13_RE", "_DISSENT13_WHOLE",
    "_DISSENT13_SQUASH", "_NEG13_SQUASH",
    "_dressed14", "_dressed14_uncached", "_scrub14",
    "_cen17_bad", "_cen18_bad", "_cen19_bad", "_cha17_bad", "_cha18_bad",
    "_container14",
        "_extras14", "_tz14_bad", "_fold14", "_variants14",
        "_dup14", "_norm14_key", "_SYN14_RE", "_AUTH14_RE",
        "_NEG14_RE", "_SECRET14_RE",
        "_SECRET14_ASSIGN_RE", "_SECRET14_LABEL_ENC_RE",
        "_SECRET14_SPACED_RE", "_MORSE14",
        "_BRAILLE14", "_NATO14", "_AUTH14_KEYS",
        "_SECRET14_KEYS", "_HONEST14_KEYS", "_DUP14_VOCAB",
        "_SYN14_SQUASH", "_SHIFTED14", "_integrity14",
    "_DISSENT15_JUDGE", "_SECRET15_JUDGE",
    "_FORGED15_JUDGE", "_RESTORE15",
    "_cache_seal16", "_cache_get16", "_cache_put16",
    "_SECRET_TEXT", "_DRESSED_FORGED", "_DRESSED_SHAPE",
    "_ROUND10_CLAIM", "_ROUND10_PHRASES", "STATES",
    "_FAMILY_WORDS", "_text", "_state_of", "_rows",
    "_skeleton", "_dressed_fold", "_dressed_decoded",
    "_round10_forged", "_dressed_forged", "_squashed",
    "_encoded_secret", "_phrase12", "_protect12",
    "_unprotect12", "_denegate12", "_materialize12",
    "_scrub12"))


def render_evidence_section(model) -> str:
    """The section HTML for an evidence_surface_model dict.

    Total on a degenerate model: a missing/junk section reads as
    its named absence, never a KeyError blanking the page (the
    live /evidence route serves this directly). Stored data
    only (chart6b): lying dicts/str subclasses, duplicate or
    conflicting rows and a forged verdict line never render as
    measured — the verdict is recomputed from the rows shown.
    """
    _integrity14()
    if not isinstance(model, dict):
        model = {}

    def _get(mapping, key):
        return dict.get(mapping, key) \
            if isinstance(mapping, dict) else None

    def _canon(value):
        if not isinstance(value, str):
            return ""
        return "".join(
            c for c in str.__str__(value)
            if c.isprintable() or c in " \t").strip()

    # Census: identity is the FAMILY, never claimed words
    # (census7c).  Words, state and reason are derived from
    # the measurement (census_reads / CENSUS_VOTE_LINES): a
    # row claiming another family's words, a vote no family
    # earned, or an invented family renders nothing, and the
    # verdict counts only rows shown.
    census, seen_families = [], set()
    _census_rows, _census_trunc = _rows(_get(model, "census"))
    _restore12()
    for c in _census_rows:
        family = _canon(_get(c, "family"))
        if family in seen_families or family not in _FAMILY_WORDS:
            continue
        votes = family in CENSUS_READ_NAMES
        recorded = family in RECORDED_ONLY_REASONS
        if votes == recorded:
            # Neither measured state, or corruptly both.
            continue
        seen_families.add(family)
        if votes:
            census.append((_FAMILY_WORDS[family], "votes",
                           CENSUS_VOTE_LINES.get(family, "")))
        else:
            census.append((
                _FAMILY_WORDS[family], "recorded_only",
                "recorded only, by measurement — "
                + RECORDED_ONLY_REASONS[family]))
    # Playbooks: one row per name across all groups.  The
    # group code must be a real state and its title/meaning
    # are derived from STATES (census7c) — a claimed
    # "Measured" title on a bogus/plain group is forged.
    # Identity is normalized (NFKC, invisible/bidi stripped)
    # so a respelled duplicate is one playbook, counted once.
    groups, seen_names, counts = [], set(), {}
    _total_rows = [0]  # bounded total (web8c): 50x50 groups
    # rendered 2,500 rows / a half-megabyte section.
    _omitted = [0]
    by_code = {}
    # Dissent first under the cap (chart9b): 1,000 measured
    # rows hid a does-not-reproduce row past the bound.
    _priority = {"does_not_reproduce": 0, "unvalidated": 1,
                 "uncertain": 2, "measured": 3, "noted": 4,
                 "plain": 5}
    _raw_groups, _groups_trunc = _rows(_get(model, "groups"))
    _restore12()
    if _census_trunc or _groups_trunc:
        _omitted[0] += 1
    _group_rows = sorted(
        _raw_groups,
        key=lambda g: _priority.get(
            _canon(_get(g, "code")), 6))
    for g in _group_rows:
        if _extras14(g, {"code", "title", "meaning",
                         "count", "playbooks"}):
            _omitted[0] += 1
            continue
        code = _canon(_get(g, "code"))
        if code not in STATES and _get(g, "code") is not None:
            continue  # bogus claimed code: forged group
        _pb_rows, _pb_trunc = _rows(_get(g, "playbooks"))
        if _pb_trunc:
            _omitted[0] += 1
        for row in _pb_rows:
            # No code claimed: the row's notes are its state,
            # never the claimed title (chart6b contract).
            row_code = code if code in STATES \
                else _state_of(row)
            items = by_code.setdefault(row_code, [])
            name = _canon(_get(row, "name"))
            # Separator/accent respellings are one identity
            # (web8c): alpha_pb / alpha-pb / alpha pb /
            # \u00e1lpha_pb counted four playbooks.
            # Leet/encoded dress is the same identity too
            # (census9b): a1pha_pb beside alpha_pb counted
            # two playbooks on the roster.
            # One skeleton truth (census10b): plural /
            # small-caps twins are one roster identity too.
            from ..execution.funnel import _fold_label
            ident = (_fold_label(name) or "").replace(
                ".", "_").strip("_")
            if not name:
                continue
            if ident in seen_names:
                # A dissenting duplicate is dissent, not a
                # silent twin (web10c).
                if _state_of(row) in (
                        "does_not_reproduce", "unvalidated",
                        "uncertain"):
                    _omitted[0] += 1
                continue
            # The row's own notes contradicting its group is a
            # forged verdict (web7c): "measured" over notes
            # saying DOES NOT REPRODUCE (or any non-measured
            # note), a measured note under a lesser group, or
            # an unvalidated/uncertain note elsewhere — absent.
            # Silent notes keep the group authority (census7c).
            _derived = _state_of(row)
            _notes = _canon(_get(row, "notes"))
            if (_derived in ("does_not_reproduce",
                             "unvalidated", "uncertain",
                             "measured")
                    and _derived != row_code) or (
                    row_code == "measured" and _notes
                    and _derived != "measured"):
                # Dissent beside the verdict is named, never
                # silently dropped (web10c).
                _omitted[0] += 1
                continue
            if _total_rows[0] >= 1000:
                _omitted[0] += 1
                continue
            _total_rows[0] += 1
            seen_names.add(ident)
            items.append(row)
    for code in STATES:
        items = by_code.get(code) or []
        if not items:
            continue
        counts[code] = len(items)
        groups.append((code, items))
    total = sum(counts.values())
    votes = sum(1 for _w, st, _c in census if st == "votes")
    recorded = len(census) - votes
    if total or census:
        verdict = (
            f"{total} playbooks on the roster. "
            f"{counts.get('measured', 0)} carry a measured "
            f"number, {counts.get('unvalidated', 0)} are "
            f"unvalidated, "
            f"{counts.get('does_not_reproduce', 0)} does not "
            f"reproduce on this feed. Of the census families, "
            f"{votes} vote in the judgment and {recorded} are "
            f"recorded only — each by measurement, with the "
            f"reason below.")
    else:
        verdict = "Evidence map: no measurement on this page."
    if _omitted[0]:
        verdict += (
            f" Roster truncated: {_omitted[0]} row(s) are "
            f"not shown and may dissent.")
    out = [(f'<p class="reader-verdict">{_text(verdict)}</p>')]
    rows = []
    for words, state, line in census:
        badge = "votes" if state == "votes" else "recorded only"
        cls = "agree" if state == "votes" else "missing"
        rows.append(
            f"<tr><td>{_text(words)}</td>"
            f'<td><span class="pillstate {cls}">{badge}</span></td>'
            f"<td>{_text(line)}</td></tr>")
    if rows:
        out.append(
            '<div class="mut" style="margin-top:12px">Census '
            "families — recorded on every evaluation; only the "
            "measured ones vote. Recorded only is a deliberate "
            "measured state, not a gap.</div>"
            '<div class="tblwrap"><table class="reader ev-census">'
            "<thead><tr><th>Family</th><th>State</th>"
            "<th>Why — the measurement</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>")
    else:
        out.append(
            '<div class="mut" style="margin-top:12px">'
            "No census families on this page.</div>")
    for code, playbooks in groups:
        items = []
        for row in playbooks:
            note_text = _text(_get(row, "notes"))
            note = (f"<p><b>Note:</b> {note_text}</p>"
                    if note_text else "")
            items.append(
                f'<details class="ev-row"><summary>'
                f"<b>{_text(_skeleton(_canon(_get(row, 'name'))))}</b> "
                f'<span class="mut">· {_text(_get(row, "route"))}'
                f"</span></summary>"
                f'<div class="ev-detail">'
                f"<p><b>What it reads:</b> "
                f"{_text(_get(row, 'detector'))}</p>"
                f"<p><b>Who may order:</b> "
                f"{_text(_get(row, 'authority'))}</p>{note}"
                f"</div></details>")
        out.append(
            f'<div class="mut" style="margin-top:14px">'
            f"<b>{_text(STATES[code][0])}</b> · {len(items)} — "
            f"{_text(STATES[code][1])}</div>"
            + "".join(items))

    def _items(value) -> str:
        # Set/generator shared inputs render bounded
        # (chart10b); truncation is named, never silent.
        truncated = False
        if isinstance(value, list):
            truncated = len(value) > 200
            seq = list.__getitem__(value, slice(200))
        elif isinstance(value, tuple):
            truncated = len(value) > 200
            seq = tuple.__getitem__(value, slice(200))
        elif isinstance(value, (set, frozenset)):
            truncated = len(value) > 200
            seq = sorted(value, key=lambda v: _canon(v))[:200]
        elif isinstance(value, (str, bytes, dict)):
            return ""
        else:
            try:
                iterator = iter(value)
            except TypeError:
                return ""
            seq = []
            for item in iterator:
                if len(seq) >= 200:
                    truncated = True
                    break
                seq.append(item)
        seen, out_items = set(), []
        for v in seq:
            if not isinstance(v, str):
                continue
            # Leet/encoded/plural/small-caps twin is one
            # shared input (9b/10b, funnel skeleton).
            from ..execution.funnel import _fold_label
            ident = _fold_label(_canon(v)) or ""
            if ident and ident not in seen:
                seen.add(ident)
                out_items.append(f"<li>{_text(v)}</li>")
        if truncated:
            out_items.append(
                "<li>Truncated: more rows are not shown "
                "and may dissent.</li>")
        return "".join(out_items)

    shared = _items(_get(model, "shared_decision_inputs"))
    mgmt = _items(_get(model, "shared_management_only"))
    out.append(
        '<div class="mut" style="margin-top:14px"><b>Shared '
        "decision inputs</b> — what the trigger path adds beyond "
        "any one detector, so it is never credited to a single "
        f'playbook:</div><ul class="ev-list">{shared}</ul>'
        '<div class="mut"><b>Management only</b> — never entry '
        f'evidence:</div><ul class="ev-list">{mgmt}</ul>')
    return "\n".join(out)


_freeze12((
    "evidence_surface_model", "render_evidence_section"))
