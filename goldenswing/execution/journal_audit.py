"""Journal auditability helpers (owner, 2026-10-26).

The 2026-10-26 assessment read exposed three ways a MARKET
ASSESSMENT could mislead without lying: a record with no
evaluation timestamp ("evaluated not recorded"), a record with
no freshness measurement, and an observed candidate whose only
refusal explanation was the outcome code
``path.trigger_not_fired`` — an outcome, not the trigger
decision itself.  This module is the pure, testable core of
the fix.  It decides nothing and changes no order path; it
only computes the audit facts every evaluation record must
carry so the renderer can print them truthfully:

- FRESHNESS: seconds from the last CLOSED bar's close to the
  evaluation clock, per timeframe period — the same basis the
  QM routes already use (last bar + one period, tick clock
  preferred, wall clock fallback).  A market-closed feed is
  not "stale" by this measure alone; the number is reported
  and the calendar verdict lives in freshness_line / the
  market-hours gate.  ``None`` means unmeasurable (no bar, no
  clock, unknown timeframe) — never 0.0 by default, because
  0.0 reads as "just now".
- SOURCE: only ``live_close`` and ``trigger_path`` evaluations
  are live decisions.  ``warmup_scan``, ``replay`` and
  ``backfill`` are analytical records: they describe what a
  scan saw on historical bars and can never be mistaken for a
  live decision, whatever verdict they carry.
- TRIGGER DECISION: for a scheduled-scan candidate, the
  complete, checkable account of why no order followed: the
  scan route holds no order authority by design, the scan
  does NOT run the h1_trigger streaming evaluation (so it
  cannot claim that evaluation fired or failed — only that
  this scan is not it), the source eligibility, and the
  detector's own facts (the signal's live_context, with bar
  indices mapped to timestamps when a frame is given).
  For roster playbooks the detector facts ARE the trigger
  predicates in substance: e.g. inversion fires exactly when
  a gap formed, closed through, and was retested without a
  reclaim — those indices, on the record, are the predicate
  outcomes.  What the scan cannot supply is the streaming
  trigger-path verdict for the same instance; the block says
  so instead of inventing it.
"""
from __future__ import annotations

import base64
import datetime
import math
import re
import unicodedata

#: Bar period in seconds per timeframe (MT5 clock: a bar's
#: close is its open timestamp + one period).
TF_PERIOD_SECONDS = {
    "M1": 60,
    "M5": 300,
    "M15": 900,
    "M30": 1800,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
    "W1": 604800,
    "MN1": 2592000,
}

#: Sources whose evaluations are live decisions.
LIVE_DECISION_SOURCES = ("live_close", "trigger_path")

#: Sources that are analytical records only, with the note the
#: renderer prints for each.
NON_LIVE_SOURCE_NOTES = {
    "warmup_scan": "startup scan over historical bars — "
                   "analytical only, never routed to orders",
    "replay": "replay evaluation — analytical only, never "
              "routed to orders",
    "backfill": "backfill evaluation — analytical only, "
                "never routed to orders",
}



# Confusable homoglyphs / leet / encoded respellings (journal8a):
# audit facts and identity fields must not display as a different
# fact, route, source or secret key than they are.
_CONFUSABLES = {
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0455": "s",
    "\u0456": "i", "\u0458": "j", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0405": "S",
    "\u0406": "I", "\u0408": "J",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bd": "v", "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c5": "u", "\u03c7": "x", "\u03c9": "w", "\u03b2": "b",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z",
}
_ENCODED_RE = re.compile(
    r"%[0-9a-fA-F]{2}|&#[xX]?[0-9a-fA-F]+;"
    r"|\\u[0-9a-fA-F]{4}|\\x[0-9a-fA-F]{2}")
_LEET = {"0": "o", "1": "l", "3": "e", "4": "a", "5": "s",
         "7": "t", "8": "b", "@": "a", "$": "s"}

# Small-caps letters (journal10a): NFKC does not fold them, so
# a small-caps key/leader displays as the Latin identity it is
# not and minted a twin beside the honest field.
_SMALL_CAPS = {
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c", "\u1d05": "d",
    "\u1d07": "e", "\ua730": "f", "\u0262": "g", "\u029c": "h",
    "\u026a": "i", "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o", "\u1d18": "p",
    "\u01eb": "q", "\u0280": "r", "\ua731": "s", "\u1d1b": "t",
    "\u1d1c": "u", "\u1d20": "v", "\u1d21": "w", "\u028f": "y",
    "\u1d22": "z",
}


def _has_small_caps(text) -> bool:
    return any(c in _SMALL_CAPS for c in text)



def _has_confusable(text) -> bool:
    return any(c in _CONFUSABLES for c in text)


def _decode_encoded(text: str) -> str:
    def pct(m):
        return chr(int(m.group(0)[1:], 16))
    def ent(m):
        body = m.group(0)[2:-1]
        try:
            return chr(int(body[1:], 16) if body[:1] in "xX"
                       else int(body))
        except (ValueError, OverflowError):
            return m.group(0)
    # Repeated passes (journal11a): a double/triple-encoded
    # twin ("%2561pi_key", "&amp;#97;pi_key") decodes to the
    # exact field downstream, while one pass left it a second
    # identity beside the honest field.  Bounded; every pass
    # that changes the text shortens it.
    for _ in range(8):
        if "%" not in text and "&" not in text \
                and "\\" not in text:
            break
        decoded = text.replace("&amp;", "&").replace(
            "&AMP;", "&")
        decoded = re.sub(r"%[0-9a-fA-F]{2}", pct, decoded)
        decoded = re.sub(r"&#[xX]?[0-9a-fA-F]+;", ent, decoded)
        decoded = re.sub(r"\\u([0-9a-fA-F]{4})",
                         lambda m: chr(int(m.group(1), 16)),
                         decoded)
        decoded = re.sub(r"\\x([0-9a-fA-F]{2})",
                         lambda m: chr(int(m.group(1), 16)),
                         decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _skeleton(text: str) -> str:
    folded = unicodedata.normalize("NFKC", _decode_encoded(text))
    folded = "".join(
        _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
        for c in folded)
    folded = "".join(_LEET.get(c, c) for c in folded.casefold())
    return "".join(c for c in folded if c not in "._- ")


_SECRET_KEY_EXACT = {
    "token", "auth", "bearer", "password", "passwd", "secret",
    "apikey", "privatekey", "accesstoken", "refreshtoken",
    "fencingtoken", "authorization", "credential", "credentials",
    "clientsecret", "sessionkey", "encryptionkey", "signingkey",
    "secretkey", "sharedsecret", "jwt", "cookie", "setcookie",
    "seed", "pin", "recovery", "keyphrase",
}
# Compound shapes (journal9a): "api_key_value", "bearer_token"
# and "client_secret_value" carry the secret marker mid-key,
# where exact/suffix matching never saw it and the plain value
# reached durability.
_SECRET_KEY_MARKERS = (
    "password", "passwd", "apikey", "privatekey", "accesstoken",
    "refreshtoken", "fencingtoken", "bearertoken", "sessiontoken",
    "authtoken", "authorization", "credential", "secret",
    "tokenvalue", "cookie", "jwt",
    # Synonym/compound vocabulary (journal10a): passphrase and
    # seed-phrase shapes, key compounds the exact set only
    # matched whole ("signing_key_value", "session_keys"), and
    # recovery/auth code compounds carried plain values.
    "passphrase", "passcode", "seedphrase", "mnemonic",
    "signingkey", "encryptionkey", "sessionkey", "secretkey",
    "masterkey", "accesskey", "sharedkey", "hmackey",
    "recoverycode", "backupcode", "authcode",
    "verificationcode", "logincode",
    # Plain-English synonyms (journal11a): seed / recovery /
    # backup phrase and word compounds, key-phrase, and the
    # sms/security/access/mfa code family carried plain values
    # beside the exact fields they twin.
    "recoveryphrase", "recoverywords", "recoverykey",
    "backupphrase", "backupwords", "restorephrase",
    "keyphrase", "privatewords", "seedwords", "seedvalue",
    "pinvalue", "securitycode", "accesscode", "smscode",
    "mfacode", "twofactorcode", "walletseed", "masterseed",
    "privateseed")
_SECRET_KEY_ALLOW = {
    "tokenversion", "tokencount", "tokentype", "tokenid",
    "tokenname", "secretnote", "passwordhint",
    "tokenbudget", "tokenlimit", "tokenusage", "tokenrate",
    "tokentotal", "tokenused", "tokenremaining",
    "tokenblocked"}
# Token metadata compounds stay honest beside the generic
# token segment rule below (journal10a).
_TOKEN_META = (
    "version", "count", "type", "id", "name", "budget",
    "limit", "usage", "rate", "total", "used", "remaining",
    "blocked", "per")
_SECRET_VALUE_RE = re.compile(
    r"(?:Bearer|Basic)\s+\S+|sk[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")

# Lowercase bearer/basic with a credential-shaped token
# (journal11a): "bearer <token>" rode raw while the
# capitalized spelling redacted; honest "basic structure"
# prose (short, digit-free next word) stays.
_SECRET_VALUE_CI_RE = re.compile(
    r"(?i)\b(?:bearer|basic)\s+(?=\S{12,})"
    r"(?=\S*[\d\-_./+=])\S+")


def _secret_value_hit(text: str) -> bool:
    """Secret VALUE dress (journal11a): percent/entity
    encoded, small-caps/homoglyph, reversed bearer/basic,
    and whole-string base64/hex encodings of a secret shape
    are the secret, not a spelling variant of a note."""
    decoded = _decode_encoded(text)
    if decoded.isascii():
        folded = decoded
    else:
        folded = "".join(
            _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c))
            for c in unicodedata.normalize("NFKC", decoded))
    variants = {text, decoded, folded}
    stripped = text.strip()
    if 16 <= len(stripped) <= 8192:
        if len(stripped) % 4 == 0 and re.fullmatch(
                r"[A-Za-z0-9+/]+={0,2}", stripped):
            try:
                variants.add(base64.b64decode(
                    stripped, validate=True).decode("latin-1"))
            except Exception:  # noqa: BLE001, S110 — not base64 dress
                pass
        if len(stripped) % 2 == 0 and re.fullmatch(
                r"[0-9a-fA-F]+", stripped):
            try:
                variants.add(bytes.fromhex(
                    stripped).decode("latin-1"))
            except Exception:  # noqa: BLE001, S110 — not hex dress
                pass
    if any(_SECRET_VALUE_RE.search(v)
           or _SECRET_VALUE_CI_RE.search(v) for v in variants):
        return True
    # Reversed dress: only the bearer/basic shape reversed is
    # unambiguous enough to refuse on.
    return any(
        re.search(r"(?:Bearer|Basic)\s+\S+", v)
        or _SECRET_VALUE_CI_RE.search(v)
        for v in (decoded[::-1], folded[::-1]))



# Outcome-voice dissent (journal11a): outcome/result/verdict
# synonyms, plurals, compounds and reversed spellings beside
# the exact field are second voices for the same verdict; a
# win twin beside an honest loss (or signed economics
# contradicting the voice) mints a win / hides a loss in any
# fold that reads the other voice.  Agreeing voices are
# honest and pass identical.
_OUTCOME_VOICE_KEYS = {
    "outcome", "outcomes", "result", "results", "verdict",
    "verdicts", "tradeoutcome", "finaloutcome",
    "traderesult", "finalresult", "closingresult",
    "tradeverdict", "finalverdict",
}
_WIN_WORDS = {
    "win", "won", "winner", "profit", "profitable", "tp",
    "takeprofit", "targethit", "success", "successful",
    "positive", "gain", "gains",
}
_LOSS_WORDS = {
    "loss", "lost", "loser", "sl", "stoploss", "stoppedout",
    "failure", "failed", "negative", "losing",
}
_BE_WORDS = {
    "breakeven", "be", "scratch", "flat", "neutral", "draw",
    "tie",
}
_ECON_KEYS = {
    "rmultiple", "rnet", "netr", "totalr", "pnl", "netpnl",
    "profitloss", "pnlmoney", "netprofit",
}
_WRAPPER_KEYS = {
    "record", "data", "payload", "entry", "trade", "close",
    "closed", "wrapper",
}


def _voice_polarity(value):
    if type(value) is not str:
        return None
    word = _skeleton(value)
    if word in _WIN_WORDS:
        return 1
    if word in _LOSS_WORDS:
        return -1
    if word in _BE_WORDS:
        return 0
    return None


def _econ_sign(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif type(value) is str and len(value) <= 32:
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return (number > 0) - (number < 0)


def _dissent_polarities(data):
    """(voice polarities, economics signs) at the record
    level and one nested wrapper level."""
    levels = [data]
    for key, value in data.items():
        if _skeleton(key) in _WRAPPER_KEYS \
                and isinstance(value, dict):
            levels.append(value)
    voices, econ = set(), set()
    for level in levels:
        for key, value in level.items():
            skeleton = _skeleton(key)
            if skeleton in _OUTCOME_VOICE_KEYS \
                    or skeleton[::-1] in _OUTCOME_VOICE_KEYS:
                polarity = _voice_polarity(value)
                if polarity is not None:
                    voices.add(polarity)
            elif skeleton in _ECON_KEYS:
                sign = _econ_sign(value)
                if sign:
                    econ.add(sign)
    return voices, econ


def _dissent_error(data) -> bool:
    if not isinstance(data, dict):
        return False
    voices, econ = _dissent_polarities(data)
    if len(voices) > 1:
        return True
    return bool(voices and econ and voices != econ)


def _key_segments(key: str) -> list:
    """Vocabulary segments of a key: decoded, homoglyph /
    small-caps / leet folded, camel and separator split, so
    "api_token", "apiToken" and "api-token" share segments
    while "authority" and "tokenizer" stay whole words."""
    folded = unicodedata.normalize("NFKC", _decode_encoded(key))
    folded = "".join(
        _CONFUSABLES.get(c, _SMALL_CAPS.get(c, c)) for c in folded)
    folded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", folded)
    folded = "".join(_LEET.get(c, c) for c in folded.casefold())
    return re.findall(r"[a-z0-9]+", folded)


def _is_secret_key(key: str) -> bool:
    squashed = "".join(c for c in _skeleton(key) if c.isalnum())
    if squashed in _SECRET_KEY_ALLOW:
        return False
    if squashed.startswith("secretary"):
        return False
    if squashed in _SECRET_KEY_EXACT or any(
            marker in squashed for marker in _SECRET_KEY_MARKERS):
        return True
    # Reversed vocabulary (journal10a): "nekot" / "terces" /
    # "drowssap" beside the honest field are the same word.
    reversed_key = squashed[::-1]
    if reversed_key in _SECRET_KEY_EXACT or any(
            marker in reversed_key
            for marker in _SECRET_KEY_MARKERS):
        return True
    # Generic compound/plural vocabulary: a token/auth/bearer
    # segment anywhere ("api_token", "tokens", "auth_value")
    # is the secret, token metadata compounds excepted.
    segments = _key_segments(key)
    for idx, segment in enumerate(segments):
        if segment in ("token", "tokens"):
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in _TOKEN_META:
                return True
        elif segment in ("auth", "auths", "bearer", "bearers",
                         "otp", "totp", "mfa", "2fa", "pins"):
            return True
        elif segment in ("seed", "seeds"):
            # Seed metadata stays honest; the seed itself and
            # its compounds are the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("count", "type", "id", "name",
                           "version", "index"):
                return True
        elif segment == "recovery":
            # Market recovery_rate stays honest; recovery
            # phrase/words/key and the bare word are not.
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("rate", "ratio", "pct", "percent",
                           "time", "period", "factor", "count"):
                return True
        elif segment == "pin":
            # pin_bar is an honest pattern fact; every other
            # pin compound (login_pin, pin_codes, bare pin)
            # is the credential (journal11a).
            nxt = segments[idx + 1] \
                if idx + 1 < len(segments) else None
            if nxt not in ("bar", "bars", "candle", "pattern"):
                return True
    # Separator-free compounds ("mytoken", "mybearer") end in
    # the vocabulary word; tokenizer shapes stay honest.
    if squashed.endswith(("token", "tokens", "bearer",
                          "bearers")):
        return True
    if squashed.endswith("auth") and squashed != "oauth":
        return True
    return squashed.startswith("token") and not squashed.startswith(
        ("tokenizer", "tokenized", "tokenize")
        + tuple("token" + meta for meta in _TOKEN_META))

def _clean_text(value, cap: int) -> str:
    """Plain text snapshot: no subclass lie, no lone surrogate,
    no control / bidi / zero-width formatting characters."""
    # Slice the STORED string before encoding (journal9a):
    # encoding a megabyte fact whole to keep 512 chars was
    # the budget the cap was supposed to enforce.
    plain = str.encode(
        str.__str__(value)[:cap], "utf-8", "replace").decode(
        "utf-8", "replace")
    return "".join(
        c if ord(c) >= 32 and ord(c) != 127
        and unicodedata.category(c) not in ("Cf", "Zl", "Zp")
        else " " for c in plain)


def _fact_key_ok(key) -> bool:
    # Exact str, bounded, no control/formatting respelling, and
    # never the reserved generated "<name>_idx_ts" twin namespace:
    # a supplied twin overwrote the frame-mapped timestamp.
    return (type(key) is str and len(key) <= 128
            and not _has_confusable(key)
            and not _has_small_caps(key)
            and not _ENCODED_RE.search(key)
            and not _skeleton(key).endswith("idxts")
            and not key.endswith("_idx_ts")
            and not any(ord(c) < 32 or ord(c) == 127
                        or 0xD800 <= ord(c) <= 0xDFFF
                        or unicodedata.category(c)
                        in ("Cf", "Zl", "Zp") for c in key))


def _measurable_ts(value) -> bool:
    """A timestamp shape carrying a time of day.  Epoch numbers
    read as nanoseconds and date-only stamps as midnight — both
    rendered an unmeasured feed 0.0s fresh (journal6b)."""
    if isinstance(value, (bool, int, float)):
        return False
    if isinstance(value, datetime.date) and not isinstance(
            value, datetime.datetime):
        return False
    if isinstance(value, str):
        # Bounded plain ASCII (journal8a): truncation dropped a
        # padded string's UTC offset, fullwidth digits parsed as
        # a date, and a NUL separator was cleaned into a space.
        if len(value) > 64 or not value.isascii() or any(
                ord(c) < 32 or ord(c) == 127 for c in value):
            return False
        text = value.strip()
        # Date AND time (journal7a): a time-only stamp ("12:00")
        # parsed as today and read 0.0s fresh; a date-only stamp
        # parsed as midnight (journal6b).  Neither measures age.
        has_date = re.search(
            r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}",
            text) is not None
        has_time = re.search(
            r"\d{1,2}:\d{2}|T\d{2}(?::|Z|[+-]|$)",
            text) is not None
        # A tz abbreviation (journal10a) pandas drops as
        # unrecognized, silently measuring EST as UTC; only
        # Z / UTC / GMT / numeric offsets measure an offset.
        abbrev = re.search(r"(?:^|\s)([A-Za-z]{2,5})$", text)
        if abbrev and abbrev.group(1) not in ("UTC", "GMT"):
            return False
        return has_date and has_time
    if isinstance(value, datetime.datetime):
        return True
    # numpy datetime64 bars are a real caller shape; every other
    # object (Decimal epoch, printable evil) is unmeasurable.
    # Unit scale matters (journal10a): datetime64[D]/[Y] is a
    # date, not a time of day, and rendered 0.0s fresh.
    if type(value).__module__ == "numpy" \
            and type(value).__name__ == "datetime64":
        unit = re.search(
            r"\[([A-Za-z]+)\]", str(getattr(value, "dtype", "")))
        return unit is not None and unit.group(1) in (
            "h", "m", "s", "ms", "us", "ns")
    return False


def freshness_seconds(now, last_bar_ts, timeframe) -> float | None:
    """Seconds from the last closed bar's close to ``now``.

    ``last_bar_ts`` is the bar's OPEN timestamp; its close is
    open + one period of ``timeframe``.  Returns ``None`` when
    the measurement cannot be made (missing clock, missing
    bar, unknown timeframe) — an unmeasured feed must not
    render as fresh.
    """
    if type(timeframe) is not str:
        return None
    math_pin = math
    period = TF_PERIOD_SECONDS.get(timeframe.upper())
    if period is None or now is None or last_bar_ts is None \
            or not _measurable_ts(now) \
            or not _measurable_ts(last_bar_ts):
        return None
    try:
        import pandas as pd

        def _stamp(value):
            if isinstance(value, str):
                return pd.Timestamp(value.strip())
            if isinstance(value, datetime.datetime):
                # Stored fields + ONE utcoffset call (journal8a):
                # a flipping tzinfo / lying subclass property
                # must not move the measurement between reads.
                tz = datetime.datetime.tzinfo.__get__(value)
                plain = datetime.datetime(
                    datetime.datetime.year.__get__(value),
                    datetime.datetime.month.__get__(value),
                    datetime.datetime.day.__get__(value),
                    datetime.datetime.hour.__get__(value),
                    datetime.datetime.minute.__get__(value),
                    datetime.datetime.second.__get__(value),
                    datetime.datetime.microsecond.__get__(value),
                    fold=datetime.datetime.fold.__get__(value))
                if tz is None:
                    return pd.Timestamp(plain)
                offset = tz.utcoffset(plain)
                if offset is None:
                    return pd.Timestamp(plain)
                if not isinstance(offset, datetime.timedelta):
                    return None
                # Exact stored offset: a timedelta subclass
                # with lying __abs__/__rsub__ moved the stamp.
                offset = datetime.timedelta(
                    days=datetime.timedelta.days.__get__(offset),
                    seconds=datetime.timedelta.seconds.__get__(
                        offset),
                    microseconds=datetime.timedelta
                    .microseconds.__get__(offset))
                if abs(offset) >= datetime.timedelta(days=1):
                    return None
                return pd.Timestamp(
                    plain - offset).tz_localize("UTC")
            return pd.Timestamp(value)

        now_ts = _stamp(now)
        bar_ts = _stamp(last_bar_ts)
        if math is not math_pin:
            # A tzinfo callback flipped the module constant
            # the finite check below reads (journal10a).
            return None
        if now_ts is None or bar_ts is None:
            return None
        # NaT arithmetic yields NaN and max(0.0, nan) read as
        # 0.0 — an unmeasured feed rendered "just now".
        if pd.isna(now_ts) or pd.isna(bar_ts):
            return None
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize("UTC")
        if bar_ts.tzinfo is None:
            bar_ts = bar_ts.tz_localize("UTC")
        close_ts = bar_ts + pd.Timedelta(seconds=period)
        seconds = (now_ts - close_ts).total_seconds()
        if not math.isfinite(seconds):
            return None
        if seconds < -period:
            # Close more than a full period in the future is
            # a forged/skewed bar, not "just now": clamping
            # rendered a year-future bar fresh (journal5a).
            return None
        return max(0.0, seconds)
    except Exception:
        return None


def is_live_decision_source(source) -> bool:
    """True only for evaluations that are live decisions."""
    # Exact str: a subclass with lying __eq__ read as live.
    return type(source) is str \
        and source in LIVE_DECISION_SOURCES


def source_note(source) -> str | None:
    """The analytical-only note for a non-live source, else None."""
    return (NON_LIVE_SOURCE_NOTES.get(source)
            if type(source) is str else None)


def _fact_pins():
    # Vocabulary CONTENTS and module attributes too
    # (journal11a): a frame-index callback adding "token"
    # to the allow set the pinned checker reads leaked the
    # next fact while the checker identity stayed clean.
    return (_SECRET_VALUE_RE, _is_secret_key, _skeleton,
            _clean_text, _fact_key_ok,
            frozenset(_SECRET_KEY_EXACT),
            frozenset(_SECRET_KEY_ALLOW),
            _SECRET_KEY_MARKERS, _TOKEN_META,
            dict(_CONFUSABLES), dict(_SMALL_CAPS), dict(_LEET),
            _SECRET_VALUE_CI_RE, _ENCODED_RE,
            _secret_value_hit, _dissent_polarities,
            math.isfinite, unicodedata.category,
            unicodedata.normalize)


def _restore_fact_pins(pins) -> None:
    # Failing closed alone left the flipped checker live
    # for the next record (journal10a).
    global _SECRET_VALUE_RE, _is_secret_key, _skeleton
    global _clean_text, _fact_key_ok
    global _SECRET_KEY_MARKERS, _TOKEN_META
    global _SECRET_VALUE_CI_RE, _ENCODED_RE
    global _secret_value_hit, _dissent_polarities
    (_SECRET_VALUE_RE, _is_secret_key, _skeleton,
     _clean_text, _fact_key_ok, exact_vocab, allow_vocab,
     _SECRET_KEY_MARKERS, _TOKEN_META, confusables,
     small_caps, leet, _SECRET_VALUE_CI_RE, _ENCODED_RE,
     _secret_value_hit, _dissent_polarities, math_isfinite,
     uni_category, uni_normalize) = pins
    _SECRET_KEY_EXACT.clear()
    _SECRET_KEY_EXACT.update(exact_vocab)
    _SECRET_KEY_ALLOW.clear()
    _SECRET_KEY_ALLOW.update(allow_vocab)
    _CONFUSABLES.clear()
    _CONFUSABLES.update(confusables)
    _SMALL_CAPS.clear()
    _SMALL_CAPS.update(small_caps)
    _LEET.clear()
    _LEET.update(leet)
    math.isfinite = math_isfinite
    unicodedata.category = uni_category
    unicodedata.normalize = uni_normalize


def _clean_facts(ctx, frame=None) -> dict:
    """Scalar journal facts from a mapping, injection-safe."""
    if not isinstance(ctx, dict):
        return {}
    pins_before = _fact_pins()
    # dict.items reads real storage: a lying subclass __iter__ /
    # __getitem__ / items() fabricated facts (journal6b).
    # Non-scalar values are filtered BEFORE the cap: 64 nested
    # junk keys alphabetically first hid every real fact.
    # Budget (journal9a): an unbounded context materialized
    # every candidate before the 64-key cap applied.  Past
    # the scan budget the facts fail closed to {} rather
    # than a partial, misleading subset.
    candidates = {}
    for scanned, (key, value) in enumerate(
            list(dict.items(ctx)), 1):
        if scanned > 100_000:
            return {}
        if _fact_key_ok(key) and (
                value is None
                or isinstance(value, (bool, int, float, str))):
            candidates[key] = value
    facts: dict = {}
    seen_skeletons: set = set()
    real_facts = 0
    redacted_facts = 0
    # Sorted walk, not nsmallest(64) (journal9a): 64 skeleton
    # twins alphabetically first hid every real fact behind
    # the cap; twins now consume no fact slot.  Redacted
    # secret keys get their own budget (journal10a): 32 of
    # them alphabetically first hid the dissent fact behind
    # the cap exactly as twins once did.
    for key in sorted(candidates):
        if real_facts >= 32:
            break
        skeleton = _skeleton(key)
        if skeleton in seen_skeletons:
            continue  # leet/respelled twin of an earlier fact
        seen_skeletons.add(skeleton)
        value = candidates[key]
        if _is_secret_key(key):
            if redacted_facts < 32:
                facts[key] = "[redacted]"
                redacted_facts += 1
            continue
        if isinstance(value, bool):
            facts[key] = value
        elif isinstance(value, int):
            # Plain snapshot bypassing subclass lies; numpy
            # ints are not int subclasses and stay dropped.
            plain = int.__int__(value)
            facts[key] = plain if abs(plain) <= 10 ** 15 else None
        elif isinstance(value, float):
            plain = float.__float__(value)
            # Foreign scale (journal10a): the int cap rendered
            # 10**16 as None while 1e308 floated through as a
            # fact; both scales cap the same.
            facts[key] = (plain + 0.0 if plain == 0 else plain) \
                if math.isfinite(plain) \
                and abs(plain) <= 10 ** 15 else None
        elif isinstance(value, str):
            cleaned = _clean_text(value, 512)
            facts[key] = ("[redacted]"
                          if _secret_value_hit(cleaned)
                          else cleaned)
        elif value is None:
            facts[key] = None
        real_facts += 1
        if isinstance(value, int) and not isinstance(value, bool) \
                and key.endswith("_idx") and frame is not None:
            # The generated twin is annotation, not a fact
            # slot (journal10a): the 32nd real fact lost its
            # timestamp to the cap it had just filled.
            try:
                if 0 <= int.__int__(value) < len(frame):
                    # Index labels are data too: a forged frame
                    # label carried newlines/huge text and
                    # secret dress raw.  A str subclass label
                    # reads at its stored value, never __str__.
                    label = frame.index[int.__int__(value)]
                    cleaned = _clean_text(
                        label if isinstance(label, str)
                        else str(label), 512)
                    facts[key + "_ts"] = (
                        "[redacted]"
                        if _secret_value_hit(cleaned)
                        else cleaned)
            except Exception:
                pass
            if _fact_pins() != pins_before:
                # A frame callback flipped the secret checker
                # mid-clean (journal10a); facts fail closed.
                _restore_fact_pins(pins_before)
                return {}
    # Dissenting voices (journal11a): keep the most
    # pessimistic voice/economics, drop every brighter twin
    # — a win fact beside a loss fact mints the win in any
    # fold that reads it, and dropping the loss would hide it.
    voices, econ = _dissent_polarities(facts)
    signs = voices | econ
    if len(signs) > 1 or (voices and econ and voices != econ):
        floor = min(signs)
        for key in list(facts):
            skeleton = _skeleton(key)
            if skeleton in _OUTCOME_VOICE_KEYS \
                    or skeleton[::-1] in _OUTCOME_VOICE_KEYS:
                polarity = _voice_polarity(facts[key])
                if polarity is not None and polarity > floor:
                    del facts[key]
            elif skeleton in _ECON_KEYS:
                sign = _econ_sign(facts[key])
                if sign and sign > floor:
                    del facts[key]
    return facts


def detector_facts(signal, frame=None) -> dict:
    """The detector's own facts for one signal, as plain scalars.

    From the signal's ``live_context``: numbers, strings and
    booleans pass through; bar-index keys (``*_idx``) gain a
    timestamp twin (``*_ts``) mapped through ``frame`` when the
    index is in range.  Nested structures are dropped — a
    journal fact must be readable, not a dump.  Returns {} when
    the signal carries no live_context.
    """
    pins_before = _fact_pins()
    try:
        # No `or {}`: a lying __bool__ hid real facts, and a
        # raising property crashed the scan (journal6b).
        ctx = getattr(signal, "live_context", None)
    except Exception:  # noqa: BLE001 — degenerate property
        return {}
    if _fact_pins() != pins_before:
        _restore_fact_pins(pins_before)
        return {}
    if not isinstance(ctx, dict):
        return {}
    return _clean_facts(ctx, frame)


def trigger_decision_block(*, route: str, source: str,
                           reason_code: str | None,
                           detector_facts: dict | None) -> dict:
    """The complete trigger account for a scheduled-scan candidate.

    The scan route never orders: that is the first fact, not a
    footnote.  The second fact is the scan's own limit — it did
    not run the trigger-path streaming evaluation on the
    playbook's own trigger clock, so it records no verdict for
    it.  A reader who wants the streaming verdict finds it on
    the trigger record for the same playbook + instance, never
    inferred from this scan.  The candidate IS registered as a
    live setup instance by the scan (owner order 2026-11-25/27:
    nothing shadowed) — the trigger path routes it, the scan
    itself never orders.
    """
    def _text(value):
        if not isinstance(value, str):
            return None
        # Stored snapshot + length (journal9a): a subclass
        # lying about __len__ truncated a 300-char route into
        # a displayed identity it is not; overlong identity
        # text is refused, never truncated into another.
        plain = str.__str__(value)
        if len(plain) > 256 or _has_confusable(plain) \
                or _has_small_caps(plain) \
                or _ENCODED_RE.search(plain):
            # A homoglyph route/source displays as the live
            # identity it is not (journal8a).
            return None
        cleaned = _clean_text(plain, 256)
        # Secret dress in rendered identity text (journal10a)
        # rode the block raw while fact strings redacted.
        return ("[redacted]"
                if _secret_value_hit(cleaned) else cleaned)

    authority = ("none — scheduled scan: the scan observes, "
                 "journals and registers the candidate as a live "
                 "setup; only the trigger-path streaming "
                 "evaluation on the playbook's own trigger clock "
                 "can route it to orders")
    if type(source) is str and source == "live_close":
        eligibility = ("live-close scan — the candidate is "
                       "registered live; order authority belongs "
                       "to the trigger path (see above)")
    else:
        eligibility = (source_note(source) or
                       f"source {_text(source)!r} — analytical record")
    return {
        "route": _text(route),
        "order_authority": authority,
        "source": _text(source),
        "source_is_live_decision": is_live_decision_source(source),
        "source_eligibility": eligibility,
        "trigger_path_evaluated_by_this_scan": False,
        "trigger_path_note": (
            "this scan does not run the trigger-path streaming "
            "evaluation and records no verdict for it — it "
            "neither fired nor failed here.  Execution requires "
            "the streaming instance to emit the same instance "
            "on a live close; that verdict, if any, lives on "
            "the trigger record for the same playbook and "
            "instance key"),
        "reason_code": _text(reason_code),
        # Sanitized, never a shallow copy: caller-supplied
        # NaN / nested / huge-key facts rode the block raw.
        "detector_facts": (_clean_facts(detector_facts)
                           if isinstance(detector_facts, dict)
                           else {}),
    }
