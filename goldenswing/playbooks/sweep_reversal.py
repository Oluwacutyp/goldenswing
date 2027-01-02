"""SweepReversalPlaybook — the anchor core (Phase 9).

The Phase-2 detector, unchanged: sweep -> displacement + CHoCH/BOS
confirmation, daily-bias veto, scored with Combo A + AOC families.
This playbook IS the live book; its machinery is byte-identical to
the validated anchor (+28.92%, 199 trades, PF 1.25) — score 60,
detector gates and hunting ground are FROZEN (see below).

Exits are the shared S1 Nina ladder, opted into via
``simulate_signal_v2`` (``ExitConfig(nina_ladder=True)``): TP1 at the
first pool/structure, TP2 at the next structure, TP3 an open runner,
with the 1.50R floor re-measured on the actual fill (the hot-scalp
conservative fallback, NOT a Nina number).  The ladder is opt-in per
playbook — v2's default (partial+trail) is unchanged for every other
caller.  ROSTER audit §1 / Group C lane.

Re-validation on the recorded window (GC=F H1, 11,426 bars,
2024-10-11 → 2026-10-09; same signal set, same config, same code):
control (v2 partial+trail) 260 trades, PF 1.20, +31.40% — ladder 255
trades, PF 1.10, +13.21% (H1 PF 0.99 / −2.07% vs control PF 1.10 /
+6.87%; H2 PF 1.23 / +15.60% vs PF 1.30 / +22.94%).  The ladder
UNDERPERFORMS the control here: the floor refuses the setup's best
bucket (first pool tight / no pool ahead: +12.1R at PF 1.41 under the
control) — for a trail-based exit the first pool is not the trade.
Adoption is NOT decided by this lane; see the lane record
(gs-roster-verify/prove/trendline-sweep/RECORD.md).
"""
from __future__ import annotations

import base64
import binascii
import codecs
import functools
import html
import math
import re
import unicodedata
import urllib.parse
from types import SimpleNamespace

from ..backtest.harness import ExitConfig, simulate_signal_v2
from ..backtest.validation import COMBO_A
from ..contextmap import HuntingGround
from ..golden.detector import DetectorConfig, GoldenSwingDetector
from .base import Candidate, EngineContext, Playbook
from .live_band import kind_ok, live_band_ok
from .live_band import secret_text as _secret_text_floor
from .signal_sanity import (
    bar_index,
    context_of,
    direction_of,
    fin,
    fin_pos,
    instrument_ok,
    normalize_key,
    secret_shaped,
    signal_sane,
    snapshot_signal,
)

# ------------------------------------------------ round12 vocabulary
#: Plain-English credential vocabulary (round12): seed /
#: recovery / backup / verification / security / auth / login /
#: one-time codes, pass phrases, plurals, compounds and the
#: same words in reversed order are the credential they name.
#: A label needs a value: assignment dress, a digit-bearing
#: token, or (phrase labels) plain value words that are not
#: honest prose connectives — "pin bar", "seed of the move"
#: and "recovery toward value" stay honest.
_R12_STOP = frozenset({
    "of", "the", "was", "is", "at", "in", "on", "to", "a", "an",
    "toward", "towards", "below", "above", "level", "bar",
    "close", "open", "zone", "value", "area", "high", "low",
    "frame", "alignment", "through", "inside", "outside",
    "structure", "intact", "held", "swept", "reclaimed",
    "rejection", "session", "move", "setup", "and", "or",
    "for", "with", "from", "into", "back", "are", "were"})
_R12_PHRASE_LABEL = (
    r"(?:seed[\s_-]?phrases?|recovery[\s_-]?phrases?|"
    r"secret[\s_-]?phrases?|key[\s_-]?phrases?|"
    r"code[\s_-]?phrases?|pass[\s_-]?phrases?|passphrases?|"
    r"mnemonics?(?:[\s_-]?phrases?)?|private[\s_-]?seed|"
    r"wallet[\s_-]?seed|phrases?[\s_-]?(?:seed|pass|recovery)|"
    r"seeds?)")
_R12_CODE_LABEL = (
    r"(?:recovery|backup|verification|security|auth|login|"
    r"one[\s_-]?time|access|entry|two[\s_-]?factor|2fa|mfa|"
    r"authenticator)[\s_-]?codes?|"
    r"codes?[\s_-]?(?:pin|otp|recovery|backup|verification|"
    r"security|auth|login)|"
    r"pin[\s_-]?(?:codes?|numbers?)?|pins|"
    r"otp[\s_-]?(?:codes?|numbers?)?|otps|totp|"
    r"numbers?[\s_-]?(?:pin|otp)|recovery|"
    r"api[\s_-]?keys?|access[\s_-]?keys?|secret[\s_-]?keys?|"
    r"private[\s_-]?keys?|keys?[\s_-]?(?:api|private|access|"
    r"secret)|tokens?[\s_-]?(?:access|auth|api)|passwords?|"
    r"credentials?(?:\s+(?:are|is))?|"
    r"dees|nip|pto|yrevocer|esahpssap|nekot|drowssap|terces")
_R12_LABEL = rf"(?:{_R12_PHRASE_LABEL}|{_R12_CODE_LABEL})"
_R12_ASSIGN_RE = re.compile(
    rf"(?<![a-z0-9])[\"']?{_R12_LABEL}[\"']?\s*[:=]\s*"
    rf"[\"']?[^\s\"',}}]{{2,}}", re.IGNORECASE)
_R12_DIGIT_RE = re.compile(
    rf"(?<![a-z0-9]){_R12_LABEL}\s+"
    rf"(?=[^\s]*\d)[a-z0-9._~+/=-]{{4,}}", re.IGNORECASE)
_R12_PHRASE_RE = re.compile(
    rf"(?<![a-z0-9]){_R12_PHRASE_LABEL}[\s,]+"
    rf"([a-z]{{2,}})(?:[\s,]+([a-z]{{2,}}))?", re.IGNORECASE)
_R12_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{12,}")

#: Confusable dress beyond the core fold (round13): Cyrillic
#: te/ka/em/en/ve, Greek epsilon/eta/mu, Armenian, Coptic,
#: Cherokee, IPA/modifier/small-caps letters and invisible
#: fillers respell a credential or a fact key into a second,
#: ignored identity ("тoken", "apiкey", "directiⲟn",
#: "seed\u200bphrase").  Identity/secret detection only —
#: honest fact keys are ASCII and never ride this map.
_R13_CONFUSABLES = {
    # Cyrillic (shape, not sound)
    "а": "a", "б": "b", "в": "b", "г": "r", "д": "d",
    "е": "e", "ё": "e", "ж": "x", "з": "3", "и": "n",
    "й": "n", "к": "k", "л": "n", "м": "m", "н": "h",
    "о": "o", "п": "n", "р": "p", "с": "c", "т": "t",
    "у": "y", "ф": "o", "х": "x", "ц": "u", "ч": "4",
    "ш": "w", "щ": "w", "ъ": "b", "ы": "b", "ь": "b",
    "э": "e", "ю": "io", "я": "r", "і": "i", "ї": "i",
    "є": "e", "ґ": "r", "ѕ": "s", "ј": "j", "һ": "h",
    "ԁ": "d", "ԍ": "g", "ԝ": "w", "ԛ": "q",
    # Greek
    "α": "a", "β": "b", "γ": "y", "δ": "d", "ε": "e",
    "ζ": "z", "η": "n", "θ": "o", "ι": "i", "κ": "k",
    "λ": "l", "μ": "u", "ν": "v", "ξ": "x", "ο": "o",
    "π": "n", "ρ": "p", "σ": "o", "ς": "c", "τ": "t",
    "υ": "u", "φ": "o", "χ": "x", "ψ": "y", "ω": "w",
    # Armenian
    "ա": "a", "ե": "e", "ի": "i", "լ": "l", "մ": "m",
    "ն": "n", "ո": "n", "ռ": "r", "ս": "u", "վ": "v",
    "տ": "t", "ր": "r", "ց": "g", "ւ": "u", "փ": "p",
    "ք": "q", "օ": "o", "ֆ": "f",
    # Coptic
    "ⲁ": "a", "ⲃ": "b", "ⲅ": "r", "ⲇ": "d", "ⲉ": "e",
    "ⲍ": "z", "ⲏ": "h", "ⲑ": "o", "ⲓ": "i", "ⲕ": "k",
    "ⲗ": "l", "ⲙ": "m", "ⲛ": "n", "ⲟ": "o", "ⲡ": "n",
    "ⲣ": "p", "ⲥ": "c", "ⲧ": "t", "ⲩ": "y", "ⲫ": "o",
    "ⲭ": "x", "ⲯ": "y", "ⲱ": "w", "ϣ": "w", "ϥ": "f",
    "ϧ": "h", "ϩ": "h", "ϫ": "x", "ϭ": "c", "ϯ": "t",
    # Cherokee (shape)
    "Ꭰ": "d", "Ꭺ": "a", "Ꭼ": "e", "Ꮋ": "h", "Ꭵ": "i",
    "Ꭻ": "j", "Ꭷ": "k", "Ꮇ": "l", "Ꮎ": "n", "Ꮲ": "p",
    "Ꮐ": "r", "Ꮪ": "s", "Ꭲ": "t", "Ꮜ": "u", "Ꮩ": "v",
    "Ꮤ": "w", "Ᏻ": "y", "Ꮓ": "z", "Ꭱ": "r", "Ꭳ": "o",
    "Ꭴ": "u", "Ꭶ": "b", "Ꭸ": "r", "Ꭹ": "y", "Ꭽ": "h",
    "Ꭾ": "h", "Ꮀ": "h", "Ꮁ": "h", "Ꮃ": "w", "Ꮄ": "w",
    "Ꮅ": "f", "Ꮆ": "g", "Ꮈ": "q", "Ꮉ": "h", "Ꮊ": "h",
    "Ꮌ": "o", "Ꮍ": "a", "Ꮏ": "g", "Ꮑ": "z", "Ꮒ": "h",
    "Ꮔ": "e", "Ꮕ": "b", "Ꮖ": "y", "Ꮗ": "v", "Ꮘ": "r",
    "Ꮚ": "d", "Ꮛ": "b", "Ꮝ": "s", "Ꮞ": "4", "Ꮟ": "b",
    "Ꮠ": "h", "Ꮡ": "r", "Ꮣ": "v", "Ꮥ": "s", "Ꮦ": "s",
    "Ꮧ": "j", "Ꮨ": "c", "Ꮫ": "t", "Ꮬ": "g", "Ꮭ": "c",
    "Ꮮ": "r", "Ꮯ": "c", "Ꮰ": "g", "Ꮱ": "v", "Ꮳ": "g",
    "Ꮴ": "b", "Ꮵ": "k", "Ꮶ": "d", "Ꮷ": "c", "Ꮸ": "g",
    "Ꮹ": "g", "Ꮺ": "g", "Ꮻ": "o", "Ꮼ": "e", "Ꮽ": "m",
    "Ꮾ": "o", "Ꮿ": "b", "Ᏸ": "g", "Ᏹ": "r", "Ᏺ": "f",
    # IPA / modifier / small caps / latin extensions
    "ɑ": "a", "ɐ": "a", "ɒ": "a", "ə": "e", "ɘ": "e",
    "ɛ": "e", "ɜ": "e", "ɞ": "e", "ɡ": "g", "ɢ": "g",
    "ɣ": "y", "ɤ": "o", "ɥ": "y", "ɦ": "h", "ɨ": "i",
    "ɩ": "i", "ɪ": "i", "ɫ": "l", "ɬ": "l", "ɭ": "l",
    "ɯ": "u", "ɰ": "u", "ɱ": "m", "ɲ": "n", "ɳ": "n",
    "ɴ": "n", "ɵ": "o", "ɶ": "o", "ɷ": "o", "ɸ": "o",
    "ɹ": "r", "ɺ": "r", "ɻ": "r", "ɽ": "r", "ɾ": "r",
    "ʀ": "r", "ʁ": "r", "ʂ": "s", "ʃ": "s", "ʄ": "f",
    "ʅ": "l", "ʆ": "s", "ʇ": "t", "ʈ": "t", "ʉ": "u",
    "ʊ": "u", "ʋ": "v", "ʌ": "a", "ʍ": "w", "ʎ": "y",
    "ʏ": "y", "ʐ": "z", "ʑ": "z", "ʒ": "z", "ʗ": "c",
    "ʘ": "o", "ʙ": "b", "ʚ": "e", "ʛ": "g", "ʜ": "h",
    "ʝ": "j", "ʞ": "k", "ʟ": "l", "ʠ": "q", "ʤ": "d",
    "ʧ": "t", "ʨ": "t", "ʩ": "f", "ʪ": "s", "ʫ": "l",
    "ᵃ": "a", "ᵇ": "b", "ᶜ": "c", "ᵈ": "d", "ᵉ": "e",
    "ᶠ": "f", "ᵍ": "g", "ʰ": "h", "ⁱ": "i", "ʲ": "j",
    "ᵏ": "k", "ˡ": "l", "ᵐ": "m", "ⁿ": "n", "ᵒ": "o",
    "ᵖ": "p", "ʳ": "r", "ˢ": "s", "ᵗ": "t", "ᵘ": "u",
    "ᵛ": "v", "ʷ": "w", "ˣ": "x", "ʸ": "y", "ᶻ": "z",
    "ᵅ": "a", "ᵆ": "e", "ᵋ": "e", "ᵌ": "e", "ᵑ": "n",
    "ᵓ": "o", "ᵔ": "o", "ᵕ": "u", "ᵙ": "u", "ᵚ": "u",
    "ᵝ": "b", "ᵞ": "y", "ᵟ": "d", "ᵠ": "o", "ᵡ": "x",
    "ᵢ": "i", "ᵣ": "r", "ᵤ": "u", "ᵥ": "v", "ᵦ": "b",
    "ᵧ": "y", "ᵨ": "p", "ᵩ": "o", "ᵪ": "x",
    "ᴀ": "a", "ᴄ": "c", "ᴅ": "d", "ᴇ": "e",
    "ꜰ": "f", "ᴊ": "j", "ᴋ": "k", "ᴍ": "m", "ᴏ": "o",
    "ᴘ": "p", "ꞯ": "q", "ꜱ": "s", "ᴛ": "t",
    "ᴜ": "u", "ᴠ": "v", "ᴡ": "w", "ᴢ": "z",
    "ſ": "s", "ƒ": "f", "ɋ": "q", "ø": "o", "đ": "d",
    "ð": "d", "ł": "l", "ŋ": "n", "ŧ": "t", "ħ": "h",
    "ı": "i", "ɍ": "r", "ɖ": "d", "þ": "p", "æ": "ae",
    "œ": "oe",
    # Invisible fillers are respelling, never identity
    "\u00ad": "", "\u061c": "", "\u180e": "",
    "\u3164": "", "\uffa0": "", "\u2800": "",
    "\u115f": "", "\u1160": "", "\u17b4": "",
    "\u17b5": "", "\ufeff": "",
}
# Uppercase twins fold to the same shape.
_R13_CONFUSABLES.update({
    ch.upper(): latin
    for ch, latin in list(_R13_CONFUSABLES.items())
    if len(ch.upper()) == 1 and ch.upper() != ch})


@functools.lru_cache(maxsize=4096)
def _r13_fold(text: str) -> str:
    """Confusable/zero-width/bidi/combining dress folded to
    the plain text it dresses as (round13)."""
    if text.isascii():
        return text.casefold()
    folded = unicodedata.normalize("NFKC", text)
    folded = "".join(_R13_CONFUSABLES.get(ch, ch)
                     for ch in folded)
    folded = unicodedata.normalize("NFKD", folded.casefold())
    folded = "".join(
        _R13_CONFUSABLES.get(ch, ch) for ch in folded
        if unicodedata.category(ch)
        not in ("Mn", "Me", "Mc", "Cf", "Cc", "Cs")
        or ch in "\n\t")
    return folded


def _r13_norm_key(key) -> str | None:
    """Fact-key identity under the extended fold: the core
    normalize_key plus confusables it does not map, so a
    homoglyph twin is the exact key it dresses as."""
    if type(key) is not str:
        return normalize_key(key)
    core = normalize_key(key)
    folded = _r13_fold(key)
    leet = str.maketrans({"0": "o", "1": "i", "3": "e",
                          "4": "a", "5": "s", "7": "t",
                          "@": "a", "$": "s"})
    ext = "".join(ch for ch in folded.translate(leet)
                  if ch.isalnum())
    if ext and ext.isascii():
        return ext
    return core


def _r12_decoded(text: str):
    if type(text) is str:
        return list(_r12_decoded_cached(text))
    return _r12_decoded_inner(text)


@functools.lru_cache(maxsize=4096)
def _r12_decoded_cached(text: str):
    return tuple(_r12_decoded_inner(text))


def _r12_decoded_inner(text: str):
    """One decoding layer: percent/entity/rot13 dress and
    canonical base64/hex blobs (round12 triple encoding is
    judged by recursing this, bounded)."""
    out = []
    for cand in (urllib.parse.unquote(text), html.unescape(text)):
        if cand != text:
            out.append(cand)
    if text.isascii():
        out.append(codecs.encode(text, "rot_13"))
    for blob in _R12_BLOB_RE.findall(text)[:32]:
        core = blob.rstrip("=")
        if len(core) % 4 != 1:
            padded = core + "=" * (-len(core) % 4)
            for decoder, encoder in (
                    (base64.b64decode, base64.b64encode),
                    (base64.urlsafe_b64decode,
                     base64.urlsafe_b64encode)):
                try:
                    raw = decoder(padded)
                    decoded = raw.decode("ascii", "strict")
                except (binascii.Error, UnicodeDecodeError,
                        ValueError):
                    continue
                if encoder(raw).decode().rstrip("=") == core \
                        and decoded.isprintable():
                    out.append(decoded)
                    break
        if len(blob) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", blob):
            try:
                decoded = bytes.fromhex(blob).decode(
                    "ascii", "strict")
            except (UnicodeDecodeError, ValueError):
                continue
            if decoded.isprintable():
                out.append(decoded)
    return out


def secret_text_r12(value, _depth=0) -> bool:
    # Memoized (batch08): situation keys/values re-judge
    # at every sweep eval; verdict is pure in text+depth.
    if type(value) is str:
        return _secret_text_r12_cached(value, _depth)
    return _secret_text_r12_inner(value, _depth)


@functools.lru_cache(maxsize=8192)
def _secret_text_r12_cached(value, _depth) -> bool:
    return _secret_text_r12_inner(value, _depth)


def _secret_text_r12_inner(value, _depth=0) -> bool:
    """Credential-shaped text, round12 vocabulary: synonyms,
    plurals, compounds, reversed order/strings, wrapper JSON
    and up to six encoding layers over the shared floor."""
    if type(value) is not str or len(value) > 10000:
        return type(value) is str and len(value) > 10000
    if _secret_text_floor(value) or secret_shaped(value):
        return True
    # Zero-width/bidi/combining/confusable dress is the
    # credential it respells (round13): judge the folded
    # text, never the dressed bytes.
    folded = _r13_fold(value)
    if folded != value and (
            _secret_text_floor(folded)
            or secret_shaped(folded)):
        return True
    if _R12_ASSIGN_RE.search(folded) \
            or _R12_DIGIT_RE.search(folded):
        return True
    for match in _R12_PHRASE_RE.finditer(folded):
        words = [w.casefold() for w in match.groups() if w]
        if words and all(w not in _R12_STOP for w in words) \
                and (len(words) == 2
                     or match.group(0).rstrip().endswith(
                         (":", "=", ","))):
            return True
        if len(words) == 2 and words[0] not in _R12_STOP \
                and words[1] not in _R12_STOP:
            return True
    if _depth >= 6:
        return False
    return any(secret_text_r12(decoded, _depth + 1)
               for decoded in _r12_decoded(value)
               if decoded != value)


_R12_SECRET_KEYS = frozenset({
    "seed", "seeds", "seedphrase", "seedphrases", "seedvalue",
    "walletseed", "privateseed", "recovery", "recoverycode",
    "recoverycodes", "recoveryphrase", "backupcode",
    "backupcodes", "verificationcode", "securitycode",
    "authcode", "logincode", "onetimecode", "onetimepassword",
    "accesscode", "entrycode", "twofactorcode", "2facode",
    "mfacode", "authenticatorcode", "passphrase",
    "passphrases", "passphrasevalue", "pin", "pins",
    "pincode", "pinnumber", "otp", "otps", "otpcode",
    "otpnumber", "totp", "totpcode", "mnemonic", "mnemonics",
    "mnemonicphrase", "secretphrase", "keyphrase",
    "codephrase", "phrase", "sessionkey", "encryptionkey",
    "signingsecret", "webhooktoken", "bearervalue",
    "dees", "nip", "pto", "yrevocer", "esahpssap",
    "apikey", "accesstoken", "authtoken", "token", "tokenid",
    "refreshtoken", "sessiontoken", "apitoken", "bearertoken",
    "password", "passwd", "privatekey", "clientsecret",
    "authorization", "credential", "credentials",
    "credentialid", "secret", "secretkey", "secretid",
    "signingkey", "accesskey", "authkey", "cookie",
    "sessionid", "sessioncookie", "pwd", "passcode",
})
_R12_SECRET_AFFIX = (
    "seedphrase", "recoverycode", "recoveryphrase",
    "backupcode", "verificationcode", "securitycode",
    "authcode", "logincode", "onetimecode", "passphrase",
    "secretphrase", "keyphrase", "mnemonic", "pincode",
    "otpcode", "totpcode", "seed", "recovery", "token",
    "secret", "password", "credential", "credentials",
    "cookie", "privatekey", "apikey")
#: Synonym/compound twins of an exact fact key (round12):
#: beside the exact key they are a second, contradictory
#: fact the exact readers ignore.  Alone they are readable
#: (battery76: sweep_index/session_* honest fields).
_R12_TWINS = {
    "entry": {"entries", "entryprice", "priceentry",
              "entrylevel", "levelentry", "entrypoint"},
    "stop": {"stops", "stoploss", "stopprice", "pricestop"},
    "target": {"targets", "targetprice", "pricetarget"},
    "direction": {"directions", "dir"},
    "score": {"scores"},
    "atr": {"atrs"},
    "index": {"indexes", "indices", "barindex"},
    "timestamp": {"timestamps"},
    "session": {"sessions"},
    "sweepindex": {"sweep", "sweepidx"},
    "sweepidx": {"sweep", "sweepindex"},
    "triggeridx": {"triggerindex"},
    "confirmidx": {"confirmindex"},
    "retestidx": {"retestindex"},
    "breakoutidx": {"breakoutindex"},
    "level": {"levels"},
    "poc": {"pocs"},
    "day": {"days"},
    "family": {"families"},
    "hypothesis": {"hypotheses"},
    "value": {"values"},
    "probe": {"probes"},
    "range": {"ranges"},
    "asia": {"asias"},
    "zone": {"zones"},
    "narrative": {"narratives"},
}


def _r12_key_secret(norm) -> bool:
    if norm is None:
        return False
    if norm in _R12_SECRET_KEYS:
        return True
    if norm == "secretary":
        return False
    return norm.startswith(_R12_SECRET_AFFIX) \
        or norm.endswith(_R12_SECRET_AFFIX)


def facts_clean_r12(value, _budget=None, _depth=0,
                    twins: bool = True) -> bool:
    """Setup facts, round12+13: no secret synonym/plural/
    compound/reversed/confusable key or text anywhere
    (nested/wrapper dicts included), no plural/synonym/
    compound/reversed twin beside an exact fact key, no
    huge-int, Decimal/Fraction, NaN/inf/subnormal or
    subclass-lie payload.  The shared scanner is the floor."""
    if _depth > 12:
        return False
    if _budget is None:
        _budget = [5000]
    _budget[0] -= 1
    if _budget[0] < 0:
        return False
    if value is None or type(value) is bool:
        return True
    if type(value) is str:
        return not secret_text_r12(value)
    if type(value) in (bytes, bytearray):
        try:
            decoded = bytes(value).decode("utf-8", "strict")
        except (UnicodeDecodeError, ValueError):
            return False
        return not secret_text_r12(decoded)
    if type(value) is int:
        return abs(value) <= 10 ** 15
    if type(value) is float:
        return math.isfinite(value) and (
            value == 0.0 or abs(value) >= 2.2250738585072014e-308)
    # Exact numpy producer scalars / stamps are readable;
    # Decimal/Fraction dress and every subclass lie are not
    # facts a producer declared (round13).
    tname = type(value).__name__
    tmod = type(value).__module__
    if tmod == "numpy" and tname in (
            "float16", "float32", "float64", "int8", "int16",
            "int32", "int64", "uint8", "uint16", "uint32",
            "uint64", "bool_"):
        try:
            out = float(value)
        except (OverflowError, ValueError):
            return False
        return math.isfinite(out) and (
            out == 0.0 or abs(out) >= 2.2250738585072014e-308)
    if (tmod.startswith("pandas") and tname == "Timestamp") \
            or (tmod == "datetime" and tname in (
                "datetime", "date", "time")):
        return True
    if type(value) is dict:
        if len(value) > 512:
            return False
        items = list(value.items())
        norms = {}
        for k, _v in items:
            if type(k) is str:
                norm = _r13_norm_key(k)
            elif type(k) in (int, float, bool) or k is None:
                norm = None
            else:
                return False
            if norm is not None:
                if norm in norms:
                    return False
                norms[norm] = k
                if _r12_key_secret(norm) \
                        or _r12_key_secret(normalize_key(k)) \
                        or secret_text_r12(k):
                    return False
        if twins:
            for norm, key in norms.items():
                twins_of = _R12_TWINS.get(norm, set())
                if twins_of & set(norms):
                    return False
                # Generic plural twin beside the exact key.
                if norm + "s" in norms or norm + "es" in norms:
                    return False
                # Reversed compound twin (price_entry beside
                # entry_price): same tokens, opposite order.
                if type(key) is str and "_" in key:
                    rev = _r13_norm_key(
                        "_".join(reversed(key.split("_"))))
                    if rev != norm and rev in norms:
                        return False
        return all(
            facts_clean_r12(k, _budget, _depth + 1, twins)
            and facts_clean_r12(v, _budget, _depth + 1, twins)
            for k, v in items)
    if type(value) in (list, tuple, set, frozenset):
        items = list(value)
        return len(items) <= 512 and all(
            facts_clean_r12(v, _budget, _depth + 1, twins)
            for v in items)
    return False

def facts_bound_r12(facts, snap) -> bool:
    """Declared score/index/timestamp/atr/entry/target/stop
    facts describe THIS signal (round12 gate fields never
    read): a stapled score-999/index-0/future-stamp fact
    beside honest geometry verifies nothing."""
    if type(facts) is not dict or type(snap) is not dict:
        return False
    entry = fin_pos(snap.get("entry_ref"))
    d = direction_of(snap.get("direction"))
    if "score" in facts and fin(facts["score"]) != fin(
            snap.get("score")):
        return False
    if "index" in facts and bar_index(facts["index"]) != \
            bar_index(snap.get("index")):
        return False
    if "atr" in facts and fin_pos(facts["atr"]) != fin_pos(
            snap.get("atr")):
        return False
    if "timestamp" in facts:
        stamp = snap.get("timestamp")
        fact = facts["timestamp"]
        ok = fact == stamp or (
            type(fact) is str and stamp is not None and fact in (
                str(stamp),
                getattr(stamp, "isoformat", lambda: "")()))
        if not ok:
            return False
    if "entry" in facts and fin_pos(facts["entry"]) != entry:
        return False
    targets = snap.get("targets") or []
    if "target" in facts and targets and fin_pos(
            facts["target"]) != fin_pos(targets[0]):
        return False
    if "stop" in facts:
        stop = fin_pos(facts["stop"])
        if stop is None or entry is None or d == 0 or not (
                entry * 1e-5 <= (entry - stop) * d
                <= entry * 0.05):
            return False
    return True


def stamp_window_ok_r12(value, stamp, max_age_days=7) -> bool:
    """A fact stamp/day_key bound to the signal clock
    (round12): parseable, never future, never stale beyond
    the family's day-bound window.  Junk text is absent."""
    import datetime as _dt

    import pandas as _pd

    if stamp is None:
        return False
    try:
        ref = _pd.Timestamp(stamp)
        if _pd.isna(ref):
            return False
        if ref.tzinfo is None:
            ref = ref.tz_localize("UTC")
        if isinstance(value, _dt.datetime) or (
                type(value) is str and 1 <= len(value) <= 64):
            when = _pd.Timestamp(value)
        else:
            return False
        if _pd.isna(when):
            return False
        aware = when.tzinfo is not None
        if not aware:
            when = when.tz_localize("UTC")
    except Exception:  # noqa: BLE001 - junk stamp absent
        return False
    age = (ref - when).total_seconds()
    # Tz/DST dress (round13): an AWARE stamp names an exact
    # instant — future beyond one bar-close allowance (4h,
    # the H4 close) is a future fact whatever offset dresses
    # it.  A naive stamp/day_key keeps the one-day allowance
    # (its zone is undeclared; a tz-ahead day_key is honest).
    future_allowance = 4 * 3600.0 if aware else 86400.0
    return -future_allowance <= age <= max_age_days * 86400.0


_R12_LEVEL_KEYS = frozenset({
    "level", "levels", "price", "poc", "vah", "val", "wick",
    "edge", "high", "low", "mid", "top", "bottom",
    "extremeprice", "entry", "stop", "target", "targets",
    "invalidation"})
_R13_LEVEL_SUFFIX = ("level", "price", "top", "bottom",
                     "high", "low", "mid", "poc", "vah",
                     "val")
_R13_LEVEL_LABELS = frozenset({
    "poc", "vah", "val", "opposite_edge", "asia_mid",
    "ib_mid", "mid", "midpoint"})
#: Pattern/flag/ratio names wearing a level suffix: not
#: prices (double_bottom flag, target_r_from_level ratio).
_R13_LEVEL_EXCLUDE = frozenset({
    "doublebottom", "doubletop", "triplebottom",
    "tripletop", "roundingbottom", "atlevel",
    "rotationtomid", "acceptpoc", "targetrfromlevel",
    # Range touch COUNTS wearing a high/low suffix
    # (battery83: every RangeSweepReclaim own candidate
    # failed its own check — touches_high=12 read as a
    # foreign price beside entry ~3800).
    "toucheshigh", "toucheslow"})


def _level_value_ok(item, entry) -> bool:
    if item is None or type(item) is dict:
        return True  # nested dict: inner keys are scanned
    if type(item) is str:
        # A label target names WHICH level; a numeric string
        # is a price in text dress nobody measured.
        return item.strip().casefold() in _R13_LEVEL_LABELS
    if type(item) in (list, tuple):
        return len(item) <= 512 and all(
            _level_value_ok(v, entry) for v in item)
    level = fin_pos(item)
    return level is not None and entry * 0.5 <= level \
        <= entry * 2.0


def nested_levels_ok_r12(value, entry, _depth=0,
                         _parent_norm=None) -> bool:
    """Nested level/price facts at the entry's own scale
    (round12+13): a foreign level stapled inside migration/
    ref/zone/sweep dicts is a different instrument's
    geometry, in Decimal/Fraction/string/homoglyph/plural
    dress as much as plain.  Delta/shift/ratio keys
    (target_r, stop_atr) are not levels and stay readable."""
    if entry is None or _depth > 8:
        return False
    entry_f = fin_pos(entry)
    if entry_f is None:
        return False
    if type(value) is dict:
        for key, item in value.items():
            norm = _r13_norm_key(key) \
                if type(key) is str else None
            # Checklist evidence weights (battery83): an
            # evidence dict maps item NAMES to bounded
            # conviction weights (qm_checklist WEIGHTS /
            # candle weights, |w| <= 1.5) — its h4_level
            # item is the weight 1.0, not a price claim;
            # the real h4_level price fact beside it is
            # judged at its own scale.  A weight-shaped
            # value only: a dict/list/string under an
            # evidence level name is still scanned/refused.
            _weight = _parent_norm == "evidence" and (
                type(item) in (int, float)
                and fin(item) is not None
                and abs(fin(item)) <= 2.0)
            if norm is not None and not _weight \
                    and norm not in _R13_LEVEL_EXCLUDE and (
                        norm in _R12_LEVEL_KEYS
                        or norm.endswith(_R13_LEVEL_SUFFIX)) \
                    and not _level_value_ok(item, entry_f):
                return False
            if not nested_levels_ok_r12(
                    item, entry_f, _depth + 1, norm):
                return False
        return True
    if type(value) in (list, tuple):
        return len(value) <= 512 and all(
            nested_levels_ok_r12(v, entry_f, _depth + 1)
            for v in value)
    # Subclass container lie is absent, never a level.
    return not isinstance(value, (dict, list, tuple))

#: The validated anchor configuration.  Do not touch without a new
#: experiment — the confluence book's canary depends on it.
ANCHOR_FAMILIES = COMBO_A | {"aoc"}
ANCHOR_FLAGS = dict(require_sweep_confirmation=True, daily_veto=True)


#: Instruments the anchor was validated on.  The detector's gates are
#: the detector's tested machinery — the playbook contract covers what
#: is EXTERNAL to it: the validated universe and the book-membership
#: score rule.
VALIDATED_INSTRUMENTS = ("GC=F", "XAUUSD")


#: Scale caps for the strict band (round7 slice C).  The round6
#: band measures entry/risk in ATRs, so forging the ATR itself
#: (atr 1e6) made "within 20 ATR" vacuous and a whitespace
#: kind read as readable.  Gold ATR is a fraction of a percent of price on
#: every traded timeframe (D1 in a violent tape ~2%); 5% of
#: entry is corruption territory for ATR, risk and entry
#: distance alike, and the epsilon floor mirrors signal_sane's
#: relative geometry floor at a tradable scale.
MAX_SCALE_FRAC = 0.05
MIN_GEOMETRY_FRAC = 1e-5


def strict_band_ok(signal, ctx, *, entry_near_bar: bool = True
                   ) -> tuple[bool, str]:
    """live_band_ok plus the scale/stamp/kind strictness the
    ATR-relative band cannot see.  Assumes signal_sane passed.
    ``entry_near_bar=False`` is for resting-limit placements
    (fvg_edge_m15) whose entry legitimately rests away from
    the placement bar's close; every other bound still holds.
    """
    # ONE snapshot judged by both bands (round8 slice C): the
    # strict layer used to re-read the live object after
    # live_band_ok snapshotted it, so an atr getter answering
    # 3000 for the band reads and 5.0 for the strict read
    # verified an entry 30 honest ATR from the signal bar.
    if type(entry_near_bar) is not bool:
        # Boundary dressing (round10): a falsy string/0/None
        # skipped the entry-vs-bar scale check entirely.
        return False, "entry-near-bar flag degenerate"
    snap = snapshot_signal(signal)
    if snap is None:
        return False, "signal answers differently per read"
    ok, reason = live_band_ok(SimpleNamespace(**snap), ctx)
    if not ok:
        return ok, reason
    if not kind_ok(snap["kind"]):
        return False, "signal kind unreadable"
    # Round12 vocabulary in factors/live facts: seed/recovery/
    # pin/otp synonyms and triple encoding are credentials in
    # any sleeve's journal (twins stay owner-gate business).
    factors = snap["factors"]
    if factors is not None and type(factors) in (list, tuple) \
            and any(type(f) is str and secret_text_r12(f)
                    for f in factors):
        return False, "signal factors carry a secret label"
    if not facts_clean_r12(snap["live_context"], twins=False):
        return False, "signal facts carry a secret label"
    # A missing timestamp stays readable: some producers
    # (fvg_midline candidates) legitimately carry None and
    # the round5/6 contract passes them; a PRESENT stamp
    # must still be the signal bar's own (live_band_ok).
    d = direction_of(snap["direction"])
    entry = fin_pos(snap["entry_ref"])
    invalidation = fin_pos(snap["invalidation"])
    atr = fin_pos(snap["atr"])
    if d == 0 or entry is None or invalidation is None \
            or atr is None:
        return False, "signal geometry unmeasured"
    if atr > entry * MAX_SCALE_FRAC \
            or atr < entry * MIN_GEOMETRY_FRAC:
        return False, "signal ATR beyond price scale"
    # Unbound facts (round13): score/atr/timestamp/index/
    # stop/level facts stapled beside honest geometry must
    # at least be possible for THIS signal — score 999/NaN,
    # atr 999/subnormal, a 2099 stamp, a foreign level or
    # stop verify nothing.  Equality stays owner-gate
    # business (formation atr/score legitimately differ);
    # the atr=0 placeholder and score=None stay readable.
    facts = snap["live_context"]
    if type(facts) is dict and facts:
        if "score" in facts and facts["score"] is not None:
            score_f = fin(facts["score"])
            if score_f is None or not 0.0 <= score_f <= 100.0:
                return False, "signal score fact unbound"
        if "atr" in facts and facts["atr"] is not None:
            atr_f = fin(facts["atr"])
            if atr_f is None or atr_f < 0.0 \
                    or atr_f > entry * MAX_SCALE_FRAC or (
                        0.0 < atr_f
                        < entry * MIN_GEOMETRY_FRAC):
                return False, "signal atr fact unbound"
        if "index" in facts and facts["index"] is not None:
            idx_f = bar_index(facts["index"])
            idx_s = bar_index(snap["index"])
            if idx_f is None or (
                    idx_s is not None and idx_f > idx_s):
                return False, "signal index fact unbound"
        if "timestamp" in facts \
                and facts["timestamp"] is not None \
                and snap["timestamp"] is not None \
                and not stamp_window_ok_r12(
                    facts["timestamp"], snap["timestamp"],
                    max_age_days=370):
            return False, "signal timestamp fact unbound"
        if "stop" in facts and facts["stop"] is not None:
            stop_f = fin_pos(facts["stop"])
            if stop_f is None or not (
                    entry * MIN_GEOMETRY_FRAC
                    <= (entry - stop_f) * d <= entry):
                return False, "signal stop fact unbound"
        if not nested_levels_ok_r12(facts, entry):
            return False, "signal level fact foreign scale"
    risk = (entry - invalidation) * d
    if risk > entry * MAX_SCALE_FRAC:
        return False, "signal risk beyond price scale"
    if risk < entry * MIN_GEOMETRY_FRAC:
        return False, "epsilon risk (degenerate geometry)"
    targets = snap["targets"] or []
    if targets:
        first = fin_pos(targets[0])
        if first is None or (first - entry) * d \
                < entry * MIN_GEOMETRY_FRAC:
            return False, "epsilon first target"
    if entry_near_bar:
        import pandas as _pd
        df = getattr(ctx, "df", None)
        index = bar_index(snap["index"])
        if type(df) is not _pd.DataFrame or index is None \
                or index >= len(df) \
                or list(df.columns).count("close") != 1:
            return False, "signal bar frame absent"
        try:
            close = fin_pos(df["close"].iloc[index])
        except Exception:  # noqa: BLE001 - unreadable bar
            close = None
        if close is None or abs(entry - close) \
                > close * MAX_SCALE_FRAC:
            return False, "signal entry far from signal bar"
    return True, ""


class SweepReversalPlaybook(Playbook):
    name = "sweep_reversal"
    description = (
        "Phase-2 detector: confirmed sweep reversals and trend-aligned "
        "continuations, scored with {relstr, volume, phases, aoc}"
    )
    live = True
    live_threshold = 60.0
    #: The scan path must featurize: live_signal evaluates the
    #: featurized MarketState at bar t (states[t]) — with the scan's
    #: [] it returns [] on every bar and the playbook can never arm.
    #: The runner threads real states for playbooks that declare this.
    needs_states = True
    context_description = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024–Oct 2026): sweep → "
        "displacement + CHoCH/BOS confirmation, daily-bias veto, score ≥ 60 "
        "(Combo A + AOC). No session/regime restriction was measured — the "
        "setup's own gates (confirmation, veto, score) ARE the required "
        "context. (BACKTEST2.md)"
    )
    #: Session-agnostic core: the context map (scripts/
    #: measure_context_maps.py) shows no decisively bad session — the
    #: anchor fires in every session.
    session_scope = "any"
    #: Hunting ground from the measured context map (199 trades):
    #: no exclusions; proven cells earn confluence bonuses.
    #: newyork +0.397R, expanded vol +0.329R, Friday +0.323R.
    hunting_ground = HuntingGround(
        excluded=set(),
        bonuses={("session", "newyork"): 2.0,
                 ("vol_regime", "expanded"): 2.0,
                 ("dow", "Fri"): 2.0},
    )

    def __init__(self) -> None:
        self.detector = GoldenSwingDetector(DetectorConfig(
            emit_floor=35.0, golden_threshold=self.live_threshold,
            feature_families=ANCHOR_FAMILIES, **ANCHOR_FLAGS))

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        # The detector owns its gates (confirmation, daily veto, score);
        # the contract covers what is external to it: the validated
        # universe.  A book-eligible candidate outside it means the
        # playbook is running somewhere it was never validated.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return ok, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return ok, reason
        # The anchor's own vocabulary (round10): the detector
        # emits sweep_reversal/continuation/sr_flip at or above
        # its 35 emit floor, a sweep_reversal naming its sweep
        # bar inside the 8-bar confirmation window and the
        # other kinds naming none.  Another sleeve's kind, a
        # sub-floor score or a stapled/stale sweep bar is a
        # different setup wearing the anchor's gate.
        snap = snapshot_signal(signal)
        # "sweep" is the legacy generic stamp older journals
        # carry for this anchor (play8c contract); every other
        # sleeve's kind is refused.
        if snap is None or snap["kind"] not in (
                "sweep_reversal", "continuation", "sr_flip",
                "sweep"):
            return False, "signal kind is not the anchor's"
        score = fin(snap["score"])
        if score is None or score < 35.0:
            return False, "signal score below detector emit floor"
        sweep = snap["sweep_index"]
        index = bar_index(snap["index"])
        if snap["kind"] == "sweep_reversal":
            if bar_index(sweep) is None or index is None \
                    or not 0 <= index - bar_index(sweep) <= 8:
                return False, "sweep bar outside confirmation window"
        elif sweep is not None:
            return False, "non-sweep kind carries a sweep bar"
        facts = context_of(signal, context)
        if not facts_clean_r12(facts) \
                or not facts_bound_r12(facts, snap):
            return False, "setup facts carry a secret label"
        return True, ""

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        out: list[Candidate] = []
        seen = set()
        for sig in self.detector.scan(ctx.states):
            # One trade per bar/direction/entry: a duplicated
            # state (aliased bar replayed) is one setup, and a
            # signal naming a bar/entry the chart does not
            # carry is absent, never simulated (round10).
            snap = snapshot_signal(sig)
            if snap is None or snap["kind"] not in (
                    "sweep_reversal", "continuation", "sr_flip") \
                    or bar_index(snap["index"]) is None \
                    or bar_index(snap["index"]) >= len(ctx.df) \
                    or fin(snap["score"]) is None \
                    or fin(snap["score"]) < 35.0:
                continue
            key = (snap["index"], snap["direction"],
                   fin_pos(snap["entry_ref"]))
            if key in seen or key[2] is None:
                continue
            seen.add(key)
            try:
                close = fin_pos(
                    ctx.df["close"].iloc[snap["index"]])
            except Exception:  # noqa: BLE001 - unreadable bar
                close = None
            if close is None or abs(key[2] - close) \
                    > close * MAX_SCALE_FRAC:
                continue
            # Nina ladder, opted in: the detector, score 60 and hunting
            # ground are untouched — only the exit shape changes, and
            # the floor can refuse a signal whose fill collapses R.
            oc = simulate_signal_v2(ctx.df, sig,
                                    ExitConfig(nina_ladder=True))
            if oc is None:
                continue
            thesis = (
                f"{sig.kind} {'long' if sig.direction == 1 else 'short'} "
                f"@ score {sig.score:.0f} (bar {sig.index}): "
                + "; ".join(sig.factors)
            )
            out.append(Candidate(
                playbook=self.name, outcome=oc, base_score=sig.score,
                thesis=thesis,
                context={"kind": sig.kind, "factors": list(sig.factors),
                         "atr": sig.atr}))
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental detector evaluation at bar ``t`` — no
        pre-simulation.  The live executor manages the position with
        the playbook's exit policy (the Nina ladder — see the module
        docstring; the executor-side wiring of ``ExitConfig`` is a
        coordinator follow-up, the batch path already runs it)."""
        if type(t) is not int or type(states) not in (list, tuple) \
                or t < 0 or t >= len(states):
            return []
        sig = self.detector.evaluate(states[t])
        if sig is None:
            return []
        snap = snapshot_signal(sig)
        if snap is None or snap["index"] != t or snap["kind"] not in (
                "sweep_reversal", "continuation", "sr_flip"):
            return []
        return [sig]
