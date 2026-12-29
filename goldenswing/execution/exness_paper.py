"""ExnessPaperExecutor — the $12 Exness-model paper broker.

Paper only: same signal pipeline as the live loop, but every fill is
priced and margined like an Exness Standard MT5 $12 account, NOT like
the $10,000 OANDA-model :class:`PaperExecutor` it extends:

- Starting balance $12.00, fixed 0.01 lot = 1 oz (sizing is fixed in
  the callback handler via ``RunnerConfig.fixed_lots`` — never the
  1%-risk sizer; see :mod:`goldenswing.execution.callbacks`).
- Spread $0.20/oz round-trip, commission $0.00 (vs $0.45/oz OANDA).
- Margin = notional / leverage, leverage 1:2000 (configurable).
  A trade that cannot meet margin is REFUSED (``insufficient margin``),
  never opened on credit.
- Stop-out at equity <= 0 (Exness Standard stop-out 0%): the position
  is closed at the stop-out price and the balance floors at $0.00
  (negative balance protection). Margin call at 60% is a WARNING
  only — it never closes a position, so this executor does not
  enforce it.

The margin / stop-out formulas are the same pure math as
:mod:`goldenswing.backtest.exness12` (``margin_required`` /
``stop_out_price`` there); they are repeated here rather than imported
because importing that module would drag the whole backtest +
``live.revival`` chain into the live loop. A parity test in
``tests/test_exness_paper.py`` proves the two implementations agree.

HONESTY LIMITS (read before trusting a CPI result from this loop):

- Constant leverage per run. Exness can restrict / reduce leverage
  around news / weekends / high-margin-requirement periods. A live
  $12 trade on the CPI spike could face higher margin + stop-out
  beyond what this executor models. The runner script records the
  assumed leverage in the Exness journal on every start so the
  result is read with its assumption attached.
- The feed is OANDA spot XAU as a proxy for Exness spot (same proxy
  the ``exness12`` backtest uses); basis is immaterial for timing
  logic, but fills are still simulated, never real.
- Stop-out is checked on H1 bar extremes (the loop's bar pump). A
  real account stops out tick-by-tick; intra-bar paths the H1 bar
  cannot see may stop a real trade out earlier or later.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction


def _headroom(values) -> Decimal:
    """Decimal(str) headroom (size7b): float order
    cancellation swallowed shortfalls at large scale, while
    exact-binary fsum refused decimal equality
    ($1.20 = $1.00 margin + $0.20 spread)."""
    return sum((Decimal(str(v)) for v in values), Decimal(0))

from ..backtest.harness import ExitConfig
from .executor import (
    AccountState,
    OrderRequest,
    OrderResult,
    validate_order_request,
)
from .manager import _bar_key, _direction, _fin, _integral, _pos_fin
from .paper import PaperExecutor, _Meta, _snapshot_request, _valid_bar
from .risk import (
    SymbolSpec,
    _exec16_authority_claim,
    _exec16_variants,
    _norm_vocab,
    _phrase_dissent,
    gold_spec,
)

# Exness Standard MT5 specs (owner screenshot + verified stop-out).
START_BALANCE_12 = 12.00
LOT_OZ = 1.0  # 0.01 lot XAUUSD = 1 oz (1 lot = 100 oz)
LEVERAGE = 2000.0
SPREAD_PER_OZ = 0.20  # 0.2 interpreted as $0.20/oz round-trip
COMMISSION_PER_TRADE = 0.00
MARGIN_CALL_LEVEL = 60.0  # % margin level, warning only, never closes
STOP_OUT_LEVEL = 0.0  # % margin level, equity <= 0 closes
OZ_PER_LOT = 100.0


def _snapshot16():
    """Module judges/vocab/class snapshot (sizing16b):
    an on_fill/on_close callback or descriptor getter
    rebinding margin_required or the authority judge
    minted the next fill/order and governed every later
    verdict.  Mutations never outlive their segment."""
    globals_copy = dict(globals())
    classes = [
        (value, dict(vars(value)))
        for value in globals_copy.values()
        if type(value) is type
        and value.__module__ == __name__]
    return globals_copy, classes


def _restore16(snapshot):
    globals_copy, classes = snapshot
    current = globals()
    for key in list(current):
        if key not in globals_copy:
            del current[key]
    for key, value in globals_copy.items():
        if current.get(key) is not value:
            current[key] = value
    for cls, snap in classes:
        try:
            for name in list(vars(cls)):
                if name not in snap:
                    delattr(cls, name)
            for name, value in snap.items():
                if vars(cls).get(name) is not value:
                    setattr(cls, name, value)
        except Exception:  # noqa: BLE001,S110 - best effort
            pass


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


def margin_required(entry: float, lot_oz: float = LOT_OZ,
                    leverage: float = LEVERAGE) -> float:
    """Margin = notional / leverage. Notional = entry * oz.

    Unlimited leverage (inf) -> margin ~$0. 1:2 -> ~$2000 at $4000
    gold, so a $12 account CANNOT open even 0.01 lot at 1:2.
    """
    # Exec5: NaN leverage / negative entry / negative oz
    # minted NaN/negative margin that compared as affordable.
    # Exact Decimal/Fraction arithmetic (size13c): a finite
    # Decimal leverage past float range (1e400) converted to
    # inf and read as UNLIMITED, and Decimal hairs past the
    # price/oz envelopes rounded into them in float.
    def _pos(v):
        if type(v) is Decimal:
            if not v.is_finite() or v <= 0:
                return None
            # Exponent guard: Fraction(Decimal('1e100000'))
            # builds a 332k-bit int; past every envelope/cap
            # a sentinel past them all judges the same.
            if v.adjusted() > 400:
                return Fraction(10) ** 401
            if v.adjusted() < -400:
                return Fraction(1, 10 ** 401)
            return Fraction(v)
        if type(v) is Fraction:
            if v.numerator.bit_length() > 8192 \
                    or v.denominator.bit_length() > 8192:
                return None
            return v if v > 0 else None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        # Underlying stored value (size6b): a lying __float__
        # leverage minted near-zero margin.
        try:
            f = float.__float__(v) if isinstance(v, float) \
                else float(int.__int__(v))
        except OverflowError:
            return None     # huge int (exec12c) crashed margin
        return Fraction(Decimal(repr(f))) \
            if math.isfinite(f) and f > 0 else None
    # Stored leverage only (size7b): a float subclass stored
    # 2000 claiming inf minted $0 margin, and stored -inf
    # read as unlimited.  Only stored float +inf (or None,
    # the documented unlimited shape) is unlimited; a finite
    # Decimal/Fraction leverage is capped below, never inf.
    if leverage is None or (isinstance(leverage, float)
                            and float.__float__(leverage)
                            == float("inf")):
        lev = None
    else:
        lev = _pos(leverage)
        if lev is None:
            return 1e18  # junk leverage: unaffordable, finite
    e, oz = _pos(entry), _pos(lot_oz)
    # Price/oz envelopes (size7b), judged exact (size13c):
    # epsilon entry/oz minted epsilon margin; a hair past
    # the ceiling is past it, however float rounds it.
    if e is None or oz is None \
            or not Fraction(1, 10000) <= e <= 10000000 \
            or not Fraction(1, 1000000) <= oz <= 1000000:
        return 1e18  # unmeasurable margin = unaffordable, finite
    if lev is None:
        return 0.0
    # Finite leverage past the feed's account cap (100000) is
    # not unlimited leverage (size5a): 1e308 read as margin ~$0
    # and skipped the shield.  Explicit inf above stays $0.
    lev = min(lev, Fraction(100000))
    exact = e * oz / lev
    out = float(exact)
    if not math.isfinite(out):
        return 1e18
    # Sub-cent finite-leverage margin rounds UP to the cent
    # — never epsilon-skipped; a hair past the cent never
    # rounds DOWN to it in float (size13c).
    out = max(out, 0.01)
    if Fraction(out) < Fraction(exact):
        out = math.nextafter(out, math.inf)
    return out


def stop_out_price(entry: float, direction: int, balance_before: float,
                   spread: float = SPREAD_PER_OZ,
                   lot_oz: float = LOT_OZ) -> float:
    """Price at which equity hits $0 (stop-out 0%).

    Equity(t) = balance_before + direction*(price-entry)*oz - spread_total,
    where spread_total = spread_per_oz * oz. Set = 0 and solve.
    For 1 oz: long stop-out = entry - (balance - spread).
    """
    # Exec5 junk: direction=0 read short, NaN in -> NaN out.
    # Exec7c stored values: a balance storing 0 while
    # claiming 1e6 via __float__ minted a stop-out price
    # beyond entry (fabricated profit level).
    if type(direction) is not int or direction not in (1, -1):
        return 0.0
    entry_f = _pos_fin(entry)
    balance_f = _fin(balance_before)
    spread_f = _fin(spread)
    oz_f = _pos_fin(lot_oz)
    if entry_f is None or entry_f > 1e7 or balance_f is None \
            or balance_f < 0 or balance_f > 1e12 \
            or spread_f is None or spread_f < 0 \
            or spread_f > 1e4 or oz_f is None or oz_f > 1e4:
        # Exec6c: a negative balance minted a stop-out price
        # BEYOND entry (long 105.2 on entry 100) — a fabricated
        # profit level.  Unmeasurable reads 0.0, as junk does.
        return 0.0
    spread_total = spread_f * oz_f
    room = balance_f - spread_total
    out = entry_f - room / oz_f if direction == 1 \
        else entry_f + room / oz_f
    # Balance at/below the spread: already stopped out at
    # entry, never a level beyond it.
    out = min(out, entry_f) if direction == 1 \
        else max(out, entry_f)
    return out if 0.0 < out <= 1e7 else 0.0


class ExnessPaperExecutor(PaperExecutor):
    """PaperExecutor priced/margined as an Exness $12 account.

    Inherits the fill-at-next-bar-open + ExitStepper management from
    :class:`PaperExecutor`, with three Exness differences:

    1. ``spread_cost`` defaults to $0.20/oz (not $0.45/oz OANDA).
    2. :meth:`place_order` refuses trades the account cannot margin
       (``insufficient margin``) or cannot cover the spread for.
    3. :meth:`advance` checks equity stop-out BEFORE the exit stepper
       on every bar (stop-out wins over the structural stop, matching
       the ``exness12`` backtest's conservative ordering), and floors
       the balance at $0.00 on a blow-up.
    """

    # Junk constructor balance reads as the $12 book, never
    # the base class's $10,000 (see PaperExecutor).
    _standing_balance = START_BALANCE_12
    _standing_spread_cost = SPREAD_PER_OZ

    def __init__(self, spec: SymbolSpec | None = None, *,
                 balance: float = START_BALANCE_12,
                 spread_cost: float = SPREAD_PER_OZ,
                 leverage: float = LEVERAGE,
                 exits: ExitConfig | None = None,
                 on_close=None, on_fill=None):
        # Underlying stored value (size6b): a lying __float__
        # leverage was stored at its hook's number.
        # Finite Decimal/Fraction leverage past float range
        # is capped, never unlimited (size13c): float() of
        # Decimal('1e400') is inf and minted $0 margin.
        if (type(leverage) is Decimal and leverage.is_finite()
                or type(leverage) is Fraction) and leverage > 0:
            _lev = 100000.0 if leverage > 100000 \
                else float(leverage)
            # Exact hair (sizing15b): leverage a hair under
            # 2000 float-rounded onto it and minted the
            # exactly-on margin; bind the next float inside
            # the stated leverage.
            if leverage <= 100000 and Fraction(leverage) \
                    < Fraction(Decimal(repr(_lev))):
                _lev = math.nextafter(_lev, 0.0)
        else:
            try:
                _lev = float.__float__(leverage) \
                    if isinstance(leverage, float) \
                    else float(int.__int__(leverage)) \
                    if isinstance(leverage, int) \
                    and not isinstance(leverage, bool) \
                    else leverage
            except OverflowError:
                _lev = float("nan")  # huge int: unmeasurable
        if _lev is None or (isinstance(_lev, float)
                            and math.isinf(_lev)
                            and isinstance(leverage, float)):
            self._leverage = float("inf")
        elif isinstance(_lev, bool) \
                or not isinstance(_lev, (int, float)) \
                or not math.isfinite(float(_lev)) \
                or _lev <= 0:
            # Exec5: NaN leverage passed <=0 and orders queued
            # on NaN margin.  Junk leverage = margin
            # unmeasurable (1e18), every order refused named.
            self._leverage = float("nan")
        else:
            # Finite leverage past the account cap is not
            # unlimited leverage (margin_required caps too).
            self._leverage = min(float(_lev), 100000.0)
        super().__init__(spec or gold_spec(), balance=balance,
                         spread_cost=spread_cost, exits=exits,
                         on_close=on_close, on_fill=on_fill)
        # Exact hairs (sizing15b): a Fraction balance a
        # hair under $2.20 float-rounded onto the
        # margin+spread boundary and filled; a spread a
        # hair over $0.20 rounded onto it the same way.
        # Shave the stored float inside the stated exact
        # value — exactly-on still passes, a hair past
        # the boundary refuses.
        if type(balance) in (Decimal, Fraction) \
                and isinstance(self._balance, float) \
                and math.isfinite(self._balance):
            try:
                if Fraction(balance) < Fraction(
                        Decimal(repr(self._balance))):
                    self._balance = math.nextafter(
                        self._balance, -math.inf)
            except (ValueError, OverflowError):
                pass
        if type(spread_cost) in (Decimal, Fraction) \
                and isinstance(self._half_spread, float) \
                and math.isfinite(self._half_spread):
            try:
                if Fraction(spread_cost) > 2 * Fraction(
                        Decimal(repr(self._half_spread))):
                    self._half_spread = math.nextafter(
                        self._half_spread, math.inf)
            except (ValueError, OverflowError):
                pass

    # ------------------------------------------------------------ views
    @property
    def leverage(self) -> float:
        return self._leverage

    def _pending_entries(self):
        """Stored pending (ticket, request) entries in any
        container dress (sizing15b): deque / mappingproxy /
        ChainMap reserves read as an unreadable book or
        were dropped; every stated reserve counts."""
        pending = getattr(self, "_pending_orders", None)
        try:
            if isinstance(pending, list):
                return list(list.__iter__(pending))[:256]
            if isinstance(pending, dict):
                return list(dict.items(pending))[:256]
            if type(pending).__name__ == "mappingproxy":
                return list(pending.items())[:256]
            if type(pending).__name__ == "ChainMap":
                out = []
                for m in list(object.__getattribute__(
                        pending, "maps"))[:16]:
                    if isinstance(m, dict):
                        out.extend(dict.items(m))
                    elif type(m).__name__ == "mappingproxy":
                        out.extend(m.items())
                return out[:256]
            if type(pending).__name__ == "deque" or \
                    isinstance(pending, tuple):
                return list(pending)[:256]
        except Exception:  # noqa: BLE001 - unreadable book
            return None
        return None

    def _tracked_positions(self):
        """Stored tracked positions in any container dress
        (sizing15b): used margin behind mappingproxy /
        ChainMap / deque poisoned free margin whole."""
        tracked = getattr(self, "_tracked", None)
        try:
            if isinstance(tracked, dict):
                return list(dict.values(tracked))[:256]
            if type(tracked).__name__ == "mappingproxy":
                return list(tracked.values())[:256]
            if type(tracked).__name__ == "ChainMap":
                out = []
                for m in list(object.__getattribute__(
                        tracked, "maps"))[:16]:
                    if isinstance(m, dict):
                        out.extend(dict.values(m))
                    elif type(m).__name__ == "mappingproxy":
                        out.extend(m.values())
                return out[:256]
            if type(tracked).__name__ == "deque" or \
                    isinstance(tracked, (list, tuple)):
                return list(tracked)[:256]
        except Exception:  # noqa: BLE001 - unreadable book
            return None
        return None

    def _normalize_book(self) -> None:
        """Container book dress (sizing15b) normalises to
        the plain list/dict shapes every margin and
        duplicate scan judges — a mappingproxy pending
        book read unreadable in the base scan."""
        if not isinstance(
                getattr(self, "_pending_orders", None), list):
            entries = self._pending_entries()
            if entries is not None:
                self._pending_orders = list(entries)
        if not isinstance(getattr(self, "_tracked", None),
                          dict):
            tracked = getattr(self, "_tracked", None)
            try:
                if type(tracked).__name__ == "mappingproxy":
                    self._tracked = dict(tracked)
                elif type(tracked).__name__ == "ChainMap":
                    merged = {}
                    for m in reversed(list(
                            object.__getattribute__(
                                tracked, "maps"))[:16]):
                        if isinstance(m, dict):
                            merged.update(dict.items(m))
                        elif type(m).__name__ == \
                                "mappingproxy":
                            merged.update(m.items())
                    self._tracked = merged
                else:
                    positions = self._tracked_positions()
                    if positions is not None:
                        self._tracked = {
                            i + 1: pos for i, pos in
                            enumerate(positions)}
            except Exception:  # noqa: BLE001,S110 - poisoned
                pass

    def _authority_dissent(self) -> bool:
        """Forged-authority / dissent attrs on the executor
        (sizing15b, widened sizing16b): authority synonyms
        (true/real/approved/validated/legit included) and
        transformed/encoded/NATO/morse authority beside a
        margin stem, birth-dressed stem attrs, descriptor
        twins, and meta/note container or phrase dissent
        beside the book — authority dress over a sizing
        stem is itself the dissent, never minted, never
        ignored.  Plain credit/bonus policy is unchanged
        (ignored, never margin); honest extras
        (official_volume, margin_used, pass_rate) name no
        authority-plus-stem pair."""
        _known = {
            "_balance", "_half_spread", "_leverage",
            "_tracked", "_pending_orders", "_pending_closes",
            "_spec", "_exits", "_callback_errors",
            "_stepper", "_last_close", "_book_symbol_cache",
            "_next_ticket", "_meta", "closed",
            "_last_bar_index", "_last_bar_time_key",
            "on_fill", "on_close", "credit", "bonus"}
        _stems = (
            "leverage", "margin", "freemargin", "volumemax",
            "balance", "equity", "demo", "connected",
            "healthy", "ok", "live", "halted", "halt",
            "paused", "offline", "disconnected", "loss",
            "losses", "positions", "drawdown", "credit",
            "bonus", "filled", "confirmed", "recovered",
            "clear", "eligible", "authority")
        _stem_norms = {_norm_vocab(w) for w in _stems}
        _filler = {"claim", "state", "status", "flag",
                   "value", "is", "active", "mode"}

        def _claim_of(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "yes", "on", "1"):
                    return True
                if low in ("false", "no", "off", "0"):
                    return False
            return None

        def _key_dissent(key, value):
            if not isinstance(key, str) or key in _known:
                return False
            # Sizing18 round18 dress beside the book:
            # dressed sizing stem, authority-18 beside
            # a stem and bare authority-18 dissent;
            # honest decreed_volume / sworn_session /
            # margin_used / pass_rate stand.
            if key.strip().casefold() in _SIZ18_AUTH18 \
                    or _siz18_identity(key) is not None \
                    or _siz18_bad(
                        key, secret_claims=False):
                return True
            if _exec16_authority_claim(key, _stems):
                return True
            tokens = [t for t in re.split(
                r"[^a-z]+", key.lower()) if t]
            norms = {_norm_vocab(key)} | {
                _norm_vocab(t) for t in
                _exec16_variants(key)} | {
                _norm_vocab("".join(
                    c for c in t if c.isascii()))
                for t in _exec16_variants(key)}
            # Birth-dressed stem attr (sizing16b): a
            # base85/morse/rot13 "leverage"/"demo" attr
            # stating the book fact in dress.
            plain_tokens = {_norm_vocab(t) for t in tokens}
            rest = set(tokens) - set(_stems)
            if plain_tokens & _stem_norms and rest <= _filler \
                    and (rest or key.lower() not in (
                        "demo", "connected", "healthy",
                        "ok")):
                # Stem+filler claim (leverage_claim); plain
                # honest neighbours name the stem with a
                # non-filler companion (margin_used).
                return True
            if norms & _stem_norms and key.lower() not in (
                    "demo", "connected", "healthy", "ok",
                    "margin_used", "official_volume") \
                    and (not plain_tokens & _stem_norms
                         or any(c not in
                                "abcdefghijklmnopqrstuvwxyz_"
                                for c in key.lower())):
                return True
            claim = _claim_of(value)
            last = tokens[-1] if tokens else ""
            return bool(
                (last in ("demo", "connected", "healthy",
                          "ok") and claim is False)
                or (last in ("halted", "paused", "live",
                             "offline", "disconnected")
                    and claim is True))

        def _value_dissent(value, depth=0):
            if isinstance(value, str):
                return _phrase_dissent(value) or \
                    _exec16_authority_claim(value, _stems) \
                    or value.strip().casefold() \
                    in _SIZ18_AUTH18 or _siz18_bad(
                        value, prose=True) or (
                        _siz18_identity(value.strip())
                        in _SIZ18_DISSENT)
            if depth >= 3:
                return False
            entries = None
            try:
                if isinstance(value, dict):
                    entries = list(dict.items(value))[:64]
                elif type(value).__name__ == "mappingproxy":
                    entries = list(value.items())[:64]
                elif type(value).__name__ == "ChainMap":
                    entries = []
                    for m in list(object.__getattribute__(
                            value, "maps"))[:16]:
                        if isinstance(m, dict):
                            entries.extend(
                                list(dict.items(m))[:64])
                elif isinstance(value, (list, tuple)) or \
                        type(value).__name__ == "deque":
                    items = list(value)[:64]
                    entries = [
                        (item[0], item[1]) for item in items
                        if isinstance(item, (list, tuple))
                        and len(item) == 2]
                    if any(_value_dissent(item, depth + 1)
                           for item in items
                           if isinstance(item, str)):
                        return True
            except Exception:  # noqa: BLE001 - unreadable
                return True
            if entries:
                return any(
                    _key_dissent(k, v)
                    or _value_dissent(v, depth + 1)
                    for k, v in entries)
            # Sizing17b: a nested object beside the book
            # (meta={"b": NS(sealed_leverage=2)}) hid its
            # stored/descriptor claims from the container
            # walk; judge them like top-level attrs.
            if value is not None and not isinstance(
                    value, (bool, int, float, bytes,
                            bytearray)):
                stored = getattr(value, "__dict__", None)
                if isinstance(stored, dict) and any(
                        _key_dissent(k, v)
                        or _value_dissent(v, depth + 1)
                        for k, v in list(
                            dict.items(stored))[:64]):
                    return True
                for klass in type(value).__mro__:
                    if klass is object:
                        continue
                    for k, attr in list(
                            vars(klass).items())[:64]:
                        if k.startswith("__") or callable(
                                attr) or isinstance(
                                attr, (classmethod,
                                       staticmethod)):
                            continue
                        if _key_dissent(k, None):
                            return True
            return False

        try:
            stored = vars(self)
        except Exception:  # noqa: BLE001 - no stored attrs
            stored = {}
        if isinstance(stored, dict):
            for key, value in list(
                    dict.items(stored))[:128]:
                if _key_dissent(key, value):
                    return True
                if key not in _known and _value_dissent(
                        value):
                    return True
        # Descriptor / class-attr twins (sizing16b): an
        # approved_leverage property or a note property
        # stating the claim was never read — the name
        # alone dissents, note/meta values judge under
        # pin/restore.
        for klass in type(self).__mro__:
            if klass in (object, ExnessPaperExecutor,
                         PaperExecutor) or klass.__module__ \
                    .startswith("goldenswing.execution."):
                continue
            for key, attr in list(vars(klass).items())[:128]:
                if key.startswith("__") or key in _known \
                        or callable(attr):
                    continue
                if _key_dissent(key, None):
                    return True
                if key in ("note", "meta") and hasattr(
                        attr, "__get__"):
                    snapshot = _snapshot16()
                    try:
                        value = attr.__get__(
                            self, type(self))
                    except Exception:  # noqa: BLE001
                        return True
                    finally:
                        _restore16(snapshot)
                    if _value_dissent(value):
                        return True
        return False

    def _book_snapshot(self):
        """Stored book facts a margin verdict rests on
        (sizing14b TOCTOU): a tracked/pending descriptor
        flipping leverage, balance, half-spread or the
        book itself mid-check combined the favourable leg
        of each snapshot.  Compared after the reads."""
        def _stored(v):
            if isinstance(v, float):
                f = float.__float__(v)
                return ("float", "nan" if math.isnan(f) else f)
            if isinstance(v, int) and not isinstance(v, bool):
                return ("int", int.__int__(v))
            return ("other", type(v).__name__)
        pending = self._pending_entries()
        tracked = self._tracked_positions()
        return (
            _stored(getattr(self, "_balance", None)),
            _stored(getattr(self, "_half_spread", None)),
            _stored(getattr(self, "_leverage", None)),
            tuple((repr(e[0]), id(e[1]))
                  if isinstance(e, (list, tuple))
                  and len(e) == 2 else id(e)
                  for e in pending)
            if pending is not None else None,
            tuple(sorted(id(v) for v in tracked))
            if tracked is not None else None,
            self._authority_dissent())

    def margin_for(self, entry: float, volume_lots: float,
                   _leverage=None,
                   _margin_required=margin_required) -> float:
        """Margin for ``volume_lots`` at ``entry`` under this leverage."""
        lev = self._leverage if _leverage is None else _leverage
        # Exact volume envelope (size13c): a Decimal hair
        # past 100 lots rounded into the cap in float.
        if type(volume_lots) is Decimal:
            if not volume_lots.is_finite() \
                    or volume_lots < Decimal("1e-8") \
                    or volume_lots > 100:
                return 1e18
            return _margin_required(
                entry, lot_oz=volume_lots * 100,
                leverage=lev)
        if type(volume_lots) is Fraction:
            if volume_lots < Fraction(1, 100000000) \
                    or volume_lots > 100:
                return 1e18
            return _margin_required(
                entry, lot_oz=volume_lots * 100,
                leverage=lev)
        vol = _pos_fin(volume_lots)
        if vol is None or vol < 1e-8 or vol > 100.0:
            return 1e18  # junk/oversize lots are unmeasurable
        return _margin_required(
            entry, lot_oz=vol * OZ_PER_LOT,
            leverage=lev)

    def account_state(self) -> AccountState:
        # Descriptor getters are operator code (sizing16b):
        # judge/vocab rebinding never outlives the read.
        _snapshot = _snapshot16()
        try:
            return self._account_state_judged()
        finally:
            _restore16(_snapshot)

    def _account_state_judged(self) -> AccountState:
        """Balance + equity + free margin (equity - used margin).

        The base class reports free_margin = equity; here free margin
        subtracts the margin actually used by open positions, because
        that is the number a margin call / stop-out is judged against.
        """
        # Total (size6b): a forged/raising tracked book raised
        # out of account_state and place_order instead of
        # refusing by name.  Unreadable book = poisoned free
        # margin (huge negative), never fabricated equity.
        _snap = self._book_snapshot()
        lev = self._leverage
        try:
            state = super().account_state()
            balance, equity, currency = (state.balance,
                                         state.equity,
                                         state.currency)
        except Exception:  # noqa: BLE001 — poisoned below
            balance = _fin(getattr(self, "_balance", None)) or 0.0
            equity, currency = 0.0, "USD"
            # Poison inside the AccountState envelope
            # (battery53): -1e18 clamped to 0.0 at
            # construction, losing the poisoned sign.
            return AccountState(balance=balance, equity=equity,
                                free_margin=-1e15,
                                currency=currency,
                                leverage=lev)
        used = 0.0
        tracked = self._tracked_positions()
        if self._authority_dissent():
            tracked = None
        if tracked is None:
            used = 1e18
        else:
            _seen_ids: set[int] = set()
            for pos in tracked:
                if id(pos) in _seen_ids:
                    continue
                _seen_ids.add(id(pos))
                try:
                    used += self.margin_for(
                        getattr(pos, "entry_price", None),
                        getattr(pos, "volume", None),
                        _leverage=lev)
                except Exception:  # noqa: BLE001 — poisoned
                    used += 1e18
        if self._book_snapshot() != _snap:
            # Book flipped mid-read (sizing14b): the free
            # margin just computed mixes snapshots — poison
            # it, never report the favourable mixture.
            used = 1e18
        return AccountState(
            balance=balance, equity=equity,
            free_margin=-1e15 if used >= 1e15
            else equity - used,
                            currency=currency,
                            leverage=lev)

    # -------------------------------------------------------- Executor API
    def place_order(self, request: OrderRequest) -> OrderResult:
        _snapshot = _snapshot16()
        try:
            return self._place_order_judged(request)
        finally:
            _restore16(_snapshot)

    def _place_order_judged(
            self, request: OrderRequest) -> OrderResult:
        _snapshot = _snapshot16()
        # Exec6c: validate BEFORE touching request fields — a
        # junk volume raised ValueError out of place_order, and
        # a NaN balance/half-spread compared False through
        # every margin check and queued on no evidence.
        if not isinstance(request, OrderRequest):
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        # Snapshot once (exec7c): margin judged the claimed
        # shape, the book stored another.
        request = _snapshot_request(request)
        if request is None:
            return OrderResult(False, message="not an OrderRequest",
                               reason_code="order.invalid_request")
        refusal = validate_order_request(request)
        # Request descriptor reads are operator code
        # (sizing16b): restore judges before judging.
        _restore16(_snapshot)
        if refusal is not None:
            return refusal
        if request.order_kind != "market":
            return OrderResult(
                False, message="paper executor does not rest "
                               f"{request.order_kind} orders — "
                               "refused, never converted to "
                               "market",
                reason_code="order.invalid_request")
        self._normalize_book()
        # Volume captured once, underlying value (size6b).
        _vol = _pos_fin(request.volume)
        if _vol is None or _vol < 1e-8:
            return OrderResult(
                False, message="insufficient margin: volume "
                               "unmeasurable — refused")
        oz = _vol * OZ_PER_LOT

        def _scale(r):
            # Notional scale = the HIGHEST honest price ref
            # (size6b): first-present let a resting buy-stop
            # at 4000 reserve at its 2000 entry_ref.  Exec5:
            # entry_ref=0 skipped margin entirely — stop_loss
            # is the fallback scale, same magnitude.
            vals = []
            for _v in (getattr(r, "entry_ref", None),
                       getattr(r, "order_price", None),
                       getattr(r, "stop_loss", None)):
                _pv = _pos_fin(_v)
                if _pv is not None:
                    vals.append(_pv)
            return max(vals) if vals else None
        entry_ref = _scale(request)
        _snap = self._book_snapshot()
        _snap_lev = self._leverage
        if entry_ref is None:
            return OrderResult(
                False, message="insufficient margin: entry "
                               "unmeasurable — refused")

        def _judge():
            """One full margin pass, or the named refusal.

            Exec6c: FREE margin, pending orders reserved —
            equity alone let 20 queued orders each pass
            against the same $12 and fill together on credit.
            Size6b: forged queue/book refuses by name; free
            must cover margin AND spread.  Size7b: duplicate
            ticket = one order reserved once (max of copies,
            never double-counted, never under-counted), junk
            ticket identity is a corrupt book, fsum headroom
            (float cancellation swallowed shortfalls), and
            the leverage in the refusal message is formatted
            from the stored value — a mutated str leverage
            raised ValueError out of place_order."""
            balance = _fin(self._balance)
            half = _fin(self._half_spread)
            if balance is None or half is None or half < 0:
                return OrderResult(
                    False, message="insufficient margin: "
                                   "account state "
                                   "unmeasurable — refused",
                            reason_code="order.no_money")
            if balance <= 0:
                return OrderResult(
                    False, message="account blown (balance "
                                   "<= 0) — Exness stop-out "
                                   "already hit, no new risk",
                            reason_code="order.no_money")
            spread_total = float(half * 2.0 * oz)
            if balance <= spread_total:
                return OrderResult(
                    False, message="insufficient_for_spread: "
                                   f"balance {balance:.2f} "
                                   f"<= spread "
                                   f"{spread_total:.2f}",
                            reason_code="order.no_money")
            margin = self.margin_for(
                entry_ref, _vol, _leverage=_snap_lev)
            try:
                free = self.account_state().free_margin
                pending = self._pending_entries()
                if pending is None:
                    raise TypeError("pending book unreadable")
                reserve_by_ticket = {}
                for _entry in pending:
                    _t, _req = _entry
                    if type(_t) is not int or _t <= 0:
                        raise TypeError(
                            "pending ticket identity corrupt")
                    _pref = _scale(_req)
                    _need = self.margin_for(
                        _pref if _pref is not None else entry_ref,
                        getattr(_req, "volume", None),
                        _leverage=_snap_lev)
                    reserve_by_ticket[_t] = max(
                        _need, reserve_by_ticket.get(_t, 0.0))
                reserves = list(reserve_by_ticket.values())
            except Exception:  # noqa: BLE001 — named refusal
                return OrderResult(
                    False, message="insufficient margin: "
                                   "pending book unreadable "
                                   "— refused",
                            reason_code="order.no_money")
            headroom = _headroom(
                [free, -margin, -spread_total]
                + [-r for r in reserves]) \
                if math.isfinite(free) else Decimal(-1)
            if not math.isfinite(margin) \
                    or not math.isfinite(free) or free <= 0 \
                    or headroom < 0:
                _lev = _fin(self._leverage)
                if _lev is not None:
                    _lev_s = f"{_lev:.0f}"
                elif isinstance(self._leverage, float) and \
                        float.__float__(self._leverage) \
                        == float("inf"):
                    _lev_s = "inf"
                else:
                    _lev_s = "unmeasurable"
                return OrderResult(
                    False, message="insufficient margin: "
                                   f"free margin {free:.2f} "
                                   f"< margin {margin:.2f} "
                                   f"+ spread {spread_total:.2f} "
                                   f"+ reserve "
                                   f"{math.fsum(reserves):.2f} "
                                   f"(entry {entry_ref:.1f}, "
                                   f"{_vol:.2f} lots, leverage "
                                   f"1:{_lev_s})",
                            reason_code="order.no_money")
            return None

        # Two passes (size7b TOCTOU): balance/book flipping
        # between the first read and the queueing must not
        # ride the stale snapshot; both passes must pass.
        refusal = _judge()
        _restore16(_snapshot)
        if refusal is None:
            refusal = _judge()
            _restore16(_snapshot)
        if refusal is not None:
            return refusal
        if self._book_snapshot() != _snap:
            # Book flipped under the verdict (sizing14b):
            # leverage/balance/queue changed mid-check, so
            # no single snapshot supports this order.
            return OrderResult(
                False, message="insufficient margin: book "
                               "flipped mid-check — refused",
                        reason_code="order.no_money")
        return super().place_order(request)

    # ------------------------------------------------------------ bar pump
    def advance(self, bar: dict) -> list[dict]:
        _snapshot = _snapshot16()
        try:
            return self._advance_pump(bar)
        finally:
            _restore16(_snapshot)

    def _advance_pump(self, bar: dict) -> list[dict]:
        _snapshot = _snapshot16()
        """Base fill/step pump + equity stop-out before the stepper.

        Mirrors :meth:`PaperExecutor.advance` (fills at the open,
        manual closes at the open, stepper management) with one
        addition: for every open position, if the bar's adverse
        extreme reaches the equity stop-out price, the position is
        closed at that price (or the open, if gapped through) with
        reason ``stop_out_blowup`` and the balance floors at $0.00.
        Stop-out is checked BEFORE the stepper so it always wins
        over the structural stop on the same bar.
        """
        # exec3: same hardened pump as the base — corrupt bar is
        # absent, pending work consumed before callbacks, fills
        # re-validated and fill-through-stop closed immediately.
        if isinstance(bar, dict):
            bar = dict(dict.items(bar))  # callback snapshot
        valid = _valid_bar(bar)
        if valid is not None and not self._bar_scale_ok(
                valid[1], valid[4]):
            valid = None
        if valid is not None and self._is_replay(valid[0], bar):
            # Redelivered/regressing bar (modes8b): protective
            # only, exactly like a corrupt bar — pending work
            # survives, nothing re-banks or re-times.
            valid = None
        if valid is None:
            # Stop-out leg of the protective pass: a corrupt
            # favourable leg never vetoes liquidation either.
            events = []
            if isinstance(bar, dict):
                for ticket in list(dict.keys(self._tracked)) \
                        if isinstance(self._tracked, dict) else []:
                    pos = self._tracked.get(ticket)
                    if pos is None:
                        continue
                    so_price = self._stop_out_price(pos)
                    d = _direction(pos.direction)
                    # Respelled adverse spelling (exec11c):
                    # exact-key read rode through the equity
                    # stop-out on a corrupt bar; the most
                    # adverse duplicate spelling governs,
                    # exactly as the stepper reads it.
                    _adv_name = "low" if d == 1 else "hlgh"
                    _adv_vals = [
                        _pos_fin(v) for k, v in dict.items(bar)
                        if _bar_key(k) == _adv_name]
                    _adv_vals = [v for v in _adv_vals
                                 if v is not None]
                    adverse = (min(_adv_vals) if d == 1
                               else max(_adv_vals)) \
                        if d is not None and _adv_vals else None
                    if so_price is not None and adverse is not None \
                            and ((d == 1 and adverse <= so_price)
                                 or (d == -1
                                     and adverse >= so_price)):
                        self._close_volume(
                            pos, None,
                            self._exit_price(so_price, d),
                            "stop_out_blowup",
                            _integral(dict.get(bar, "index"))
                            or 0,
                            events)
                        if self._balance < 0:
                            self._balance = 0.0
            return events + self._protective_advance(bar)
        idx, o, h, l, c = valid
        self._note_bar(idx, bar)
        self._last_close[self._book_symbol()] = c
        events: list[dict] = []
        pending_closes, self._pending_closes = self._pending_closes, []
        # Container book dress (sizing15b) normalises to
        # the plain shapes the pump judges.
        _entries = self._pending_entries()
        pending_orders = _entries if _entries is not None \
            else self._pending_orders
        self._pending_orders = []
        if not isinstance(self._tracked, dict):
            _pending_keep = self._pending_orders
            self._normalize_book()
            self._pending_orders = _pending_keep
        # Junk pending entries (exec11c) crashed the pump.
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

        # 1. manual closes at the open (base behaviour)
        for ticket, volume in pending_closes:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            self._close_volume(
                pos, volume,
                self._exit_price(o, _direction(pos.direction) or 1),
                "manual", idx, events)

        # 2. pending orders fill at the open (base behaviour).
        # Exec6c fill-time margin: an imported/forged pending
        # queue bypassed place_order's reserve — each fill
        # must still meet margin at the open price against
        # free margin, or it is refused named, never credited.
        _filled_tickets = set()
        # Callback dissent (sizing15b): an on_fill callback
        # flipping leverage/half-spread mid-pump minted the
        # next fill on credit.  The pump's book facts are
        # fixed at its start; a flip restores them and the
        # fill it tried to mint refuses.
        _pump_lev = self._leverage
        _pump_half = self._half_spread
        for ticket, req in pending_orders:
            if self._leverage != _pump_lev \
                    or self._half_spread != _pump_half:
                self._leverage = _pump_lev
                self._half_spread = _pump_half
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "book flipped "
                                         "mid-pump"})
                continue
            if self._authority_dissent():
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "forged authority "
                                         "on book"})
                continue
            # Duplicate ticket fills ONCE (size7b): the same
            # order copied in the queue is one reservation,
            # released exactly once — the copy is refused
            # named, never a second position on one margin.
            if type(ticket) is not int or ticket <= 0 \
                    or ticket in _filled_tickets:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "duplicate pending "
                                         "ticket"})
                continue
            _filled_tickets.add(ticket)
            _fill_snap = self._book_snapshot()
            _need = self.margin_for(
                o, getattr(req, "volume", None),
                _leverage=self._leverage)
            _free = self.account_state().free_margin
            # Fill pays the half spread too (size6b): margin
            # $0 at unlimited leverage filled into negative
            # equity on spread alone.  Junk half-spread =
            # unmeasurable = refused fill.
            _half = _fin(self._half_spread)
            _vol = _pos_fin(getattr(req, "volume", None))
            _spread = _half * _vol * OZ_PER_LOT \
                if _half is not None and _half >= 0 \
                and _vol is not None else None
            if not math.isfinite(_need) or not math.isfinite(_free) \
                    or _spread is None or _free <= 0 \
                    or self._book_snapshot() != _fill_snap \
                    or _headroom([_free, -_need, -_spread]) < 0:
                events.append({"kind": "fill_refused",
                               "ticket": ticket, "price": o,
                               "reason": "insufficient margin at fill"})
                continue
            self._fill(ticket, req, bar, idx, o, events)
            # on_fill is operator code (sizing16b): a
            # judge/vocab rebind never mints the next fill.
            _restore16(_snapshot)

        # 3. stop-out first, then the stepper, per open position
        for ticket in list(dict.keys(self._tracked)) \
                if isinstance(self._tracked, dict) else []:
            pos = self._tracked.get(ticket)
            if pos is None:
                continue
            so_price = self._stop_out_price(pos)
            if so_price is not None:
                d = _direction(getattr(pos, "direction", None))
                breached = d is not None and (
                    (d == 1 and l <= so_price)
                    or (d == -1 and h >= so_price))
                if breached:
                    raw = so_price
                    if (d == 1 and o < so_price) or \
                            (d == -1 and o > so_price):
                        raw = o  # gapped through: take the open
                    price = self._exit_price(raw, d)
                    self._close_volume(pos, None, price, "stop_out_blowup",
                                       idx, events)
                    # Negative balance protection: never below $0.
                    if self._balance < 0:
                        self._balance = 0.0
                    continue
            for ev in self._stepper.step(pos, bar, idx):
                if ticket not in self._tracked:
                    break
                self._price_event(pos, ev, bar, events)
        if self._callback_errors:
            errors, self._callback_errors = self._callback_errors, []
            raise errors[0]
        return events

    def _stop_out_price(self, pos) -> float | None:
        """Raw ACCOUNT stop-out price (modes8b).

        Stop-out is an equity event, not a per-position one:
        pricing each position against the FULL balance left
        two 0.01 longs live at -$8.20 equity on a $12 book,
        and liquidated a hedged long+short book (equity
        ~$11.80 at every price) to $0 on one wide bar.
        Equity(price) is linear in price over the whole
        book — balance + sum of leg P&L at the exit half
        spread — so the $0 crossing is one price for every
        leg; closing a leg there preserves the crossing for
        the rest.  A net-flat book has constant equity: it
        stops out only if that constant is already <= $0.
        """
        vol = _pos_fin(getattr(pos, "volume", None))
        entry = _pos_fin(getattr(pos, "entry_price", None))
        d = _direction(getattr(pos, "direction", None))
        balance = _fin(self._balance)
        half = _fin(self._half_spread)
        if vol is None or entry is None or entry > 1e7 \
                or d is None or balance is None \
                or abs(balance) > 1e12 or half is None or half < 0:
            return None
        legs = []
        tracked = list(dict.values(self._tracked)) \
            if isinstance(self._tracked, dict) else []
        _seen_leg_ids: set[int] = set()
        for leg in tracked:
            if id(leg) in _seen_leg_ids:
                continue
            _seen_leg_ids.add(id(leg))
            _d = _direction(getattr(leg, "direction", None))
            _entry = _pos_fin(getattr(leg, "entry_price", None))
            _vol = _pos_fin(getattr(leg, "volume", None))
            _orig = _pos_fin(getattr(leg, "orig_volume", None))
            if _d is None or _entry is None or _entry > 1e7 \
                    or _vol is None:
                continue    # junk leg: unmeasurable, never a veto
            _vol = min(_vol, _orig if _orig is not None
                       else 100.0, 100.0)
            legs.append((_d, _entry, _vol * OZ_PER_LOT))
        if not legs:
            _orig = _pos_fin(getattr(pos, "orig_volume", None))
            _vol = min(vol, _orig if _orig is not None
                       else 100.0, 100.0)
            legs = [(d, entry, _vol * OZ_PER_LOT)]
        net_oz = sum(_d * _oz for _d, _e, _oz in legs)
        # equity(p) = const + net_oz * p
        const = balance - sum(_d * _e * _oz
                              for _d, _e, _oz in legs) \
            - half * sum(_oz for _d, _e, _oz in legs)
        if abs(net_oz) < 1e-12:
            # Hedged flat: equity does not move with price.
            return entry if const <= 0 else None
        raw = float(-const / net_oz)
        if not math.isfinite(raw):
            return None
        # A balance already at/below the exit spread puts the
        # crossing beyond the weighted entry — clamp there,
        # never fabricate a profit stop-out price (exec6c).
        weighted = sum(_d * _e * _oz
                       for _d, _e, _oz in legs) / net_oz
        return min(raw, weighted) if net_oz > 0 \
            else max(raw, weighted)
