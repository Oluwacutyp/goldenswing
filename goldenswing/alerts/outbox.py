"""Offline outbox: where alerts go when a channel has no credentials.

Writes, per alert and channel: ``<alert_id>.<channel>.png`` (chart),
``<alert_id>.<channel>.txt`` (thesis text) and ``<alert_id>.json``
(shared metadata, written once).  Files state plainly in their header
that they were NOT sent.

Hardening contract: alert_id/channel are sanitized to a safe
filename alphabet so writes stay confined to the outbox; symlink
targets are refused, never followed; a duplicate id must be
consistent with what is already on disk or it is refused (a corrupt
meta is replaced with the true meta when the rest agrees); meta is
strict JSON (non-finite numerics are null, never bare NaN/Infinity);
and every payload is validated/built before anything is written, so
junk never leaves partial files.
"""
from __future__ import annotations

import itertools
import json
import os
import re
import threading
import unicodedata
from pathlib import Path, PosixPath, WindowsPath

from .model import (
    Alert,
    clean_multiline_text,
    direction_value,
    exact_datetime,
    exact_int,
    exact_str,
    finite_number,
    price_number,
    redact_alert_secrets,
    safe_filename_component,
    score_number,
    single_line_text,
    snapshot_bytes,
)

DEFAULT_OUTBOX = Path(__file__).resolve().parents[2] / "data" / "alert_outbox"

#: Caps: a meta file / payload beyond these is junk or corrupt,
#: never parsed or written whole.  Real alert metas are ~1KB.
_MAX_META_BYTES = 262_144
_MAX_FACTORS = 256
_MAX_TARGETS = 256
_MAX_TEXT_CHARS = 1_000_000
_MAX_CHART_BYTES = 50_000_000

#: Serializes preflight+write: two concurrent same-id writes with
#: different text both passed preflight and one silently lost.
_WRITE_LOCK = threading.Lock()


def _safe(obj, name, default=None):
    """getattr surviving a raising property on a duck-typed alert."""
    try:
        return getattr(obj, name, default)
    except Exception:  # noqa: BLE001 — raising property = missing
        return default


#: The real environ type, captured before any seam can swap
#: ``os.environ`` for a mapping whose get() invents authority.
_ENVIRON_TYPE = type(os.environ)
_MAX_ENV_ROWS = 16384


def _stored_env() -> dict | None:
    """One snapshot of the STORED environ rows (config8b),
    or None when the environ shape is unreadable.

    The alerts surface read its authority config (bot token,
    owner chat, SMTP host/recipient/password, outbox, bot
    username, alert recipients) through raw ``os.environ.get``
    long after config6b/7b moved the runner to stored rows: a
    lying/flipping get() armed Telegram LIVE to an attacker
    token/chat and email LIVE to an attacker host, and a
    raising get() crashed construction.  Stored rows are the
    truth; the get() seam is never invoked.  The real
    os.environ reads through items(); any other mapping shape
    is unreadable (None — callers fail closed, which is not
    the same as an honestly absent var), never a crash.
    config9b: a forged BaseException from an evil key's
    ``__hash__`` during the copy (KeyboardInterrupt/SystemExit
    dressed as a dying collaborator) is unreadable too — it
    crashed construction and the poll loop with it."""
    env = os.environ
    try:
        if isinstance(env, dict):
            if dict.__len__(env) > _MAX_ENV_ROWS:
                return None
            return dict(dict.items(env))
        if type(env) is _ENVIRON_TYPE:
            rows = dict(env.items())
            return rows if len(rows) <= _MAX_ENV_ROWS else None
    except BaseException:  # noqa: BLE001 — unreadable env
        return None
    return None


def _same_env_value(a, b) -> bool:
    """Duplicate values agree, judged on stored text/scalars —
    never an evil ``__eq__`` claiming two authorities are one."""
    if isinstance(a, str) and isinstance(b, str):
        return exact_str(a) == exact_str(b)
    if type(a) in (int, float, bool, bytes, type(None)) \
            and type(a) is type(b):
        return a == b
    return a is b


_SNAPSHOT_UNSET = object()

#: config10b: synonym / compound / plural spellings a human
#: operator or another loader reads as the SAME authority
#: var.  A non-blank synonym countermanding the canonical
#: value (or standing alone) is ambiguous authority — the
#: caller fails closed, exactly like a case-variant twin —
#: never a silent pick of the canonical side while another
#: read of the env arms a different token/chat/host.  An
#: agreeing or blank synonym is honest duplicate config.
#: Owner-id and mirror-id spellings are NOT here: they name
#: related-but-distinct slots (group chat + owner user is
#: honest) and are judged semantically below.
_ENV_SYNONYMS = {
    "GS_TELEGRAM_BOT_TOKEN": (
        "GS_TELEGRAM_TOKEN", "GS_BOT_TOKEN",
        "GS_TELEGRAM_BOT_TOKENS", "GS_TELEGRAM_TOKENS",
        "GS_TELEGRAM_API_TOKEN", "GS_TELEGRAM_ACCESS_TOKEN",
        "GS_TELEGRAM_AUTH_TOKEN", "GS_TELEGRAM_BOT_API_TOKEN",
        "GS_TELEGRAM_BOT_SECRET"),
    "GS_TELEGRAM_CHAT_ID": (
        "GS_TELEGRAM_CHAT_IDS", "GS_TELEGRAM_OWNER_CHAT_ID",
        "GS_OWNER_CHAT_ID", "GS_TELEGRAM_CHAT",
        "GS_TELEGRAM_OWNER_CHAT"),
    "GS_TELEGRAM_ALERT_CHAT_IDS": (
        "GS_TELEGRAM_ALERT_CHAT_ID",
        "GS_TELEGRAM_ALERT_RECIPIENTS",
        "GS_TELEGRAM_RECIPIENT_IDS",
        "GS_TELEGRAM_EXTRA_CHAT_IDS", "GS_ALERT_CHAT_IDS",
        "GS_TELEGRAM_MIRROR_IDS"),
    "GS_TELEGRAM_BOT_USERNAME": (
        "GS_BOT_USERNAME", "GS_TELEGRAM_USERNAME",
        "GS_TELEGRAM_BOT_USERNAMES", "GS_TELEGRAM_BOT_NAME"),
    "GS_SMTP_HOST": (
        "GS_SMTP_SERVER", "GS_SMTP_HOSTS", "GS_SMTP_HOSTNAME",
        "GS_MAIL_HOST", "GS_MAIL_SERVER", "GS_EMAIL_HOST"),
    "GS_SMTP_PORT": (
        "GS_SMTP_PORTS", "GS_MAIL_PORT", "GS_EMAIL_PORT"),
    "GS_SMTP_USER": (
        "GS_SMTP_USERNAME", "GS_SMTP_LOGIN", "GS_SMTP_USERS",
        "GS_MAIL_USER", "GS_MAIL_USERNAME", "GS_EMAIL_USER"),
    "GS_SMTP_PASSWORD": (
        "GS_SMTP_PASSWD", "GS_SMTP_PASS", "GS_SMTP_PWD",
        "GS_SMTP_PASSWORDS", "GS_SMTP_SECRET",
        "GS_MAIL_PASSWORD", "GS_EMAIL_PASSWORD"),
    "GS_ALERT_EMAIL_TO": (
        "GS_ALERT_EMAIL_RECIPIENT", "GS_EMAIL_TO",
        "GS_ALERT_EMAIL_TOS", "GS_SMTP_RECIPIENT",
        "GS_MAIL_TO", "GS_ALERT_RECIPIENT_EMAIL"),
    "GS_ALERT_OUTBOX": (
        "GS_ALERT_OUTBOX_DIR", "GS_ALERT_OUTBOX_PATH",
        "GS_OUTBOX", "GS_OUTBOX_DIR", "GS_TELEGRAM_OUTBOX"),
}

#: Owner-user spellings (config10b): judged against the
#: sender chat semantically — the mirror named here, or a
#: second positive owner beside a DM chat, countermands.
_OWNER_SYNONYMS = (
    "GS_TELEGRAM_OWNER_ID", "GS_OWNER_ID",
    "GS_TELEGRAM_OWNER_USER_ID", "GS_OWNER_USER_ID",
    "GS_TELEGRAM_USER_ID")

#: Mirror-recipient spellings (config10b): judged against
#: the effective extra recipients semantically.
_MIRROR_SYNONYMS = (
    "GS_TELEGRAM_MIRROR_ID", "GS_MIRROR_ID",
    "GS_TELEGRAM_MIRROR_CHAT_ID", "GS_MIRROR_CHAT_ID",
    "GS_TELEGRAM_MIRROR_RECIPIENT_ID")

_MIRROR_ID = "8858363750"


def _key_kind(key, name: str):
    """``"exact"`` / ``"dressed"`` / None for an environ key
    naming ``name``.  Length is judged on the stored value
    before any copy (config10b: a huge dressed key was
    copied whole per authority read)."""
    if type(key) is str:
        if len(key) == len(name) and key.isascii() \
                and key.upper() == name:
            return "exact"
    elif isinstance(key, str):
        if str.__len__(key) == len(name):
            stored = exact_str(key)
            if stored is not None and stored.isascii() \
                    and stored.upper() == name:
                return "dressed"
    elif type(key) is bytes and len(key) == len(name) \
            and key.isascii() \
            and key.upper() == name.encode("ascii"):
        return "dressed"
    return None


def _blank_env_value(value) -> bool:
    text = exact_str(value) if isinstance(value, str) else None
    return text is not None and not text.strip()


def _canon_id_text(value):
    """Canonical telegram-id text for synonym agreement, or
    None: respellings (``+0885...``) name the same id."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if int.bit_length(value) > 64:
            return None
        exact = int.__int__(value)
        return str(exact) if exact else None
    text = exact_str(value) if isinstance(value, str) else None
    if text is None or len(text) > 64:
        return None
    text = text.strip()
    sign = ""
    if text[:1] in ("+", "-"):
        sign, text = text[0], text[1:]
    if not text or not all("0" <= c <= "9" for c in text):
        return None
    digits = text.lstrip("0")
    if not digits or len(digits) > 19:
        return None
    return ("-" if sign == "-" else "") + digits


def _synonym_agrees(name: str, canonical, synonym) -> bool:
    if _same_env_value(canonical, synonym):
        return True
    if name in ("GS_TELEGRAM_CHAT_ID",
                "GS_TELEGRAM_ALERT_CHAT_IDS"):
        # Id spellings / list separators are not a second
        # authority when they name the same recipients.
        def _ids(value):
            text = exact_str(value) \
                if isinstance(value, str) else None
            if text is None or len(text) > 65536:
                single = _canon_id_text(value)
                return {single} if single else None
            out = set()
            for chunk in re.split(r"[,;\s]+", text.strip()):
                if chunk:
                    canon = _canon_id_text(chunk)
                    if canon is None:
                        return None
                    out.add(canon)
            return out
        left, right = _ids(canonical), _ids(synonym)
        return left is not None and left == right
    if name in ("GS_TELEGRAM_BOT_USERNAME", "GS_SMTP_HOST",
                "GS_SMTP_USER", "GS_ALERT_EMAIL_TO"):
        # Case is spelling, not authority, for these slots.
        left = exact_str(canonical) \
            if isinstance(canonical, str) else None
        right = exact_str(synonym) \
            if isinstance(synonym, str) else None
        return left is not None and right is not None \
            and left.strip().casefold() \
            == right.strip().casefold()
    return False


def _env_authority(name: str, snapshot=_SNAPSHOT_UNSET):
    """``(value, ambiguous, present)`` for an authority var.

    Windows env names are case-insensitive (config7b): a lone
    lowercase spelling is the same var, and case-variant
    duplicates with DIFFERENT values are ambiguous authority —
    the caller fails closed, never a silent pick of the
    exact-case side.  Keys must be exact ASCII str: a
    homoglyph / zero-width / padded / encoded (percent,
    entity, base64, hex, rot13, reversed, leet, small-caps,
    double-encoded) key names nobody, and a dotless-ı key
    whose upper() folds to the var name is a respelling, not
    the var.  config9b: a TYPE-DRESSED twin whose stored
    text IS the var name — a str-subclass key with eq lying
    False so both rows coexist, or a bytes key — is a second,
    contradictory read of the same var: ambiguous, fail
    closed, never silently ignored beside the exact row (and
    a lone dressed token is configured-but-invalid, not
    absent).  config10b: a synonym/compound/plural key
    (``_ENV_SYNONYMS``) with a non-blank value countermanding
    the canonical var — or standing alone — is the same
    ambiguity in readable English; agreeing/blank synonyms
    stay live."""
    rows = _stored_env() if snapshot is _SNAPSHOT_UNSET \
        else snapshot
    if rows is None:
        return None, True, False   # unreadable: fail closed
    synonyms = _ENV_SYNONYMS.get(name, ())
    values = []
    synonym_values = []
    dressed = False
    for key, val in rows.items():
        kind = _key_kind(key, name)
        if kind == "exact":
            values.append(val)
            continue
        if kind == "dressed":
            dressed = True
            continue
        for synonym in synonyms:
            kind = _key_kind(key, synonym)
            if kind == "exact":
                if not _blank_env_value(val):
                    synonym_values.append(val)
                break
            if kind == "dressed":
                dressed = True
                break
    if dressed:
        return None, True, True
    if synonym_values and (not values or any(
            not _synonym_agrees(name, values[0], synonym)
            for synonym in synonym_values)):
        return None, True, True
    if not values:
        return None, False, False
    if any(not _same_env_value(values[0], v) for v in values[1:]):
        return None, True, True
    return values[0], False, True


def _env_named_values(snapshot, names):
    """``(non-blank values, dressed)`` for exact environ keys
    naming any of ``names`` in a construction snapshot.
    Unreadable snapshot names nobody (explicit config keeps
    the path it always had)."""
    if snapshot is None:
        return [], False
    values = []
    dressed = False
    for key, val in snapshot.items():
        for name in names:
            kind = _key_kind(key, name)
            if kind == "exact":
                if not _blank_env_value(val):
                    values.append(val)
                break
            if kind == "dressed":
                dressed = True
                break
    return values, dressed


def _owner_synonym_countermand(snapshot, chat_id) -> bool:
    """config10b: the env as a whole must not claim the
    mirror (or a second positive owner beside a DM chat) as
    command authority while the sender treats it as
    receive-only.  Group chat + one distinct positive owner
    user is honest; junk owner spellings name nobody (the
    runner gate already reads them unset)."""
    values, dressed = _env_named_values(
        snapshot, _OWNER_SYNONYMS)
    if dressed:
        return True
    owners = set()
    for value in values:
        canon = _canon_id_text(value)
        if canon is None or canon.startswith("-"):
            continue
        if canon == _MIRROR_ID:
            return True
        owners.add(canon)
    if len(owners) > 1:
        return True
    chat = _canon_id_text(chat_id)
    return bool(owners and chat is not None
                and not chat.startswith("-")
                and owners != {chat})


def _mirror_synonym_countermand(snapshot, recipients) -> bool:
    """config10b: a mirror-id spelling naming somebody
    outside the effective extra recipients (or junk) was
    ignored while signals mirrored to the default — the
    mirror leg fails closed instead."""
    values, dressed = _env_named_values(
        snapshot, _MIRROR_SYNONYMS)
    if dressed:
        return True
    for value in values:
        canon = _canon_id_text(value)
        if canon is None or canon not in recipients:
            return True
    return False


#: Secret dress (config10b): compound labels
#: (``smtp_password=``, ``refresh_token=``,
#: ``client_secret=`` — no word boundary inside a compound
#: name), bare ``session=``/``sid=``/``pwd=``/``pass=``,
#: leet labels (``p@ssw0rd=``, ``s3cret=``, ``t0ken=``),
#: Basic/Digest auth blobs and cookie headers rode error
#: detail / mail body verbatim.  Strong labels keep the
#: historical space/``is`` separator (``password is X``);
#: weak labels (pass/session/auth/...) require ``:``/``=``
#: so honest prose ("session open") is not redacted whole.
#: Glued/underscored session compounds (``sessionid X``,
#: ``session_token X`` — battery66) are strong like every
#: other credential vocabulary in the tree; the two-word
#: "session id 1" diagnostic stays weak (``:``/``=`` only).
_STRONG_LABEL = (
    r"(?:access[\s_-]?token|api[\s_-]?(?:key|token|secret)"
    r"|secret[\s_-]?key|private[\s_-]?(?:key|token)"
    r"|session[_-]?(?:id|token|key)"
    r"|seed[\s_-]?phrase|recovery[\s_-]?phrase"
    r"|auth[\s_-]?code|passkey|mnemonic|passphrase"
    r"|passcode|password|passwd|credentials?|cookie"
    r"|token|secret|otp|totp|iban|cvv"
    r"|p[@a4]ssw[o0]rd|p[@a4]sswd|s[e3]cr[e3]t"
    r"|t[o0]k[e3]n|c[o0]{2}kie)")
_WEAK_LABEL = (
    r"(?:session[\s_-]?(?:id|token|key)|session|sid|jwt"
    r"|authorization|auth|pwd|pass"
    r"|s[e3]ss[i1][o0]n|[@a]uth)")
_SECRET_SHAPE_RE = re.compile(
    r"(?:[A-Za-z0-9]+[._-])*" + _STRONG_LABEL
    + r"s?(?:[._-][A-Za-z0-9]+)*"
    r"\s*(?:[:=]|=>|->|\bis\b|\s)\s*"
    r"(?:(?:Bearer|Basic|Digest)\s+)?"
    r"(?:\"[^\"]*\"|'[^']*'|\S+)"
    r"|(?:[A-Za-z0-9]+[._-])*" + _WEAK_LABEL
    + r"s?(?:[._-][A-Za-z0-9]+)*"
    r"\s*(?:[:=]|=>|->)\s*"
    r"(?:(?:Bearer|Basic|Digest)\s+)?"
    r"(?:\"[^\"]*\"|'[^']*'|\S+)"
    r"|\b(?:Bearer|Basic|Digest)\s+[A-Za-z0-9._~+/=-]{4,}"
    r"|\b\d{5,}:[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|xox[baprs]-)"
    r"[A-Za-z0-9_-]{8,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|(?:[A-Za-z0-9]+[._-])+key"
    r"\s*(?:[:=]|\bis\b)\s*\S+", re.IGNORECASE)


# perf20c trigger prefilter: every _SECRET_SHAPE_RE
# alternative implies one of these substrings in the lowered
# text (strong/weak labels incl. leet dress, bearer/basic/
# digest, provider prefixes, the key compound) or a 5+-digit
# colon run.  The shape regex backtracks its compound-label
# prefix at every word — ~1ms on a 200-char honest detail —
# while the trigger scans are plain substring searches.
# IGNORECASE also folds ſ/ı/İ into label letters a lowered
# substring check would miss (K lowers to k, caught), so
# those three chars void the prefilter.
_SECRET_SHAPE_TRIGGERS = (
    "tok", "t0k", "api", "secr", "s3cr", "private", "sess",
    "s3ss", "phrase", "uth", "pass", "ssw", "credential", "mnem",
    "kie", "otp", "totp", "iban", "cvv", "sid", "jwt",
    "pwd", "bearer", "basic", "digest", "ghp_", "gho_",
    "ghu_", "ghs_", "ghr_", "github_pat_", "sk-", "xox",
    "akia", "key")
_DIGIT_COLON_RE = re.compile(r"\d{5,}:")


def _redact_secret_shapes(text: str) -> str:
    if "\u017f" not in text and "\u0131" not in text \
            and "\u0130" not in text:
        lowered = text.lower()
        if not any(trigger in lowered
                   for trigger in _SECRET_SHAPE_TRIGGERS) \
                and not _DIGIT_COLON_RE.search(text):
            return text
    return _SECRET_SHAPE_RE.sub("<redacted>", text)


def _usable_path(value) -> Path | None:
    # Exact Path only (tg6a): a Path subclass whose __str__/
    # __fspath__ claim a clean directory while its stored parts
    # join elsewhere is not a path this writer can confine.
    # config8b: control/bidi/format chars name a ghost
    # directory (``/tmp/<RLO>evil``) — refused, not created.
    # config9b: a huge path is junk config, never scanned or
    # created whole (real outbox paths are far under 4k).
    if type(value) in (Path, PosixPath, WindowsPath):
        text = str(value)
        if len(text) > 4096:
            return None
    else:
        text = exact_str(value)
        if text is not None and len(text) > 4096:
            return None
        if text is not None:
            text = text.strip()
    if text and text.strip() and not any(
            unicodedata.category(c) in ("Cc", "Cf") for c in text):
        return Path(text.strip()) \
            if type(value) not in (Path, PosixPath, WindowsPath) \
            else value
    return None


def resolve_outbox(explicit: str | Path | None = None,
                   _snapshot=_SNAPSHOT_UNSET) -> Path:
    """Explicit path, else ``GS_ALERT_OUTBOX``, else the default.
    Junk (non-path types, blank, NUL) falls back down the chain —
    a blank env var is not a path either (``Path("   ")`` once wrote
    alerts into a directory literally named spaces).  Ambiguous
    case-variant duplicates fail closed to the default.
    config9b: senders pass their construction snapshot so one
    construction reads the environ once — a flip between the
    authority read and this read paired one snapshot's
    token/chat with another's outbox."""
    usable = _usable_path(explicit)
    if usable is not None:
        return usable
    value, ambiguous, _present = _env_authority(
        "GS_ALERT_OUTBOX", _snapshot)
    usable = None if ambiguous else _usable_path(value)
    return usable if usable is not None else DEFAULT_OUTBOX


def _meta_number(value):
    number = finite_number(value)
    return number


def _meta_text(value):
    exact = exact_str(value)
    if exact is not None:
        value = exact[:2000]   # tg7b: never scan megabytes
    # Secret dress never writes to disk (tg11c: meta/txt
    # carried labelled secrets verbatim).
    cleaned = single_line_text(
        redact_alert_secrets(_redact_secret_shapes(
            value if isinstance(value, str) else "")),
        "", 200)
    return cleaned or None


def _bounded_sequence(value, cap):
    """Stored members, bounded (tg7b): exact_sequence copied a
    million-entry list whole before the cap refused it."""
    if isinstance(value, list):
        snap = list.__getitem__(value, slice(None, cap + 1))
    elif isinstance(value, tuple):
        snap = list(tuple.__getitem__(value, slice(None, cap + 1)))
    else:
        return None
    return snap if len(snap) <= cap else None


def _numeric_list(value, name, *, exact_len=None):
    """List/tuple of numerics -> [finite-or-None]; structural junk
    (str/dict/wrong length/non-numeric members) is refused."""
    value = _bounded_sequence(value, _MAX_TARGETS)
    if value is None:
        raise TypeError(f"alert {name} is not a list/tuple "
                        "in cap")
    if exact_len is not None and len(value) != exact_len:
        raise TypeError(
            f"alert {name} must hold exactly {exact_len} values")
    out = []
    for item in value:
        if item is None:
            out.append(None)
        elif isinstance(item, (bool, str, bytes, bytearray,
                               dict, list, tuple, set,
                               frozenset)):
            raise TypeError(f"alert {name} holds a non-numeric value")
        else:
            # Numeric type dress (Decimal/custom Real) reads
            # unknown-null, never a crash or a claimed price;
            # prices are sane-magnitude or null (tg11c).
            out.append(price_number(item))
    return out


def _build_payloads(alert, safe_id: str, safe_channel: str):
    """Validate everything and build all payload bytes up front —
    junk raises here, before the outbox is even created."""
    text = exact_str(_safe(alert, "text", None))
    if text is None:
        raise TypeError("alert text is not a string")
    if len(text) > _MAX_TEXT_CHARS:
        raise TypeError("alert text is oversized")
    text = redact_alert_secrets(_redact_secret_shapes(
        clean_multiline_text(text)))
    chart = _safe(alert, "chart_png", b"")
    if chart is None:
        chart = b""
    # Buffer length before the copy, never a lying __len__
    # (tg6a): a bytes subclass claiming 5 stored megabytes.
    chart = snapshot_bytes(chart, _MAX_CHART_BYTES)
    if chart is None:
        raise TypeError("alert chart_png is not bytes in cap")
    factors = _bounded_sequence(
        _safe(alert, "factors", None), _MAX_FACTORS)
    if factors is None:
        raise TypeError("alert factors is not a list/tuple of "
                        "strings in cap")
    if any(exact_str(f) is None for f in factors):
        raise TypeError("alert factors is not a list/tuple of strings")
    bar_index = exact_int(_safe(alert, "bar_index", None))
    if bar_index is not None and abs(bar_index) > 10 ** 18:
        bar_index = None
    timestamp = _safe(alert, "timestamp", None)
    exact_stamp = exact_datetime(timestamp)
    if exact_str(timestamp) is not None:
        stamp = single_line_text(
            redact_alert_secrets(
                exact_str(timestamp)[:2000]), "", 200) or None
    elif exact_stamp is not None:
        stamp = single_line_text(
            exact_stamp.isoformat(), "", 200) or None
    elif callable(getattr(timestamp, "isoformat", None)):
        try:
            # tg8b: slice before scanning — an evil isoformat
            # returning megabytes was cleaned whole for a
            # 200-char stamp.
            _iso = exact_str(timestamp.isoformat())
            stamp = single_line_text(
                _iso[:2000] if _iso is not None else None,
                "", 200) or None
        except Exception:  # noqa: BLE001 — junk stamp is unknown
            stamp = None
    else:
        number = finite_number(timestamp)
        stamp = number
    _score = score_number(_safe(alert, "score", None))
    meta = {
        "alert_id": safe_id,
        "instrument": _meta_text(_safe(alert, "instrument", None)),
        "mode": _meta_text(_safe(alert, "mode", None)),
        "direction": direction_value(_safe(alert, "direction", None)),
        "kind": _meta_text(_safe(alert, "kind", None)),
        # Golden derives from the score, never a flag that
        # contradicts it; foreign-scale prices are null
        # (tg11c: score 10 + is_golden, entry 1e308).
        "score": _score,
        "is_golden": _safe(alert, "is_golden", None) is True
        and _score is not None and _score >= 60.0,
        "entry_ref": price_number(
            _safe(alert, "entry_ref", None)),
        "entry_zone": _numeric_list(
            _safe(alert, "entry_zone", None), "entry_zone",
            exact_len=2),
        "invalidation": price_number(
            _safe(alert, "invalidation", None)),
        "targets": _numeric_list(
            _safe(alert, "targets", None), "targets"),
        "factors": [single_line_text(
            redact_alert_secrets(_redact_secret_shapes(
                (exact_str(f) or "")[:2000])), "", 500)
            for f in factors],
        "bar_index": bar_index,
        "timestamp": stamp,
        "forecast_note": _meta_text(
            _safe(alert, "forecast_note", None)),
    }
    meta_bytes = json.dumps(meta, indent=2, allow_nan=False).encode(
        "utf-8")
    if len(meta_bytes) > _MAX_META_BYTES:
        raise TypeError("alert meta is oversized")
    txt_bytes = (
        f"[OFFLINE OUTBOX — {safe_channel} alert NOT sent: no "
        f"credentials configured]\n\n{text}\n").encode()
    return meta, meta_bytes, txt_bytes, chart, text


def _atomic_write(path: Path, data: bytes) -> None:
    """Write via a temp file in the same directory + rename, so
    a failure never leaves a torn file at the destination.

    tg9b: the parent directory is opened O_NOFOLLOW and the
    temp/rename happen relative to that fd — a parent swapped
    for a symlink between preflight and write redirects
    nothing, the write refuses instead."""
    dir_fd = os.open(
        path.parent,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0))
    tmp_name = None
    try:
        for _ in range(64):
            tmp_name = (f".{path.name}."
                        f"{os.urandom(6).hex()}.tmp")
            try:
                fd = os.open(
                    tmp_name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    | getattr(os, "O_NOFOLLOW", 0),
                    0o600, dir_fd=dir_fd)
                break
            except FileExistsError:
                continue
        else:
            raise OSError("outbox temp name collision")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.rename(tmp_name, path.name,
                      src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            tmp_name = None
        except BaseException:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name, dir_fd=dir_fd)
                except OSError:
                    pass
            raise
    finally:
        os.close(dir_fd)


def _unlink_confined(path: Path) -> None:
    """Rollback unlink through an O_NOFOLLOW parent fd."""
    dir_fd = os.open(
        path.parent,
        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.unlink(path.name, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)


def write_alert(outbox_dir: str | Path, alert: Alert,
                channel: str) -> list[Path]:
    out = _usable_path(outbox_dir)
    if out is None:
        raise ValueError(f"outbox dir {outbox_dir!r} is not a usable path")
    safe_id = safe_filename_component(
        _safe(alert, "alert_id", None), "alert", 100)
    # tg8b: channel case is spelling, not a second claim —
    # ``TELEGRAM`` replayed the same alert as a duplicate file.
    safe_channel = safe_filename_component(
        channel, "channel", 32).lower()
    payloads = _build_payloads(alert, safe_id, safe_channel)
    # Preflight + write are one critical section: concurrent
    # same-id writes cannot both pass preflight on an empty slot
    # and silently overwrite each other.
    with _WRITE_LOCK:
        return _write_alert_locked(out, safe_id, safe_channel, payloads)


def _read_capped(path: Path, limit: int) -> bytes:
    """Bounded read (tg7b): a file growing between the size
    check and the read was loaded whole.  O_NOFOLLOW (tg9b):
    a target swapped for a symlink after preflight is never
    read through."""
    fd = os.open(path, os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as fh:
        return fh.read(limit + 1)


def _write_alert_locked(out, safe_id, safe_channel, payloads):
    meta, meta_bytes, txt_bytes, chart, text = payloads
    # tg7b: a symlinked outbox dir redirects every write to
    # wherever it points — refused, like symlink targets.
    # tg8b: a symlinked PARENT component redirects the same
    # way (``link/sub`` wrote into the link target's sub).
    _ancestor = out
    while True:
        if _ancestor.is_symlink():
            raise ValueError(
                f"outbox dir {out} traverses a symlink; "
                "refusing to follow it")
        if _ancestor.parent == _ancestor:
            break
        _ancestor = _ancestor.parent
    existed = out.exists()
    try:
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise ValueError(
            f"outbox dir {out} unusable: {exc}") from exc
    if not out.is_dir() or out.is_symlink():
        raise ValueError(f"outbox dir {out} is not a directory")
    if not existed:
        try:
            os.chmod(out, 0o700)
        except OSError:
            pass
    png_path = out / f"{safe_id}.{safe_channel}.png"
    txt_path = out / f"{safe_id}.{safe_channel}.txt"
    meta_path = out / f"{safe_id}.json"
    destinations = [txt_path, meta_path] + ([png_path] if chart else [])

    # Preflight: symlink/non-file targets refused, existing content
    # must agree with this alert — all before any write.
    for path in destinations + ([png_path] if not chart else []):
        if path.is_symlink():
            raise ValueError(
                f"outbox target {path.name} is a symlink; refusing "
                "to follow it")
        if path.exists() and not path.is_file():
            raise ValueError(
                f"outbox target {path.name} is not a regular file")
        # tg9b: a hardlinked claim is another file's inode
        # wearing this alert's name — its content agreeing
        # today suppresses the real write, and the outside
        # owner can change the story tomorrow.
        try:
            if path.exists() and path.lstat().st_nlink > 1:
                raise ValueError(
                    f"outbox target {path.name} is a hardlink; "
                    "refusing to claim it")
        except OSError:
            pass

    def _size(path: Path) -> int | None:
        try:
            return path.stat().st_size if path.exists() else None
        except OSError:
            return None

    _mismatch = object()

    def _existing(path: Path, expected_len: int):
        """Existing bytes only when the size can possibly match —
        an oversized planted file is a conflict, never read whole.
        Size mismatch returns a unique sentinel (never bytes a
        crafted chart could equal)."""
        size = _size(path)
        if size is None:
            return None
        if size != expected_len:
            return _mismatch
        data = _read_capped(path, expected_len)
        return data if len(data) == expected_len else _mismatch

    existing_txt = _existing(txt_path, len(txt_bytes))
    if existing_txt is not None and existing_txt != txt_bytes:
        raise FileExistsError(
            f"outbox already holds a different alert as {safe_id} "
            f"({txt_path.name}); refusing to overwrite")
    existing_png = _existing(png_path, len(chart))
    if existing_png is not None and existing_png != chart:
        raise FileExistsError(
            f"outbox already holds a different chart as {safe_id} "
            f"({png_path.name}); refusing to overwrite")
    # Other channels' files for this id must tell the same story —
    # this is what catches a corrupt/missing meta hiding a conflict.
    expected_body = (text + "\n").encode("utf-8")
    # Matching entries only, capped (tg7b): walking a huge
    # outbox whole per write, or a planted flood of same-id
    # entries, is refused rather than scanned unbounded.
    # tg9b: id/suffix case is spelling, not a second claim
    # (``a1.email.TXT`` / ``a1.JSON`` hid a conflicting claim
    # from the case-sensitive glob+suffix checks; on a
    # case-insensitive filesystem they ARE the claim files).
    _id_pattern = "".join(
        f"[{ch.lower()}{ch.upper()}]" if ch.isalpha() else ch
        for ch in safe_id)
    others = list(itertools.islice(
        out.glob(f"{_id_pattern}.*"), 257))
    if len(others) > 256:
        raise ValueError(
            f"outbox holds too many entries for {safe_id}; "
            "refusing to guess")
    for other in others:
        if other in (png_path, txt_path, meta_path):
            continue
        if other.is_symlink() or not other.is_file():
            raise ValueError(
                f"outbox entry {other.name} for {safe_id} is not a "
                "regular file; refusing to guess")
        try:
            if other.lstat().st_nlink > 1:
                raise ValueError(
                    f"outbox entry {other.name} for {safe_id} is "
                    "a hardlink; refusing to guess")
        except OSError:
            pass
        # tg10b: trailing dot/space and NTFS stream
        # suffixes are the same claim file on Windows
        # (``a1.email.txt.`` / ``a1.email.txt:evil`` hid a
        # conflicting claim from the suffix check).
        _claim_name = other.name.split(":", 1)[0].rstrip(" .")
        _suffix = ("." + _claim_name.rsplit(".", 1)[-1].lower()
                   if "." in _claim_name else "")
        if _suffix == ".json":
            # A case-respelled meta beside the real one is a
            # second, contradictory claim.
            raise FileExistsError(
                f"outbox already holds a different alert as "
                f"{safe_id} ({other.name}); refusing to overwrite")
        if _suffix == ".txt":
            # Header + blank line + body: size must be in range
            # before the file is read at all.
            size = _size(other)
            if size is None or not (
                    len(expected_body) <= size
                    <= len(expected_body) + 512):
                raise FileExistsError(
                    f"outbox already holds a different alert as "
                    f"{safe_id} ({other.name}); refusing to overwrite")
            body = _read_capped(
                other, len(expected_body) + 512).split(
                    b"\n\n", 1)
            # A twin header claiming LIVE/filled is a second
            # story even over the same body (tg11c).
            _header = body[0].decode("utf-8", "replace") \
                if body else ""
            if len(body) != 2 or body[1] != expected_body \
                    or not _header.startswith(
                        "[OFFLINE OUTBOX — ") \
                    or "alert NOT sent" not in _header:
                raise FileExistsError(
                    f"outbox already holds a different alert as "
                    f"{safe_id} ({other.name}); refusing to overwrite")
        elif _suffix == ".png" and (
                not chart or _existing(other, len(chart)) != chart):
            raise FileExistsError(
                f"outbox already holds a different chart as "
                f"{safe_id} ({other.name}); refusing to overwrite")

    meta_size = _size(meta_path)
    meta_state = "absent"
    if meta_size is not None:
        if meta_size > _MAX_META_BYTES:
            # Oversized meta: never read/parsed whole.  Txt/png/
            # other channels already agreed above, so it is
            # corrupt and replaced, like any corrupt meta.
            meta_state = "corrupt"
        else:
            existing_meta = _read_capped(
                meta_path, _MAX_META_BYTES)
            if len(existing_meta) > _MAX_META_BYTES:
                existing_meta = b"corrupt"
            def _no_dupes(pairs):
                # tg8b: duplicate keys are a second, contradictory
                # read of the meta — corrupt, replaced clean,
                # never last-wins "current".
                out = {}
                for key, value in pairs:
                    if key in out:
                        raise ValueError("duplicate key")
                    out[key] = value
                return out

            try:
                parsed = json.loads(
                    existing_meta.decode("utf-8"),
                    object_pairs_hook=_no_dupes,
                    parse_constant=lambda c: (_ for _ in ()).throw(
                        ValueError(c)))
            except (ValueError, UnicodeDecodeError, RecursionError):
                # Deeply nested corrupt meta once crashed the
                # write with RecursionError instead of the
                # corrupt-meta replacement path.
                parsed = None
            def _strict_equal(a, b):
                # tg9b: type dress is a second read — direction
                # ``true`` / bar_index ``3.0`` equal 1 / 3 under
                # == and rode as "current" meta forever.
                if type(a) is not type(b):
                    return False
                if isinstance(a, dict):
                    return a.keys() == b.keys() and all(
                        _strict_equal(a[k], b[k]) for k in a)
                if isinstance(a, list):
                    return len(a) == len(b) and all(
                        _strict_equal(x, y)
                        for x, y in zip(a, b))
                return a == b

            if isinstance(parsed, dict) and _strict_equal(
                    parsed, meta):
                meta_state = "current"
            elif isinstance(parsed, dict) and parsed == meta:
                meta_state = "corrupt"
            elif isinstance(parsed, dict):
                raise FileExistsError(
                    f"outbox meta for {safe_id} describes a different "
                    "alert; refusing to overwrite")
            else:
                meta_state = "corrupt"

    written: list[Path] = []
    try:
        if chart and existing_png is None:
            _atomic_write(png_path, chart)
            written.append(png_path)
        if existing_txt is None:
            _atomic_write(txt_path, txt_bytes)
            written.append(txt_path)
        if meta_state != "current":
            _atomic_write(meta_path, meta_bytes)
            written.append(meta_path)
    except BaseException:
        # Roll back THIS call's new files: a half-written alert
        # (png without txt/meta) once sat in the outbox and
        # conflicted with every later same-id write.  Files that
        # already existed are never touched.  (A replaced corrupt
        # meta is written last, so rollback never deletes it.)
        for path in written:
            try:
                _unlink_confined(path)
            except OSError:
                pass
        raise
    return written
