"""Mode configurations: one market read, three execution modes.

Every mode runs the SAME MarketReader, the SAME FeatureEngine and the
SAME detector (Phase-2 flags + Combo A families).  A mode changes only:

- the bar timeframe (which also rescales every bar-count parameter of
  the reader/features — 48 bars of AMD base is 48h on H1, 12h on M15,
  4h on M5; that rescaling is inherent to "same read, faster clock"
  and is documented, not hidden);
- the entry filters (killzones, setup kinds, displacement strength);
- the exit style and horizon;
- nothing about costs: $0.45/oz round trip in every mode, so the
  cost-as-R damage at small timeframes is visible, not assumed away.

Each mode's harness run is independent: its own data frame, its own
reader pass, its own detector instance.  No state is shared between
modes.
"""
from __future__ import annotations

import base64 as _b64
import codecs as _codecs
import math
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from ..backtest.ablation import P2_FLAGS
from ..backtest.validation import COMBO_A
from ..golden.detector import PLAYBOOKS, DetectorConfig

#: Score a signal needs to be traded, in every mode (the Combo A book
#: was built at this gate).
GOLDEN_THRESHOLD = 60.0

_SMALL_CAPS = str.maketrans({
    "ᴀ": "a", "ʙ": "b", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e", "ꜰ": "f",
    "ɢ": "g", "ʜ": "h", "ɪ": "i", "ᴊ": "j", "ᴋ": "k", "ʟ": "l",
    "ᴍ": "m", "ɴ": "n", "ᴏ": "o", "ᴘ": "p", "ʀ": "r", "ꜱ": "s",
    "ᴛ": "t", "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ʏ": "y", "ᴢ": "z"})


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u04bb": "h", "\u03bf": "o", "\u03b1": "a",
    "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    # Armenian / Cherokee / Canadian / IPA twins (feed13b).
    "\u0561": "a", "\u0562": "b", "\u0581": "c", "\u0564": "d",
    "\u0565": "e", "\u0563": "g", "\u0570": "h", "\u056b": "i",
    "\u056f": "k", "\u056c": "l", "\u0574": "m", "\u0576": "n",
    "\u0585": "o", "\u057a": "p", "\u0580": "r", "\u057d": "s",
    "\u057f": "t", "\u0578": "u", "\u057e": "v", "\u056d": "x",
    "\u0575": "y", "\u0566": "z",
    "\u13aa": "a", "\u13cf": "b", "\u13df": "c", "\u13a0": "d",
    "\u13a1": "e", "\u13ac": "e", "\u13bb": "h", "\u13a5": "i", "\u13e6": "k",
    "\u13de": "l", "\u13b7": "m", "\u13c1": "n", "\u13be": "o",
    "\u13e2": "p", "\u13d2": "r", "\u13cd": "s", "\u13d6": "t",
    "\u13a4": "u", "\u13a9": "y",
    "\u140a": "a", "\u1401": "e", "\u1403": "i", "\u1405": "o",
    "\u0251": "a", "\u025b": "e", "\u0259": "e", "\u026a": "i",
    "\u0131": "i", "\u0254": "o", "\u00f8": "o", "\u0275": "o",
    "\u028a": "u", "\u0283": "s", "\u0292": "z", "\u0261": "g",
    "\u0142": "l", "\u014b": "n", "\u028b": "v", "\u028c": "v"})

def _fold_secret_text(text: str) -> str:
    """NFKD + small-caps/confusable fold, invisible dress
    stripped: fullwidth/small-caps/accented/Armenian/Cherokee/
    Canadian/IPA secret words and tag/bidi/zero-width splits
    are the same assignment (feed11b, feed13b)."""
    # Invisible tag chars encode ASCII invisibly: decode
    # them, never strip the letter they carry (feed13b).
    # A repr-escaped invisible (\\u200b in an error message)
    # is the same split dress.
    text = re.sub(r"\\u([0-9a-fA-F]{4})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"\\U([0-9a-fA-F]{8})",
                  lambda m: chr(int(m.group(1), 16))
                  if int(m.group(1), 16) < 0x110000
                  else m.group(0), text)
    text = "".join(chr(ord(c) - 0xE0000)
                   if 0xE0020 <= ord(c) <= 0xE007E else c
                   for c in text)
    folded = unicodedata.normalize("NFKD", text)
    folded = "".join(c for c in folded
                     if unicodedata.category(c)
                     not in ("Cf", "Cc", "Cs", "Mn", "Me")
                     and not unicodedata.combining(c))
    folded = folded.translate(_SMALL_CAPS).translate(_CONFUSABLES)
    folded = "".join(c.casefold() if ord(c) > 127 else c
                     for c in folded)
    return folded.translate(_CONFUSABLES)


_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|pwd|api[_-]?key|"
    r"private[_-]?key|credential|authorization|bearer|basic|"
    r"digest|cookie|session|jwt|private|seed[ _-]?phrase|"
    r"mnemonic|pin|otp|passcode|passphrase|"
    r"gbxra|frperg|cnffjbeq|cnffpqr|"
    r"t[_.\- ]o[_.\- ]k[_.\- ]e[_.\- ]n)"
    r"\s*(?:[:=]|is)\s*\S+"
    # Compound secret keys (feed12b): refresh_token=/secret_key=/
    # session_id=/auth_code= leaked beside the bare-word pattern,
    # whose \b never fires after an underscore.  Honest compounds
    # (token_count=, session_open=/session_bars=, pin_bar=) carry
    # no secret suffix and survive verbatim.
    r"|\b(?!(?:fencing_token|currency_code)\s*[:=])"
    r"([A-Za-z][A-Za-z0-9]*(?:[_-](?:token|secret|key|code|"
    r"id|auth|credential|password|passwd))+)"
    r"\s*(?:[:=]|is)\s*\S+")
_SECRET_SHAPE_RE = re.compile(
    r"\b(?:sk|ghp|gho|ghu|ghs|ghr|xox[baprs])[-_]"
    r"[A-Za-z0-9_\-]{8,}|\bgithub_pat_[A-Za-z0-9_]{8,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
    r"\.[A-Za-z0-9_\-]{4,}"
    r"|\b\d{6,}:[A-Za-z0-9_\-]{20,}"
    r"|\bhf_[A-Za-z0-9]{20,}|\bglpat-[A-Za-z0-9_\-]{8,}"
    r"|\bnpm_[A-Za-z0-9]{20,}|\bAIza[A-Za-z0-9_\-]{20,}"
    r"|(://[^/\s:@]+:)[^/\s@]+(@)")


def _encoded_secret_blobs(text: str) -> str:
    """A base64/base32/hex/rot13 blob decoding to a secret
    assignment is that assignment in encoded dress (feed13b);
    an honest encoded measurement (token_count=42) survives."""
    def _judge(token):
        cands = []
        if re.fullmatch(r"[0-9a-fA-F]{16,}", token) \
                and len(token) % 2 == 0:
            try:
                cands.append(bytes.fromhex(token).decode())
            except (ValueError, UnicodeDecodeError):
                pass
        for decoder in (_b64.b64decode, _b64.b32decode):
            try:
                raw = token.upper() if decoder is _b64.b32decode \
                    else token
                pad = (-len(raw) % (8 if decoder is _b64.b32decode
                                     else 4))
                cands.append(decoder(raw + "=" * pad).decode())
            except Exception:  # noqa: BLE001, S110 - not this dress
                pass
        return any(_SECRET_ASSIGN_RE.search(
            _fold_secret_text(c)) for c in cands)
    return re.sub(r"[A-Za-z0-9+/=_-]{16,}",
                  lambda m: "<redacted>" if _judge(m.group(0))
                  else m.group(0), text)


def _safe_repr(v) -> str:
    """Bounded, redacted repr for refusal messages: a forged
    field carrying 'token=...' or 100k chars must not leak or
    flood through the error that refused it (modes7a)."""
    try:
        text = repr(v)
    except Exception:  # noqa: BLE001 - refusal path
        text = f"<{type(v).__name__}>"
    text = _encoded_secret_blobs(_fold_secret_text(text))
    text = _SECRET_ASSIGN_RE.sub(
        lambda m: (m.group(1) or m.group(2)) + "=<redacted>", text)
    text = _SECRET_SHAPE_RE.sub(
        lambda m: (m.group(1) + "<redacted>" + m.group(2)
                   if m.lastindex else "<redacted>"), text)
    return text if len(text) <= 80 else text[:77] + "..."


_AUTHORITY_WORDS = (
    "live", "demo", "paper", "prod", "production", "real",
    "mainnet", "testnet", "shadow", "sim", "simulated",
    "simulation", "simulator", "sandbox", "virtual", "mock",
    "ghost", "phantom", "funded", "realtime", "actual",
    "genuine", "cash", "money", "practice", "emulator",
    "broker", "exchange", "prop", "challenge", "dryrun",
    "forwardtest", "playmoney", "fakemoney", "propfirm")
_AUTHORITY_SUFFIX = (
    "trading", "trade", "mode", "money", "account", "only",
    "feed", "desk", "book", "exec", "execution", "data",
    "stream", "signals", "signal", "market", "tape", "prices",
    "quotes", "engine", "bot", "system", "alerts", "cash",
    "funds", "ed", "ing", "x", "go", "gold", "pro", "plus",
    "max", "ultra", "prime", "elite", "vip")
_AUTHORITY_PREFIX = ("x", "go", "my", "the", "its",
                     "hyper", "super", "ultra", "mega")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t"})


def _authority_claim(p: str) -> bool:
    # Compound/plural/reversed/doubled dress is the same claim
    # (modes10b): livetrading, lives, evil, liive.  lively/alive/
    # paperless/democracy stay honest: no authority word + known
    # suffix.
    forms = {p, re.sub(r"(.)\1+", r"\1", p)}
    forms |= {f[:-1] for f in list(forms) if f.endswith("s")}
    forms |= {f[::-1] for f in list(forms)}
    return any(
        f in _AUTHORITY_WORDS
        or any(f == a + suf for a in _AUTHORITY_WORDS
               for suf in _AUTHORITY_SUFFIX)
        or any(f == pre + a for a in _AUTHORITY_WORDS
               for pre in _AUTHORITY_PREFIX)
        for f in forms)


def _authority_name(v) -> bool:
    """A mode identity claiming an authority tier: live/demo/
    paper and their shadow/sim/funded/realtime synonyms, in
    component, compound, or underscore-split spelling
    (l_i_v_e, s_h_a_d_o_w_trading).  There is no shadow tier:
    everything is live demo, and a backtest mode dressed as one
    of these tiers fabricates authority evidence (feed11b)."""
    if not isinstance(v, str):
        return True
    # Homoglyph/accented/invisible dress folds to the claim
    # (feed13b): Armenian/Cherokee/Canadian/IPA twins, tag and
    # bidi splits, and plain LIVE case dress are one identity.
    raw_text = str.__str__(v)
    text = _fold_secret_text(raw_text).casefold()
    parts = [p.rstrip("0123456789").translate(_LEET)
             for p in text.split("_")]
    squashed = text.replace("_", "").rstrip(
        "0123456789").translate(_LEET)
    if any(_authority_claim(p) for p in parts) \
            or _authority_claim(squashed):
        return True
    # Encoded dress (feed13b): rot13/atbash/base64/base32/hex
    # of live/demo/paper/... is the same tier claim, whole or
    # per underscore part (yvir_genqvat).  Candidates resolve
    # only against the authority vocabulary, so honest names
    # and registry names survive.
    _raw_parts = raw_text.split("_")
    for cand in dict.fromkeys(
            _raw_parts + [raw_text.replace("_", "")] + parts
            + [squashed]):
        if not cand or not all(
                c.isalnum() or c in "_+/=" for c in cand):
            continue
        decoded = []
        if cand.replace("_", "").isalpha():
            decoded.append(_codecs.decode(cand, "rot_13"))
            decoded.append(cand.translate(str.maketrans(
                "abcdefghijklmnopqrstuvwxyz",
                "zyxwvutsrqponmlkjihgfedcba")))
        raw = cand.replace("_", "")
        if re.fullmatch(r"[0-9a-f]{4,}", raw) and len(raw) % 2 == 0:
            try:
                decoded.append(bytes.fromhex(raw).decode("ascii"))
            except (ValueError, UnicodeDecodeError):
                pass
        for decoder, blob in ((_b64.b64decode, cand),
                              (_b64.b32decode, cand.upper())):
            try:
                pad = (-len(blob) % (8 if decoder is _b64.b32decode
                                     else 4))
                text_d = decoder(blob + "=" * pad).decode("ascii")
            except Exception:  # noqa: BLE001, S112 - not this dress
                continue
            if text_d.replace("_", "").isalpha():
                decoded.append(text_d)
        for hit in decoded:
            hit = _fold_secret_text(hit)
            if _authority_claim(hit) or any(
                    _authority_claim(p) for p in hit.split("_")):
                return True
    return False


def _cap_below(threshold: float) -> float:
    if threshold <= 1.0:
        return threshold / 2.0
    cap = threshold - 1.0
    return cap if cap < threshold else math.nextafter(threshold, 0.0)


_JUNK_CAP = object()


def _valid_cap(v, threshold: float):
    """Plain cap inside [1e-9, threshold), None for no-cap, or
    the _JUNK_CAP sentinel for junk: a duck route table
    returning NaN/999/'59'/-5 un-muted, over-muted or crashed
    the detector at cap time (feed12b).  Stored numeric value
    only, exact Decimal/Fraction/numpy dress honest."""
    if v is None:
        return None
    if isinstance(v, bool):
        return _JUNK_CAP
    try:
        if isinstance(v, float):
            f = float.__float__(v)
        elif isinstance(v, int):
            f = float(int.__int__(v))
        elif type(v) in (Decimal, Fraction):
            if type(v) is Decimal and not v.is_finite():
                return _JUNK_CAP
            f = float(v)
        elif type(v).__module__ == "numpy" and type(v).__name__ in (
                "float16", "float32", "float64", "longdouble",
                "int8", "int16", "int32", "int64",
                "uint8", "uint16", "uint32", "uint64"):
            f = float(v)
        else:
            return _JUNK_CAP
    except (OverflowError, ValueError):
        return _JUNK_CAP
    return f if math.isfinite(f) and 1e-9 <= f < threshold \
        else _JUNK_CAP


@dataclass(frozen=True)
class ModeConfig:
    name: str
    interval: str                 # yfinance interval: "1h" | "15m" | "5m"
    period: str                   # yfinance period: "2y" | "60d"
    threshold: float = GOLDEN_THRESHOLD
    killzone_only: bool = False
    allowed_kinds: frozenset | None = None  # None = every setup kind
    min_displacement: float = 0.0  # min |disp_3| (ATR bodies) in trade dir
    exit_style: str = "swing_v2"   # "swing_v2" | "nearest_pool"
    horizon: int = 72              # max hold, bars of the mode timeframe
    stop_buffer_atr: float = 0.25  # for the nearest_pool simulator
    cost_per_oz: float = 0.45      # round trip, same as swing — on purpose

    def __post_init__(self):
        # Degenerate config is refused loudly at construction, never
        # silently re-shaped: a NaN min_displacement used to switch
        # the displacement filter OFF (nan > 0 is False), a string
        # allowed_kinds substring-matched setup kinds ("cont" passed
        # "continuation"), killzone_only="false" read truthy, a
        # negative cost added R to every trade, junk exit_style fell
        # into the scalp simulator in the runner.
        for name in ("name", "interval", "period"):
            raw_v = getattr(self, name)
            # Stored text, not a lying str subclass's
            # strip/lower/__eq__ (config5a).
            v = str.__str__(raw_v) if isinstance(raw_v, str) \
                else raw_v
            object.__setattr__(self, name, v)
            # Padded tokens are refused, never stripped into a
            # different mode: interval=" 1h " used to miss the
            # runner's == "1h" swing branch and silently run the
            # intraday path; a newline name injects report lines.
            # Vocabulary is exact: a respelled interval ("1H",
            # "15M", "0m") reroutes the mode to a different data
            # path, a respelled period ("60D", "0d") fetches a
            # different window, and a homoglyph/uppercase name
            # ("sw\u0456ng", "SWING") is a second identity for
            # one mode in reports/JSON (modes6a).
            # Bounded vocab: a 100k-char name flooded reports,
            # interval="999999h" / period="999999y" fetched a
            # nonsense window reading as configured (config6a).
            _vocab = {"name": r"[a-z][a-z0-9_]{0,63}",
                      "interval": r"[1-9][0-9]{0,3}(?:m|h|d)",
                      "period": r"(?:[1-9][0-9]{0,3}(?:d|mo|y)"
                                r"|ytd|max)"}
            if not isinstance(v, str) or not v.strip() \
                    or v != v.strip() \
                    or any(not ch.isprintable() for ch in v) \
                    or not re.fullmatch(_vocab[name], v):
                raise ValueError(f"ModeConfig.{name} must be a "
                                 f"non-empty unpadded str, got "
                                 f"{_safe_repr(v)}")
            if name == "name" and _authority_name(v):
                # Authority vocabulary is not a mode identity
                # (modes9c, feed11b synonyms/split spelling).
                raise ValueError(
                    "ModeConfig.name must not claim an "
                    f"authority mode, got {_safe_repr(v)}")
        # Interval/period coherence: a bar longer than the whole
        # fetch window (999d bars in a 1d period) can never yield
        # a mode sample while reading as configured (modes10b).
        _iv = re.fullmatch(r"([1-9][0-9]*)(m|h|d)", self.interval)
        _per = re.fullmatch(r"([1-9][0-9]*)(d|mo|y)", self.period)
        if _iv is not None:
            _iv_min = int(_iv.group(1)) * {"m": 1, "h": 60,
                                           "d": 1440}[_iv.group(2)]
            if _iv_min > 31 * 24 * 60:
                # Beyond the data layer's forming-bar/spacing
                # boundary (31d) no honest sample exists, even
                # under an open max/ytd period (feed11b).
                raise ValueError(
                    "ModeConfig.interval beyond any honest "
                    f"sample boundary, got "
                    f"{_safe_repr(self.interval)}")
        if _iv is not None and _per is not None:
            _per_min = int(_per.group(1)) * {
                "d": 1440, "mo": 30 * 1440,
                "y": 365 * 1440}[_per.group(2)]
            if _iv_min >= _per_min:
                raise ValueError(
                    "ModeConfig.interval must be shorter than "
                    f"period, got {_safe_repr(self.interval)} / "
                    f"{_safe_repr(self.period)}")
        # Snapshot each field once: a flipping property must
        # not validate one value and store another (modes7a).
        _exit_raw = self.exit_style
        _exit = str.__str__(_exit_raw) if isinstance(
            _exit_raw, str) else _exit_raw
        object.__setattr__(self, "exit_style", _exit)
        if _exit not in ("swing_v2", "nearest_pool"):
            raise ValueError(f"ModeConfig.exit_style unknown: "
                             f"{_safe_repr(_exit_raw)}")
        _killzone = self.killzone_only
        if not isinstance(_killzone, bool):
            # 1 / "true" used to coerce to False, silently turning
            # the killzone filter OFF — refuse, never re-shape.
            raise ValueError(  # noqa: TRY004 - config refusal shape
                f"ModeConfig.killzone_only must be bool, "
                f"got {_safe_repr(_killzone)}")
        kinds = self.allowed_kinds
        if isinstance(kinds, str):
            kinds = frozenset({str.__str__(kinds)})
        elif kinds is not None:
            # Junk entries are refused, never silently dropped:
            # [123, "continuation"] used to reshape into a clean
            # filter, b"continuation" into block-everything, and a
            # dict into its keys.  An empty set blocks every kind
            # while reading as a configured mode — degenerate.
            if isinstance(kinds, (bytes, bytearray, dict)) \
                    or not isinstance(kinds, (set, frozenset, list,
                                              tuple)):
                raise ValueError(  # noqa: TRY004 - refusal shape
                    "ModeConfig.allowed_kinds must be "
                                 "None, a kind, or a collection of kinds")
            # Stored entries of a lying list/set subclass,
            # plain-texted (config5a).
            if isinstance(kinds, list):
                kinds = list.copy(kinds)
            elif isinstance(kinds, tuple):
                kinds = tuple.__getitem__(kinds, slice(None))
            elif isinstance(kinds, frozenset):
                kinds = frozenset.copy(kinds)
            elif isinstance(kinds, set):
                kinds = set.copy(kinds)
            try:
                kinds = frozenset(
                    str.__str__(k) if isinstance(k, str) else k
                    for k in kinds)
            except TypeError:
                raise ValueError("ModeConfig.allowed_kinds entries "
                                 "must be kind names")
        if kinds is not None and (not kinds or len(kinds) > 256
                or any(not isinstance(k, str)
                       or k not in ("continuation",
                                    "sweep_reversal")
                       for k in kinds)):
            # Detector vocabulary only: a typo kind blocks every
            # signal while reading as a configured filter, the
            # empty set in typo dress (modes10b).
            raise ValueError("ModeConfig.allowed_kinds entries must "
                             f"be non-empty kind names, got "
                             f"{_safe_repr(kinds)}")
        object.__setattr__(self, "allowed_kinds", kinds)
        _horizon_raw = self.horizon
        _horizon = int.__int__(_horizon_raw) if isinstance(
            _horizon_raw, int) and not isinstance(
                _horizon_raw, bool) else None
        if _horizon is None or not 1 <= _horizon <= 1_000_000:
            raise ValueError(f"ModeConfig.horizon must be int >= 1, "
                             f"got {_safe_repr(_horizon_raw)}")
        object.__setattr__(self, "horizon", _horizon)
        # Upper bounds too: scores cap at 100 in the detector, so
        # threshold=1e308 is a no-trade mode reading as configured;
        # a 1e308 cost/displacement/buffer likewise (modes6a).
        # Threshold floor 1.0: a denormal/0.001 threshold
        # passed the old >0 check and traded every emitted
        # signal (scores are 0-100, emit floor 35).
        for name, lo, strict, hi in (("threshold", 1.0, False, 100.0),
                                     ("min_displacement", 0.0, False,
                                      100.0),
                                     ("stop_buffer_atr", 0.0, False,
                                      100.0),
                                     ("cost_per_oz", 0.0, False,
                                      10_000.0)):
            v = getattr(self, name)
            # threshold <= 0 trades every scanned signal: refused.
            # A huge int (10**400) is degenerate too — math.isfinite
            # raised OverflowError on it instead of refusing.
            # Stored numeric value, plain float stored back:
            # a lying float subclass's __le__/__float__ must
            # not pass a zero threshold / negative cost.
            if isinstance(v, bool) or not isinstance(
                    v, (int, float)):
                raise ValueError(  # noqa: TRY004 - config refusal shape
                    f"ModeConfig.{name} degenerate: "
                    f"{_safe_repr(v)}")
            try:
                plain = float.__float__(v) if isinstance(
                    v, float) else float(int.__int__(v))
            except OverflowError:
                plain = math.inf
            # Epsilon floor: a denormal cost/displacement/buffer
            # is zero in every measured/rendered sense while
            # reading as configured (modes7a); exact 0 is honest.
            if not math.isfinite(plain) or plain > hi or (
                    plain <= lo if strict else plain < lo) or (
                    name != "threshold" and 0.0 < plain < 1e-9):
                raise ValueError(f"ModeConfig.{name} degenerate: "
                                 f"{_safe_repr(v)}")
            object.__setattr__(self, name, plain)

    def __setstate__(self, state):
        # Pickle/copy bypass the frozen gate + __post_init__:
        # a forged NaN-threshold mode revived silently.
        # Rebuild through the constructor; junk refuses
        # (config6a).
        if not isinstance(state, dict):
            raise ValueError(  # noqa: TRY004 - refusal shape
                "ModeConfig state must be a dict")
        fields = ("name", "interval", "period", "threshold",
                  "killzone_only", "allowed_kinds",
                  "min_displacement", "exit_style", "horizon",
                  "stop_buffer_atr", "cost_per_oz")
        if set(state) != set(fields):
            raise ValueError(
                f"ModeConfig state fields degenerate: "
                f"{sorted(map(str, state))[:12]}")
        rebuilt = ModeConfig(**{k: state[k] for k in fields})
        for key in fields:
            object.__setattr__(self, key, getattr(rebuilt, key))

    def validated(self) -> ModeConfig:
        """Rebuild from stored fields: a forged field
        (object.__setattr__ past the frozen gate — NaN threshold,
        respelled interval) is refused at the seam that uses it,
        never carried into a run (modes6a)."""
        return ModeConfig(
            name=self.name, interval=self.interval, period=self.period,
            threshold=self.threshold, killzone_only=self.killzone_only,
            allowed_kinds=self.allowed_kinds,
            min_displacement=self.min_displacement,
            exit_style=self.exit_style, horizon=self.horizon,
            stop_buffer_atr=self.stop_buffer_atr,
            cost_per_oz=self.cost_per_oz)

    def detector_config(self, route_table: object = None) -> DetectorConfig:
        """The one detector every mode shares (Combo A + Phase-2
        flags), optionally carrying a Phase-5 route table."""
        mode = self.validated()
        try:
            cap_for = getattr(route_table, "cap_for", None)
        except Exception:  # noqa: BLE001 - junk seam, fail closed
            cap_for = None
        if route_table is not None and not callable(cap_for):
            # A junk route table used to ride into the detector and
            # crash (or worse, be ignored) at cap time, far from
            # the seam that accepted it.
            raise ValueError("route_table must be None or carry a "
                             f"callable cap_for, got "
                             f"{_safe_repr(route_table)}")
        if route_table is not None:
            # Snapshot the gate decision itself (feed13b): the
            # callable is read once, then every canonical
            # (phase, playbook) cap is probed and frozen.  A
            # cap callable or muted descriptor flipping AFTER
            # the probe (59 during the gate, None at detector
            # time) cannot un-mute the measured cell, and a
            # junk cap (NaN/999/'59') caps below the gate.
            # The shim, not the caller's table, rides.
            captured = cap_for
            threshold = mode.threshold
            _phases = ("accumulation", "distribution",
                       "consolidation", "manipulation",
                       "expansion_up", "expansion_down",
                       "trend_up", "trend_down", "unknown")
            _group = {"expansion_up": "expansion",
                      "expansion_down": "expansion",
                      "trend_up": "trend", "trend_down": "trend"}
            snapshot = {}
            group_caps = {}
            for phase in _phases:
                for pb in PLAYBOOKS:
                    try:
                        cap = _valid_cap(captured(phase, pb),
                                         threshold)
                    except Exception:  # noqa: BLE001 - fail closed
                        cap = _JUNK_CAP
                    cap = _cap_below(threshold) \
                        if cap is _JUNK_CAP else cap
                    snapshot[(phase, pb)] = cap
                    gkey = (_group.get(phase, phase), pb)
                    prev = group_caps.get(gkey)
                    if cap is not None and (prev is None
                                            or cap < prev):
                        group_caps[gkey] = cap
                    elif gkey not in group_caps:
                        group_caps[gkey] = None

            class _RouteShim:
                __slots__ = ()

                def cap_for(self, phase_raw, playbook):
                    phase = str.__str__(phase_raw) \
                        if isinstance(phase_raw, str) else phase_raw
                    pb = str.__str__(playbook) \
                        if isinstance(playbook, str) else playbook
                    if (phase, pb) in snapshot:
                        return snapshot[(phase, pb)]
                    gkey = (_group.get(phase, phase), pb)
                    if gkey in group_caps:
                        return group_caps[gkey]
                    try:
                        cap = _valid_cap(
                            captured(phase_raw, playbook), threshold)
                    except Exception:  # noqa: BLE001 - fail closed
                        return _cap_below(threshold)
                    return _cap_below(threshold) \
                        if cap is _JUNK_CAP else cap

            route_table = _RouteShim()
        return DetectorConfig(
            emit_floor=35.0, golden_threshold=mode.threshold,
            feature_families=COMBO_A, route_table=route_table,
            **P2_FLAGS)


#: Swing — the system as validated in Phase 3.5: H1 signals, v2 swing
#: exits (buffered structural stop, partial at first pool, trail),
#: 72-bar (~3 day) horizon.
SWING = ModeConfig(
    name="swing", interval="1h", period="2y",
    exit_style="swing_v2", horizon=72)

#: Scalp — M15 through the same read.  Entries only inside the
#: London/NY killzones (the hours where M15 gold actually moves);
#: target is the nearest mapped liquidity pool, max hold 8 bars (2h).
SCALP = ModeConfig(
    name="scalp", interval="15m", period="60d",
    killzone_only=True, exit_style="nearest_pool", horizon=8)

#: Fast scalp — M5, momentum continuation ONLY: trend-aligned
#: displacement follow-through (no sweep reversals, no counter-trend —
#: the daily veto is already in the shared detector).  Requires a
#: displacement-strength bar in the trade direction (|disp_3| >= 1.0
#: ATR), killzones only, max hold 6 bars (30 min).
FAST_SCALP = ModeConfig(
    name="fast_scalp", interval="5m", period="60d",
    killzone_only=True, allowed_kinds=frozenset({"continuation"}),
    min_displacement=1.0, exit_style="nearest_pool", horizon=6)

MODES = (SWING, SCALP, FAST_SCALP)
