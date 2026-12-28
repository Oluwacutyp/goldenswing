"""Wiring: MT5 export bars + GS playbook candidates -> harness inputs.

The export (``~/workspace/gs-mt5-export-20261211/`` shape) carries
``time,open,high,low,close,volume,real_volume,spread`` with spread
in MT5 points (240 pts median = $0.24/oz; XAUUSDm is quoted to
3 decimals, so 1 point = $0.001).  ``load_mt5_export``
returns the GS bar shape (UTC DatetimeIndex, lowercase OHLC) plus
``spread_usd`` so friction is charged from measured per-bar spread,
never assumed away.

``samples_from_candidates`` adapts playbook ``Candidate`` objects
(the batch replay path's output) into ``TradeSample``s: decision at
the SIGNAL bar (when the decision was knowable — the entry/touch
bar can be later, and stamping the decision there understated the
outcome horizon every purge downstream measures), outcome at the
exit bar, R restored to gross from the playbook's net
outcome (its flat spread precharge undone — see
``samples_from_candidates``), risk =
|entry_ref - invalidation| with the invalidation on the correct
side of entry for the direction, and the entry bar's measured
spread.  A signal stamped after its entry bar is lookahead and is
skipped, as is any candidate whose geometry cannot price friction
(zero/wrong-side risk); skips are counted per reason
(``samples_from_candidates_detailed``) — never silently
zero-costed, never one indistinguishable aggregate.
"""
from __future__ import annotations

import base64
import binascii
import csv
import math
import os
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .samples import (
    XAUUSD_POINT_USD,
    TradeSample,
    finite_number,
)

_TIMEFRAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_REQUIRED = ("time", "open", "high", "low", "close", "volume",
             "real_volume", "spread")
_GOLD_TOKENS = {"XAUUSD", "XAUUSDM", "GOLD", "XAU"}
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x",
    "у": "y", "і": "i", "ј": "j", "ѕ": "s", "һ": "h",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H",
    "О": "O", "Р": "P", "С": "C", "Т": "T", "Х": "X",
    # Small-caps / IPA homoglyphs (journal10c).
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\ua731": "s",
    "\u029f": "l", "\u1d0d": "m", "\u0274": "n",
    "\u1d0f": "o", "\u1d18": "p", "\u0280": "r",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    "\u017f": "s", "\u0131": "i", "\u0251": "a",
})
_SECRET_TEXT_RE = re.compile(
    r"(?i)([\"']?(?:api[._\- ]?key|private[._\- ]?key|"
    r"signing[._\- ]?key|access[._\- ]?key|ssh[._\- ]?key|"
    r"master[._\- ]?key|pass[._\- ]?word|passphrase|"
    r"access[._\- ]?token|auth[._\- ]?token|seed[._\- ]?phrase|"
    r"recovery[._\- ]?phrase|access[._\- ]?code|"
    r"backup[._\- ]?code|verification[._\- ]?code|"
    r"token|secret|password|passwd|pwd|otp|jwt|mnemonic|"
    r"hmac|passcode|private|signature|pin|session(?:[_\- ]?id)?|"
    r"set[_\- ]?cookie|cookie|auth|"
    r"authorization|bearer|credential)[\"']?"
    r"(?:\s*[:=]\s*|\s+is\s+)|\bbearer\s+)\S+")
_SECRET_SPACE_RE = re.compile(
    r"(?i)\b(token|secret|password|passwd|passphrase|pwd|otp|"
    r"hmac|passcode|private|signature|session|cookie|auth)"
    r"\s+(\S+)")
_TF_MINUTES = {"M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5,
               "M6": 6, "M10": 10, "M12": 12, "M15": 15,
               "M20": 20, "M30": 30, "H1": 60, "H2": 120,
               "H3": 180, "H4": 240, "H6": 360, "H8": 480,
               "H12": 720, "D1": 1440, "W1": 10080,
               "MN1": 43200}
# Gold-scale band: EURUSD-scale (1.08) and BTC-scale (65000)
# prices are foreign instruments relabelled gold (data9c);
# synthetic honest fixtures price gold at 100.
_GOLD_PRICE_MIN, _GOLD_PRICE_MAX = 10.0, 20000.0
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i"})
_SECRET_WORDS = {"token", "secret", "password", "passwd",
                 "passphrase", "credential", "authorization",
                 "bearer", "key", "pwd", "otp", "jwt", "mnemonic",
                 "hmac", "passcode", "private", "signature",
                 "pin"}
_SECRET_SHAPE_RE = re.compile(
    r"(?i:-----BEGIN [A-Z ]*PRIVATE KEY-----)\s*\S+"
    r"|(?:sk-live-|sk-proj-)[A-Za-z0-9_-]{6,}"
    r"|\b(?:sk-|gh[pousr]_)[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9_-]{8,}"
    r"|github_pat_[A-Za-z0-9_]{8,}"
    r"|AKIA[0-9A-Z]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|(?i:\bbasic\s+[A-Za-z0-9+/]{8,}={0,2})"
    r"|\b[0-9]{6,}:[A-Za-z0-9_-]{25,}\b")


def _decode_encoded(text: str) -> str:
    """Percent/entity-encoded spellings are the same text:
    %74oken / &#116;oken / token%3D... (data9c)."""
    text = re.sub(
        r"\\u([0-9a-fA-F]{4})",
        lambda m: chr(int(m.group(1), 16))
        if not 0xD800 <= int(m.group(1), 16) <= 0xDFFF
        else m.group(0), text)
    text = re.sub(r"\\x([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"%([0-9a-fA-F]{2})",
                  lambda m: chr(int(m.group(1), 16)), text)
    text = re.sub(r"&#x([0-9a-fA-F]+);",
                  lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"&#([0-9]+);",
                  lambda m: chr(int(m.group(1))), text)


def _fold_leet_tokens(text: str) -> str:
    """Leet/diacritic secret words fold to their plain name
    (t0ken/p@ssword/tökën); honest numbers/words untouched."""
    def _sub(m):
        token = m.group(0)
        folded = token.translate(_LEET).casefold()
        return folded if folded in _SECRET_WORDS else token
    return re.sub(r"[A-Za-z0-9@$!]+", _sub, text)



def _encoded_secret_token(token: str) -> bool:
    candidates = []
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 24:
        try:
            candidates.append(bytes.fromhex(token))
        except ValueError:
            pass
    padded = token.rstrip("=")
    padded += "=" * (-len(padded) % 4)
    try:
        candidates.append(base64.b64decode(
            padded, altchars=b"-_", validate=False))
    except (binascii.Error, ValueError):
        pass
    for raw in candidates:
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if decoded.isprintable() and (
                _SECRET_SHAPE_RE.search(decoded)
                or re.search(
                    r"(?i)(?:token|secret|password|api[_-]?key|"
                    r"hmac|passcode)\s*[:=]", decoded)):
            return True
    return False


def _restore_canonical() -> None:
    """Snapshot/restore (jrnl13b): a prior callback
    rebinding _redact_secrets to identity leaked member
    names/source paths.  Canonical globals captured at
    import (module foot) are restored at entry."""
    canonical = globals().get("_CANONICAL_GLOBALS")
    if not canonical:
        return
    for name, value in canonical.items():
        if globals().get(name) is not value and \
                globals().get(name) != value:
            globals()[name] = dict(value) \
                if type(value) is dict else value


def _redact_secrets(text: str) -> str:
    # Contact/credential shapes (jrnl13b): email, phone
    # dress, ssh public-key line, 2fa code, Digest
    # response, session cookie and seed-words tails.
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
    text = re.sub(
        r"(?i)\b(recovery|seed|backup|private)[-_ ]phrase"
        r"\b[^\n]*", r"\1 phrase=<redacted>", text)
    folded = unicodedata.normalize("NFKD", _decode_encoded(text))
    folded = "".join(
        ch for ch in folded
        if unicodedata.category(ch) not in ("Cf", "Cs")
        and not unicodedata.category(ch).startswith("M"))
    folded = _fold_leet_tokens(folded.translate(_HOMOGLYPHS))
    folded = re.sub(
        r"[A-Za-z0-9+/=_-]{12,}",
        lambda m: "<redacted>"
        if _encoded_secret_token(m.group(0)) else m.group(0),
        folded)
    folded = re.sub(
        r"(?i)\bsk[\s\-_.]*live[\s\-_.]*[A-Za-z0-9_-]{6,}",
        "<redacted>", folded)
    folded = _SECRET_SHAPE_RE.sub("<redacted>", folded)
    folded = _SECRET_SPACE_RE.sub(
        lambda m: f"{m.group(1)}=<redacted>"
        if len(m.group(2)) >= 8 and (
            any(c.isdigit() for c in m.group(2))
            or (any(c.islower() for c in m.group(2))
                and any(c.isupper() for c in m.group(2))))
        else m.group(0), folded)
    return _SECRET_TEXT_RE.sub(
        lambda m: "Bearer <redacted>"
        if "=" not in m.group(0) and ":" not in m.group(0)
        else m.group(0).split("=")[0].split(":")[0]
        + "=<redacted>", folded.translate(_HOMOGLYPHS))


def _one_line(value) -> str:
    """Stored text as one bounded, secret-free, injection-safe
    line: newline/bidi/format chars fold to spaces and a
    formula-leading field is quoted (data8c)."""
    text = _redact_secrets(str.__str__(value))
    text = " ".join("".join(
        ch if ch.isprintable() and ch not in "\u2028\u2029"
        else " " for ch in text).split())[:200]
    if text[:1] in ("=", "+", "-", "@", "#"):
        text = "'" + text
    return text


def _decoded_alias(text: str) -> str | None:
    """Whole-label encoded alias (data10c): base64/hex/
    quoted-printable ``dGltZQ==`` is the ``time`` column."""
    token = text.strip()
    candidates = []
    if "=" in token and re.search(r"=[0-9A-Fa-f]{2}", token):
        candidates.append(re.sub(
            r"=([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), token))
    if re.fullmatch(r"[0-9A-Fa-f]+", token) \
            and len(token) % 2 == 0 and len(token) >= 4:
        try:
            candidates.append(
                bytes.fromhex(token).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            pass
    if re.fullmatch(r"[A-Za-z0-9+/=_-]+", token) \
            and len(token) >= 4:
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False,
            ).decode("utf-8"))
        except (binascii.Error, ValueError, UnicodeDecodeError):
            pass
    for decoded in candidates:
        if decoded and decoded != token \
                and decoded.isprintable() \
                and re.fullmatch(r"[A-Za-z0-9_ .\-]+", decoded):
            return decoded
    return None


def _canon_label(value: str) -> str:
    """Encoded/combining/separator respellings of a column or
    symbol label are that label (journal9c): "%74ime" beside
    "time" is a duplicate column, "Spread_USD" is the spread
    column respelled, never an unrelated extra."""
    alias = _decoded_alias(str.__str__(value))
    if alias is not None:
        return _canon_label(alias)
    text = unicodedata.normalize(
        "NFKD", _decode_encoded(str.__str__(value)))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Cs")
        and not unicodedata.category(ch).startswith("M"))
    text = " ".join(
        _fold_leet_tokens(
            text.translate(_HOMOGLYPHS)).split()).casefold()
    compact = re.sub(r"[^a-z0-9]", "", text)
    # Plural/reversed/compound twins (journal10c): "times"
    # beside "time" and "usd_spread" beside "spread_usd"
    # are the same column, never an unrelated extra.
    _twins = {"times": "time", "emit": "time",
              # Alias duplicate headers (jrnl13b):
              # close_price/timestamp beside close/time
              # is a second voice, silently dropped.
              "closeprice": "close", "openprice": "open",
              "highprice": "high", "lowprice": "low",
              "timestamp": "time", "datetime": "time",
              "barclose": "close", "baropen": "open",
              "opens": "open", "highs": "high",
              "lows": "low", "closes": "close",
              "volumes": "volume", "spreads": "spread",
              "spreadusds": "spread_usd",
              "usdspread": "spread_usd",
              "tickvolumes": "tick_volume"}
    if compact in _twins:
        return _twins[compact]
    leet_compact = re.sub(
        r"[^a-z0-9]", "", text.translate(_LEET))
    for known in _REQUIRED + ("spread_usd", "tick_volume"):
        folded = known.replace("_", "")
        if compact == folded or leet_compact == folded:
            return known
    return text.replace("-", "_").replace(".", "_") \
        .replace(" ", "_")


def _plain_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if type(value).__module__.startswith("numpy"):
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _plain_number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return float.__float__(value)
    if isinstance(value, int):
        try:
            return float(int.__int__(value))
        except OverflowError:
            return None
    return finite_number(value) if type(value).__module__ \
        .startswith("numpy") else None


def load_mt5_export(export_dir: str | Path, timeframe: str) -> pd.DataFrame:
    """Load one timeframe CSV from an MT5 export directory.

    The timeframe is an exact token, never a glob ("*" read
    whatever file sorted last); duplicate/non-monotonic
    timestamps, negative/inf spread, and corrupt prices raise
    the harness as measured data."""
    _restore_canonical()
    if not isinstance(timeframe, str) \
            or not _TIMEFRAME_RE.match(timeframe) \
            or str.__str__(timeframe) not in _TF_MINUTES:
        raise ValueError(f"timeframe must be an exact token, got "
                         f"{timeframe!r}")
    if not isinstance(export_dir, (str, Path)):
        raise ValueError("export_dir must be a path")  # noqa: TRY004 - domain validation
    if isinstance(export_dir, Path) \
            and type(export_dir) is not type(Path()):
        # A Path subclass's __fspath__/parts can claim a
        # directory its stored path never named (data8c).
        raise ValueError("export_dir must be a plain path")
    timeframe = str.__str__(timeframe)
    export_dir = Path(str.__str__(export_dir)) \
        if isinstance(export_dir, str) else Path(export_dir)
    _absolute = export_dir if export_dir.is_absolute() \
        else Path.cwd() / export_dir
    if any(p.is_symlink() for p in _absolute.parents):
        raise ValueError(
            f"export dir {export_dir} is under a symlink; "
            "refusing to read through it")
    if export_dir.is_symlink():
        raise ValueError(
            f"export dir {export_dir} is a symlink; refusing "
            "to read through it")
    if not export_dir.is_dir():
        raise FileNotFoundError(f"export dir {export_dir} not found")
    # Pin the directory by fd and open the member O_NOFOLLOW
    # (data8c TOCTOU): a member swapped for a symlink/hardlink
    # between glob and open is refused on the opened inode,
    # and the header/body are read from that one fd.
    if os.name == "posix":
        # Walk every ancestor by dir fd (data10c): opening
        # the export dir by path followed an intermediate
        # ancestor swapped for a symlink after the checks.
        try:
            dir_fd = os.open("/", os.O_RDONLY
                             | getattr(os, "O_DIRECTORY", 0))
            for _part in _absolute.parts[1:]:
                _next = os.open(
                    _part, os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=dir_fd)
                os.close(dir_fd)
                dir_fd = _next
        except OSError as exc:
            raise ValueError(
                "export dir ancestor unusable/symlinked; "
                "refusing to read through it") from exc
    else:
        dir_fd = os.open(export_dir, os.O_RDONLY
                         | getattr(os, "O_DIRECTORY", 0)
                         | getattr(os, "O_NOFOLLOW", 0))
    try:
        prefix = f"mt5-{timeframe}-"
        _all = os.listdir(dir_fd)
        names = sorted(
            name for name in _all
            if name.startswith(prefix)
            and name.endswith(".csv")
            and "/" not in name)
        # Respelled duplicate members (data10c): a case/
        # suffix variant of the same timeframe export beside
        # the honest file is a second, ambiguous member —
        # silently ignoring it picked one history over the
        # other.  Other timeframes stay welcome.
        _folded_prefix = prefix.casefold()
        _respelled = [
            name for name in _all
            if name not in names
            and _redact_secrets(name).casefold().startswith(
                _folded_prefix)
            and ".csv" in name.casefold()]
        if _respelled:
            raise ValueError(
                f"multiple ambiguous mt5-{timeframe}-*.csv "
                "members (respelled duplicate present); "
                "refusing to pick one")
        if not names:
            raise FileNotFoundError(
                f"no mt5-{timeframe}-*.csv in {export_dir}")
        if len(names) > 1:
            # Two members for one timeframe is ambiguous
            # measured history (journal9c): picking the
            # lexicographically last silently discarded the
            # other export.
            raise ValueError(
                f"multiple ambiguous mt5-{timeframe}-*.csv "
                "members; refusing to pick one")
        for name in names:
            token = name[len(prefix):-len(".csv")]
            # Any letters in the tag are a symbol claim: a
            # short foreign symbol (USTEC/BTC) or a secret-
            # shaped tag is not a date tag relabelled gold.
            letters = "".join(
                ch for ch in token if ch.isalpha()).upper()
            if len(letters) >= 3 and letters not in _GOLD_TOKENS:
                # Never echo the member name: the tag itself
                # may carry the secret (data10c).
                raise ValueError(
                    "foreign symbol in a gold export dir; "
                    "refusing to relabel it")
        path = export_dir / names[-1]
        try:
            fd = os.open(names[-1],
                         os.O_RDONLY
                         | getattr(os, "O_NOFOLLOW", 0)
                         | getattr(os, "O_NONBLOCK", 0),
                         dir_fd=dir_fd)
        except OSError as exc:
            raise ValueError(
                f"{_redact_secrets(names[-1])}: export member "
                "unreadable/symlinked; refusing") from exc
        try:
            st = os.fstat(fd)
            import stat as _stat
            if not _stat.S_ISREG(st.st_mode) \
                    or st.st_nlink > 1:
                raise ValueError(
                    f"{_redact_secrets(path.name)}: hardlinked/not-regular "
                    "export file; refusing")
            if st.st_size > 512 * 1024 * 1024:
                raise ValueError(
                    f"{_redact_secrets(path.name)}: export file too large")
            with os.fdopen(os.dup(fd), newline="",
                           encoding="utf-8") as fh:
                header = next(csv.reader(fh), [])
            if len(header) != len(set(header)) or len(
                    {_canon_label(h) for h in header}) \
                    != len(header):
                raise ValueError(
                    f"{_redact_secrets(path.name)}: duplicate "
                    "columns")
            missing = [c for c in _REQUIRED if c not in header]
            if missing:
                raise ValueError(
                    f"{_redact_secrets(path.name)}: missing columns {missing}")
            # Truncated/extra-field rows (data10c): pandas
            # padded a short row with NaN and shifted an
            # extra-field row into the index; every row must
            # carry exactly the header's field count.
            os.lseek(fd, 0, os.SEEK_SET)
            with os.fdopen(os.dup(fd), newline="",
                           encoding="utf-8") as fh:
                for _row in csv.reader(fh):
                    if _row and len(_row) != len(header):
                        raise ValueError(
                            f"{_redact_secrets(path.name)}: "
                            "row field count does not match "
                            "header (truncated/extra fields)")
            os.lseek(fd, 0, os.SEEK_SET)
            with os.fdopen(os.dup(fd), newline="",
                           encoding="utf-8") as fh:
                df = pd.read_csv(fh, dtype={"time": str})
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)
    # The fd-pinned frame above is the only read: re-reading
    # by path let a swapped member load foreign bars after
    # validation (data9c TOCTOU).
    if df.empty:
        raise ValueError(f"{_redact_secrets(path.name)}: no bars")
    # Full date+time instants only: a date-only stamp guessed
    # midnight and an epoch number guessed 1970.  Extra columns
    # are dropped, never handed downstream as measured data.
    if not df["time"].map(
            lambda v: isinstance(v, str) and ":" in v).all():
        raise ValueError(f"{_redact_secrets(path.name)}: timestamps must carry a time")
    df = df[list(_REQUIRED)]
    times = pd.to_datetime(df["time"], utc=True, errors="coerce")
    # A future bar is not measured data (2099 stamps entered
    # the harness as history); one day of clock slack only.
    # A bar stamped hours ahead is not measured data
    # (data10c): two hours of clock skew, not a day.
    horizon = pd.Timestamp(
        datetime.now(timezone.utc) + timedelta(hours=2))
    if times.isna().any() or (times.dt.year < 2000).any() \
            or (times > horizon).any():
        raise ValueError(f"{_redact_secrets(path.name)}: unparseable timestamps")
    index = pd.DatetimeIndex(times)
    if index.has_duplicates:
        raise ValueError(f"{_redact_secrets(path.name)}: duplicate timestamps")
    if not index.is_monotonic_increasing:
        raise ValueError(f"{_redact_secrets(path.name)}: timestamps not increasing")
    # Bars sit on the claimed timeframe grid: off-grid
    # seconds and dense M1 bars in an H4 file are not the
    # measured history the filename claims (data9c).
    if (index.second != 0).any() \
            or (index.microsecond != 0).any():
        raise ValueError(f"{_redact_secrets(path.name)}: bars off the time grid")
    # Bar opens sit on the timeframe grid (data10c): an
    # M15 bar at :07 or an H4/D1 bar off the hour is not
    # the claimed timeframe, however regular its spacing.
    _tf = _TF_MINUTES[timeframe]
    if _tf < 60:
        _off = (index.minute % _tf != 0).any()
    elif _tf == 10080:
        _off = (index.dayofweek != 0).any() \
            or (index.hour != 0).any() \
            or (index.minute != 0).any()
    elif _tf == 43200:
        _off = (index.day != 1).any() \
            or (index.hour != 0).any() \
            or (index.minute != 0).any()
    else:
        _off = (index.minute != 0).any()
    if _off:
        raise ValueError(
            f"{_redact_secrets(path.name)}: bars off the "
            f"{timeframe} grid")
    if len(index) > 1:
        steps = np.diff(index.asi8) / 60_000_000_000
        tf_minutes = _TF_MINUTES[timeframe]
        if np.any(steps % tf_minutes != 0):
            raise ValueError(
                f"{_redact_secrets(path.name)}: bar spacing is not {timeframe}")
    for col in ("open", "high", "low", "close", "volume",
                "real_volume", "spread"):
        series = df[col]
        if series.dtype == bool \
                or not pd.api.types.is_numeric_dtype(series):
            raise ValueError(f"{_redact_secrets(path.name)}: {col} must be numeric")
        values = series.to_numpy(dtype=float, copy=True)
        if not np.all(np.isfinite(values)):
            raise ValueError(f"{_redact_secrets(path.name)}: {col} not finite")
        if col in ("open", "high", "low", "close") \
                and (np.any(values < _GOLD_PRICE_MIN)
                     or np.any(values > _GOLD_PRICE_MAX)):
            # Epsilon / foreign-scale prices are not gold.
            raise ValueError(f"{_redact_secrets(path.name)}: {col} out of band")
        if col in ("volume", "real_volume", "spread") \
                and np.any(values != np.round(values)):
            raise ValueError(
                f"{_redact_secrets(path.name)}: {col} is fractional — "
                "counts/points are integral")
        if col in ("volume", "real_volume") \
                and (np.any(values < 0) or np.any(values > 1e15)):
            raise ValueError(f"{_redact_secrets(path.name)}: {col} out of band")
        if col == "volume" and np.any(values == 0):
            # No ticks, no bar (data10c): a zero-volume bar
            # is fabricated history, not a measured close.
            raise ValueError(
                f"{_redact_secrets(path.name)}: volume is zero")
        # Spread in points: gold medians 240; 1e15 points is
        # $1e12/oz of fabricated friction, not a measurement.
        if col == "spread" and (np.any(values < 0)
                                or np.any(values > 1e6)):
            raise ValueError(f"{_redact_secrets(path.name)}: {col} out of band")
    o, h, lo, c = (df[k].to_numpy(dtype=float, copy=True)
                   for k in ("open", "high", "low", "close"))
    if np.any(h < lo) or np.any(o < lo) or np.any(o > h) \
            or np.any(c < lo) or np.any(c > h):
        raise ValueError(f"{_redact_secrets(path.name)}: OHLC geometry impossible")
    if np.any(h - lo > c):
        # A range wider than the price itself is foreign/
        # corrupt dressing (data10c), not a gold bar.
        raise ValueError(
            f"{_redact_secrets(path.name)}: bar range absurd")
    df = df.rename(columns={"volume": "tick_volume"})
    df.index = index
    df = df.drop(columns=["time"])
    df = df.assign(
        spread_usd=df["spread"] * XAUUSD_POINT_USD)
    if not np.all(np.isfinite(df["spread_usd"].to_numpy(dtype=float))):
        raise ValueError(f"{_redact_secrets(path.name)}: spread_usd not finite")
    df.attrs["source"] = _redact_secrets(str(path))
    df.attrs["timeframe"] = timeframe
    df.attrs["symbol"] = "XAUUSD"
    return df


# Closed skip-reason vocabulary for
# samples_from_candidates_detailed: every skipped
# candidate increments exactly one reason (first match
# in check order), so sum(reasons.values()) is the
# aggregate skip count and no skip is unaccounted.
# Bars-level causes (foreign_bars / ambiguous_spread)
# count once per readable candidate they block.
# Unreadable/aliased candidates count junk_candidate /
# duplicate_object even on bad bars: property reads and
# identity dedupe precede the bars checks.
CANDIDATE_SKIP_REASONS = (
    "duplicate_object",
    "foreign_bars",
    "ambiguous_spread",
    "invalid_candidate",
    "wrong_side_stop",
    "invalid_risk",
    "open_mark",
    "data_end_mark",
    "unstamped",
    "partial_or_junk_stamp",
    "incoherent_stamp",
    "invalid_gross",
    "invalid_signal_index",
    "invalid_spread",
    "duplicate_sample_id",
    "junk_candidate",
)


def samples_from_candidates_detailed(
        candidates, bars: pd.DataFrame,
        _vocab=CANDIDATE_SKIP_REASONS,
        ) -> tuple[list[TradeSample], dict[str, int]]:
    """Adapt playbook candidates to TradeSamples.

    Returns ``(samples, skip_reasons)`` where
    ``skip_reasons`` maps every name in
    ``CANDIDATE_SKIP_REASONS`` to its count (zero when
    none).  ``bars`` is the frame the candidates were
    scanned on (entry/exit indices address it).
    Junk candidates are skipped and counted by reason —
    one corrupt candidate never aborts the batch, a
    negative index never wraps to the last bar, and a
    negative measured spread never fabricates a
    profitable r_net.  A candidate failing several
    checks counts once, under the first check it fails
    (check order is the precedence order).

    ``outcome.r_net`` is NET, not gross: playbook
    simulators already charged their own friction (QM
    $0.24/risk, v2 banked-fraction-scaled cost on a
    buffered denominator, configurable spreads).
    Storing it as ``TradeSample.r_gross`` made
    ``TradeSample.r_net`` subtract friction a second time.

    Gross comes only from the producer stamp:
    ``r_gross`` / ``r_risk_usd`` / ``precharged_spread_usd``
    per trade, coherence
    ``r_net == r_gross - precharged/r_risk_usd`` verified
    tight, gross move converted exactly
    (``r_gross * r_risk_usd / risk``).  There is no caller
    scalar: a flat restore is exact only when charge,
    denominator, closedness and rounding all align, which
    the adapter cannot verify — unstamped, partial-stamp
    and incoherent-stamp candidates skip, counted, never
    guessed.  Open/truncated outcomes (``open`` /
    ``data_end`` marks, never exited) skip regardless of
    stamp: minting them as closed samples charges full
    spread for a trade that never exited.

    Declared normalization: the harness charges ONE
    measured round-trip spread.  Producer per-leg extra
    friction (v2/ladder banked legs) is normalized away,
    not carried — measured=flat reproduces producer
    r_net only for single-charge producers.  Sample R is
    gross-USD over signal-geometry risk
    |entry_ref-invalidation|, which differs from producer
    R on buffered/fill denominators (v2 samples read
    larger); cross-playbook R mixes denominators by
    construction, named here, not hidden.
    """
    if type(bars) is not pd.DataFrame \
            or type(bars.index) is not pd.DatetimeIndex \
            or bars.index.tz is None or bars.index.hasnans \
            or bars.index.has_duplicates \
            or not bars.index.is_monotonic_increasing \
            or bars.columns.duplicated().any() \
            or (len(bars) and (
                bars.index.min() < pd.Timestamp(
                    "1980-01-01", tz="UTC")
                or bars.index.max() > pd.Timestamp(
                    datetime.now(timezone.utc)
                    + timedelta(days=1)))):
        raise ValueError(
            "bars must be a DataFrame with a valid DatetimeIndex")
    if not isinstance(candidates, (list, tuple)):
        raise ValueError("candidates must be a list")  # noqa: TRY004 - domain validation
    # Stored entries only (an evil list subclass's iterator
    # mints candidates never stored), bounded (data8c).
    candidates = list.copy(candidates) \
        if isinstance(candidates, list) \
        else list(tuple.__getitem__(candidates, slice(None)))
    if len(candidates) > 1_000_000:
        raise ValueError("too many candidates")
    # Snapshot index/spread BEFORE any candidate property
    # runs: a candidate mutating bars mid-scan (aliasing)
    # cannot rewrite the decision time or measured spread
    # of its own sample.  Copies, never in-place writes
    # into possibly read-only CoW arrays.
    stamps = tuple(bars.index)
    spread_values = bars["spread_usd"].to_numpy(
        dtype=object, copy=True) \
        if "spread_usd" in bars.columns else None
    _sym = bars.attrs.get("symbol") if hasattr(bars, "attrs") \
        else None
    foreign = _sym is not None and (
        not isinstance(_sym, str)
        or _canon_label(_sym).upper().replace(" ", "")
        not in _GOLD_TOKENS)
    # Foreign-scale price columns (journal10c): EURUSD-scale
    # closes under a gold attrs symbol are not gold bars,
    # however gold-scale the candidate's entry claims to be.
    for _col in bars.columns:
        if not isinstance(_col, str) or _canon_label(_col) \
                not in ("open", "high", "low", "close"):
            continue
        for _v in bars[_col].to_numpy(dtype=object, copy=True):
            _num = _plain_number(_v)
            if _num is None or not _GOLD_PRICE_MIN <= _num \
                    <= _GOLD_PRICE_MAX:
                foreign = True
                break
    samples: list[TradeSample] = []
    # _vocab is captured at def time, never re-read
    # from module globals: a candidate property
    # rebinding CANDIDATE_SKIP_REASONS mid-scan
    # cannot shrink the next call's dict.
    skip_reasons = {r: 0 for r in _vocab}
    seen_ids: set[str] = set()
    seen_objects: set[int] = set()
    has_spread = spread_values is not None
    # A respelled/duplicate spread column is ambiguous
    # friction (journal9c): minting spread=None samples
    # silently zero-costed them downstream.
    _spread_cols = [
        c for c in bars.columns
        if isinstance(c, str) and _canon_label(c) == "spread_usd"]
    ambiguous_spread = len(_spread_cols) > 1 or (
        bool(_spread_cols) and not has_spread)
    for cand in candidates:
        if id(cand) in seen_objects:
            # One aliased candidate object xN is one sample,
            # however its flipping properties respell it
            # (journal9c).
            skip_reasons["duplicate_object"] += 1
            continue
        seen_objects.add(id(cand))
        try:
            outcome = cand.outcome
            sig = outcome.signal
            entry_i = _plain_int(outcome.entry_index)
            exit_i = _plain_int(outcome.exit_index)
            direction = _plain_int(sig.direction)
            entry_ref = _plain_number(sig.entry_ref)
            invalidation = _plain_number(sig.invalidation)
            # NET of the producer's flat precharge (see
            # docstring) — gross is restored below, once
            # risk is known; never stored as-is.
            r_net_in = _plain_number(outcome.r_net)
            # Producer stamp read ONCE (flipping property):
            # raw presence decides stamped vs legacy; plain
            # values decide coherence below.
            _pg_raw = getattr(outcome, "r_gross", None)
            _pr_raw = getattr(outcome, "r_risk_usd", None)
            _pp_raw = getattr(
                outcome, "precharged_spread_usd", None)
            stamped = (_pg_raw is not None
                       or _pr_raw is not None
                       or _pp_raw is not None)
            prod_gross = _plain_number(_pg_raw)
            prod_risk = _plain_number(_pr_raw)
            prod_pre = _plain_number(_pp_raw)
            # Read once with the other outcome facts: a
            # flipping exit_reason must not validate closed
            # and export open (or the reverse).
            exit_reason_raw = outcome.exit_reason
            if isinstance(exit_reason_raw, str):
                # Plain value, like playbook: a str subclass
                # with a lying __eq__ must not mint an open
                # mark as a closed sample (or vice versa).
                exit_reason_raw = str.__str__(exit_reason_raw)
            playbook = cand.playbook
            if isinstance(playbook, str):
                playbook = str.__str__(playbook)
            if foreign:
                skip_reasons["foreign_bars"] += 1
                continue
            if ambiguous_spread:
                skip_reasons["ambiguous_spread"] += 1
                continue
            if entry_i is None or exit_i is None \
                    or not (0 <= entry_i <= exit_i < len(stamps)) \
                    or direction not in (1, -1) \
                    or entry_ref is None \
                    or not _GOLD_PRICE_MIN <= entry_ref \
                    <= _GOLD_PRICE_MAX \
                    or invalidation is None \
                    or not _GOLD_PRICE_MIN <= invalidation \
                    <= _GOLD_PRICE_MAX \
                    or r_net_in is None \
                    or not math.isfinite(r_net_in) \
                    or abs(r_net_in) > 1e6 \
                    or not isinstance(playbook, str) \
                    or not playbook.strip() \
                    or len(playbook) > 200 \
                    or playbook[:1] in "=+-@#|<>()[]`" \
                    or any(not ch.isprintable()
                           or ch in "\u2028\u2029|<>()[]`"
                           for ch in playbook) \
                    or (isinstance(playbook, str)
                        and _redact_secrets(playbook)
                        != playbook):
                skip_reasons["invalid_candidate"] += 1
                continue
            # Stop side: a long's invalidation sits BELOW entry,
            # a short's ABOVE.  abs() priced a wrong-side stop as
            # honest risk and minted samples no simulator ran.
            if (direction == 1 and not invalidation < entry_ref) \
                    or (direction == -1
                        and not invalidation > entry_ref):
                skip_reasons["wrong_side_stop"] += 1
                continue
            risk = abs(entry_ref - invalidation)
            # Sub-point risk (epsilon) prices friction at
            # spread/epsilon — a fabricated sample, not a trade.
            if risk < 0.001 or not math.isfinite(risk) \
                    or risk > 1e7 or risk > 0.5 * entry_ref:
                skip_reasons["invalid_risk"] += 1
                continue
            # Restore gross so TradeSample.r_net charges
            # the measured/bundle friction exactly once.
            # Equality captured once per name: a non-str
            # exit_reason with a flipping __eq__ cannot
            # validate as one mark and attribute as the
            # other (or raise on the second comparison).
            _is_open = bool(exit_reason_raw == "open")
            _is_data_end = not _is_open and bool(
                exit_reason_raw == "data_end")
            if _is_open or _is_data_end:
                # Never exited: a mark, not a closed sample,
                # however honest its stamp.
                skip_reasons[
                    "open_mark" if _is_open
                    else "data_end_mark"] += 1
                continue
            if not stamped:
                # Gross unknown: never restore a guessed
                # universal charge ($0.24 is QM parity only).
                skip_reasons["unstamped"] += 1
                continue
            if prod_gross is None or prod_risk is None \
                    or prod_pre is None \
                    or not math.isfinite(prod_gross) \
                    or not math.isfinite(prod_risk) \
                    or not math.isfinite(prod_pre):
                # Stamp present but incomplete or non-plain
                # (bool/NaN/junk type): distinct from a
                # complete stamp that fails coherence.
                skip_reasons["partial_or_junk_stamp"] += 1
                continue
            if abs(prod_gross) > 1e6 \
                    or not 0.001 <= prod_risk <= entry_ref \
                    or not 0 <= prod_pre <= 100.0 \
                    or abs(prod_gross * prod_risk) \
                    > 2.0 * entry_ref \
                    or abs(r_net_in - (prod_gross
                                       - prod_pre
                                       / prod_risk)) \
                    > 1e-9 + 1e-9 * max(
                        1.0, abs(prod_gross), abs(r_net_in),
                        prod_pre / prod_risk):
                # Junk/incoherent stamp (precharge cap 100
                # stated: costlier producers skip, counted):
                # corrupt facts skip, never guessed over.
                skip_reasons["incoherent_stamp"] += 1
                continue
            # Gross move (USD/oz) is denominator-free;
            # re-express on the adapter risk exactly.
            r_gross = prod_gross * prod_risk / risk
            if not math.isfinite(r_gross) or abs(r_gross) > 1e6 \
                    or (r_gross != 0 and abs(r_gross) < 1e-12):
                skip_reasons["invalid_gross"] += 1
                continue
            # Signal causality + decision_ts: the decision was
            # made at the signal bar.  A signal index after the
            # entry bar decided with future bars; a junk index
            # is not a decision time.  Candidates carrying no
            # signal index (legacy fixtures) decide at entry.
            decision_i = entry_i
            if hasattr(sig, "index"):
                sig_i = _plain_int(sig.index)
                if sig_i is None or not 0 <= sig_i <= entry_i:
                    skip_reasons["invalid_signal_index"] += 1
                    continue
                decision_i = sig_i
            spread = None
            if has_spread:
                spread = _plain_number(spread_values[entry_i])
                # Zero measured spread is unrecorded friction
                # (data10c), never a zero-cost sample.
                # Points-scale spread (240) relabelled USD
                # is foreign-scale friction (journal10c);
                # gold spread is cents-to-dollars, never
                # hundreds of dollars an ounce.
                if spread is None or not 0 < spread <= 50.0:
                    skip_reasons["invalid_spread"] += 1
                    continue
            sample_id = f"{re.sub(r'[^a-z0-9]', '', _canon_label(playbook))}-{entry_i}"
            if sample_id in seen_ids:
                skip_reasons["duplicate_sample_id"] += 1
                continue
            sample = TradeSample(
                sample_id=sample_id,
                playbook=playbook,
                direction=direction,
                decision_ts=stamps[decision_i].to_pydatetime(),
                outcome_ts=stamps[exit_i].to_pydatetime(),
                r_gross=r_gross,
                risk_usd=risk,
                entry_index=entry_i,
                exit_index=exit_i,
                exit_reason=_one_line(exit_reason_raw)
                if isinstance(exit_reason_raw, str) else "",
                spread_usd=spread)
        except Exception:  # noqa: BLE001 - junk candidate = skip
            skip_reasons["junk_candidate"] += 1
            continue
        seen_ids.add(sample.sample_id)
        samples.append(sample)
    samples.sort(key=lambda s: (s.decision_ts, s.sample_id))
    return samples, skip_reasons


def samples_from_candidates(
        candidates, bars: pd.DataFrame,
        ) -> tuple[list[TradeSample], int]:
    """Aggregate-count wrapper over the detailed adapter.

    Returns ``(samples, skipped)`` with ``skipped`` the
    plain-int sum of the per-reason counts — the
    historical contract, unchanged.  Callers that need
    to know WHY candidates dropped (unstamped producer
    vs open marks vs junk) use
    ``samples_from_candidates_detailed``; an aggregate
    alone cannot tell a wiped population from a clean
    one.
    """
    samples, skip_reasons = samples_from_candidates_detailed(
        candidates, bars)
    return samples, sum(skip_reasons.values())


# Canonical snapshot (jrnl13b) for _restore_canonical:
# vocabularies/thresholds and the redactor/formatter
# functions themselves, captured once at import.
_CANONICAL_GLOBALS = {
    _name: (dict(_value) if type(_value) is dict else _value)
    for _name, _value in list(globals().items())
    if (_name.isupper() or _name.startswith("_"))
    and (type(_value) in (str, int, float, bool, tuple,
                          frozenset, re.Pattern, dict, set)
         or callable(_value))
    and not _name.startswith("__")}
