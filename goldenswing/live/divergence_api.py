"""Dashboard divergence-resolution endpoint (HTTP-free core + thin wrapper).

The terminal dashboard resolves a broker/journal divergence through
this module: ``GET /api/divergences`` lists the active ones
(:func:`list_active_divergences`, read from the real journal) and
``POST /api/divergences/resolve`` clears one
(:func:`handle_resolve_request`). Both routes live in
``charts.terminal_server`` behind the provider hook the runner wires
(real journal path, executor positions as the broker recheck, the
configured dashboard token — fail-closed when no token is set). The
CORE (:func:`resolve_divergence_provenance`) is HTTP-free so tests —
and the CLI — can call it directly with identical semantics.

Ordering guarantees (this order is the whole point)
---------------------------------------------------
1. Validate inputs.
2. IDEMPOTENCY FIRST: a prior clearance with the same idempotency_key
   decides the outcome before any other state is consulted.
3. Claim the key (flock on a per-key lock file) so exactly one worker
   executes for it; losers wait, then re-check idempotency inside the
   claim and return the winner's result as ``duplicate``.
4. CAS: the active divergence's journal seq must equal ``divergence_seq``.
5. Broker recheck. On :class:`BrokerUnavailable` the claim is removed, NO
   clearance is written, NO terminal record is written, and the key
   stays retryable.
6. Append the clearance via :func:`append_journal_record` (the ONLY
   journal write path — no duplicated journal logic here). On append
   failure the claim file STAYS, so a retry reclaims it instead of
   double-appending.

Claim protocol
--------------
``claims_dir/<key>.json`` holds ``{owner_token, pid, fingerprint,
created_at}``. A separate ``claims_dir/<key>.lock`` file carries the
flock, held for the whole operation. The holder takes the flock BEFORE
creating the claim file, so a claim file present while the flock is free
can only mean its holder died (the OS releases flock on death) — that is
an orphan, reclaimed by deleting it and retrying once. Orphanhood is
NEVER decided by age alone: a live holder keeps the flock, however old
the claim file is.
"""
from __future__ import annotations

import errno
import hashlib
import hmac
import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone

from goldenswing.live.journal_lock import append_journal_record
from goldenswing.live.monitor import JOURNAL_RECORD_VERSION

try:
    import fcntl
except ImportError:  # Windows (the live MT5 box): msvcrt byte locks.
    # A bare `import fcntl` made this whole module unimportable on
    # the owner's box — the terminal's divergence list/resolve died
    # with a 500 there while working everywhere else.
    fcntl = None
    import msvcrt


def _try_lock(fd: int) -> bool:
    """Non-blocking exclusive lock on ``fd``. False = held elsewhere."""
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        # Contention only reads as "held elsewhere"; a real
        # locking failure must fail closed, not wedge the claim
        # protocol in phantom-contention retries (conc4a).
        if exc.errno in (errno.EACCES, errno.EAGAIN,
                         errno.EDEADLK):
            return False
        raise
    return True


def _unlock(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

log = logging.getLogger(__name__)

DIVERGENCE_CLEARED = "divergence_cleared"
REQUIRED_FIELDS = ("trade_id", "divergence_seq", "reason", "idempotency_key")

# ---------------------------------------------------------------------------
# Exceptions — each carries .http_status for the HTTP wrapper.
# ---------------------------------------------------------------------------

class DivergenceApiError(Exception):
    http_status: int = 500


class Unauthenticated(DivergenceApiError):
    http_status = 401


class ValidationError(DivergenceApiError, ValueError):
    http_status = 400


class StaleDivergence(DivergenceApiError):
    http_status = 409


class NoActiveDivergence(DivergenceApiError):
    http_status = 404


class IdempotencyKeyReused(DivergenceApiError):
    http_status = 409


class PendingOperation(DivergenceApiError):
    http_status = 409


class BrokerUnavailable(DivergenceApiError):
    http_status = 503


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _safe_repr(value, cap: int = 80) -> str:
    """Bounded repr for error messages: a junk field (a 1MB dict,
    a 100k-digit int) must not be reflected whole into the HTTP
    response or the log."""
    try:
        text = repr(value)
    except Exception:  # noqa: BLE001 — evil __repr__ is still junk
        return f"<{type(value).__name__}>"
    if len(text) > cap:
        text = text[:cap] + "..."
    # Control characters in a reflected value are log/terminal
    # injection; keep the error one printable line.
    return "".join(c if c.isprintable() else "?" for c in text)


def _fingerprint(trade_id: str, divergence_seq: int, reason: str,
                 actor: str, channel: str) -> str:
    # JSON list encoding: the old "|".join let field boundaries
    # shift (reason "a" + actor "b|c" == reason "a|b" + actor
    # "c"), so a different payload under the same idempotency
    # key read as a duplicate instead of key reuse (web4c).
    payload = json.dumps(
        [trade_id, divergence_seq, reason, actor, channel],
        ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _legacy_fingerprint(trade_id: str, divergence_seq: int,
                        reason: str, actor: str, channel: str) -> str:
    """Pre-web4c fingerprint, accepted only when matching a prior
    clearance so a retry across the upgrade still reads as a
    duplicate; new records never store it."""
    payload = "|".join(
        [trade_id, str(divergence_seq), reason, actor, channel])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_MAX_SEQ = 2 ** 63 - 1


def _normalize_divergence_seq(value) -> int:
    """Accept an int, or an ASCII digit string; anything else is a
    validation error.  Unicode digits are junk here: "²".isdigit()
    is True but int() raises on it, and "١٢٣" silently meant 123;
    a 5000-digit string crashed int() outright (web4c)."""
    if isinstance(value, bool):
        raise ValidationError("field 'divergence_seq': must be an integer seq, "
                              f"got {_safe_repr(value)}")
    if isinstance(value, int):
        if not 1 <= value <= _MAX_SEQ:
            raise ValidationError(
                "field 'divergence_seq': must be in "
                f"[1, {_MAX_SEQ}], got {_safe_repr(value)}")
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.isascii() and text.isdigit() and len(text) <= 19:
            n = int(text)
            if 1 <= n <= _MAX_SEQ:
                return n
    raise ValidationError(
        "field 'divergence_seq': must be an integer seq, got "
        f"{_safe_repr(value)}")


_FIELD_CAPS = {"reason": 2000}


def _validate_str_field(name: str, value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(
            f"field '{name}': must be a non-empty string, "
            f"got {_safe_repr(value)}")
    cap = _FIELD_CAPS.get(name, 256)
    if len(value) > cap:
        raise ValidationError(
            f"field '{name}': longer than {cap} characters")
    # Control characters / lone surrogates are injection or a
    # crash, never provenance: ESC/NUL/newline in a trade_id or
    # actor lands in the journal, dashboard and logs verbatim,
    # and a surrogate dies in the fingerprint's utf-8 encode
    # as a 500 (web4c).  A reason may keep \n/\t.
    allowed = "\n\t" if name == "reason" else ""
    for c in value:
        if (ord(c) < 32 or 127 <= ord(c) <= 159
                or 0xD800 <= ord(c) <= 0xDFFF) and c not in allowed:
            raise ValidationError(
                f"field '{name}': control characters are not allowed")
    return value.strip()


_MAX_JOURNAL_LINE = 4_000_000


def _validate_journal_path(journal_path) -> str:
    if not isinstance(journal_path, str) or not journal_path.strip() \
            or "\x00" in journal_path:
        raise ValidationError(
            f"journal_path must be a non-empty string, "
            f"got {_safe_repr(journal_path)}")
    return journal_path


def _read_journal_records(journal_path: str) -> list[dict]:
    """Raw journal records in file order. No upcasting: upcast rewrites v1
    record types, which would misclassify reconciliation/review records.

    Corrupt lines are skipped, never a crash: invalid UTF-8 used
    to raise UnicodeDecodeError out of the list/resolve path and
    a deeply nested line raised RecursionError from json.loads
    (web4c).  Skipping a clearance leaves its divergence active
    (fail-closed); the startup gate reads the same journal."""
    _validate_journal_path(journal_path)
    if not os.path.exists(journal_path):
        return []
    out = []
    with open(journal_path, encoding="utf-8-sig",
              errors="replace") as f:
        for line in f:
            if len(line) > _MAX_JOURNAL_LINE:
                continue  # unbounded line: corrupt, not a record
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except (json.JSONDecodeError, RecursionError, ValueError):
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def _record_seq(value) -> int | None:
    """A journal record's seq as an int, or None when corrupt.
    An integral float (5.0) is the same seq identity; bool,
    NaN/inf, negative, zero and absurd magnitudes are not."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= _MAX_SEQ else None
    if isinstance(value, float) and math.isfinite(value) \
            and value == int(value) and 1 <= value <= _MAX_SEQ:
        return int(value)
    return None


def _closes_active(rec: dict, active_seq: int | None) -> bool:
    """Whether a divergence_cleared review closes the active
    divergence.  A clearance carrying a divergence_seq closes
    only that seq — a stale/foreign clearance for seq 99 must
    not clear the active seq 1 (web4c).  A legacy clearance
    with no divergence_seq (old resolve_divergence) still
    closes, matching reconcile._unresolved_divergences; a
    junk divergence_seq closes nothing (fail-closed)."""
    if active_seq is None:
        return False
    if "divergence_seq" not in rec:
        return True
    return _record_seq(rec.get("divergence_seq")) == active_seq


def _find_prior_resolution(journal_path: str, idempotency_key: str) -> dict | None:
    """Prior clearance with this idempotency_key, if one exists."""
    for rec in _read_journal_records(journal_path):
        if (rec.get("type") == "review"
                and rec.get("event") == DIVERGENCE_CLEARED
                and rec.get("idempotency_key") == idempotency_key):
            return rec
    return None


def _find_active_divergence_seq(journal_path: str, trade_id: str) -> int | None:
    """Seq of the latest still-active divergence for ``trade_id``.

    A reconciliation record with needs_review opens a divergence; a later
    divergence_cleared review closes it. Returns None when none is active.
    """
    active: int | None = None
    for rec in _read_journal_records(journal_path):
        if rec.get("trade_id") != trade_id:
            continue
        if rec.get("type") == "reconciliation" \
                and rec.get("needs_review") is True:
            seq = _record_seq(rec.get("seq"))
            if seq is not None:
                active = seq
        elif (rec.get("type") == "review"
                and rec.get("event") == DIVERGENCE_CLEARED
                and _closes_active(rec, active)):
            active = None
    return active


def list_active_divergences(journal_path: str) -> list[dict]:
    """Active (uncleared) divergences, oldest first, from the journal.

    Same truth the resolver's CAS checks: a ``needs_review``
    reconciliation opens a divergence for its trade, a later
    ``divergence_cleared`` review closes it. Each row carries exactly
    what the dashboard needs to render and resolve it —
    ``trade_id``, ``divergence_seq`` (the CAS value), ``event``,
    ``note``, ``detected_at``. No active divergence -> ``[]``; the
    dashboard shows nothing rather than an empty-state banner.
    """
    def _display(value, cap: int):
        """A bounded printable string for the dashboard, or None:
        journal junk (a dict note, a NaN detected_at, a 1MB
        string) must not ride into the JSON response (web4c)."""
        if not isinstance(value, str):
            return None
        text = "".join(
            c if c.isprintable() or c in "\n\t" else "?"
            for c in value[:cap])
        return text

    active: dict[str, dict] = {}
    for rec in _read_journal_records(journal_path):
        trade_id = rec.get("trade_id")
        if not isinstance(trade_id, str):
            continue
        try:
            if _validate_str_field("trade_id", trade_id) != trade_id:
                continue  # padded id never matches the CAS lookup
        except ValidationError:
            continue  # unresolvable id: never rendered as a row
        if rec.get("type") == "reconciliation" \
                and rec.get("needs_review") is True:
            seq = _record_seq(rec.get("seq"))
            if seq is not None:
                active[trade_id] = {
                    "trade_id": trade_id,
                    "divergence_seq": seq,
                    "event": _display(rec.get("event"), 128),
                    "note": _display(rec.get("note"), 2000) or "",
                    "detected_at": _display(
                        rec.get("detected_at"), 64),
                }
        elif (rec.get("type") == "review"
                and rec.get("event") == DIVERGENCE_CLEARED
                and trade_id in active
                and _closes_active(
                    rec, active[trade_id]["divergence_seq"])):
            active.pop(trade_id, None)
    return sorted(active.values(), key=lambda r: r["divergence_seq"])


_BROKER_MAX_DEPTH = 8
_BROKER_MAX_NODES = 10000
_BROKER_MAX_STR = 2000


def _validate_broker_state(value) -> dict:
    """The broker recheck payload, cleaned — or BrokerUnavailable.

    A recheck that returns None / "ok" / NaN prices / a 100k
    string / a circular structure is not a recheck: the old
    _json_safe appended it anyway (NaN sanitized into the
    journal as fabricated state, an exotic object as its
    unbounded repr), clearing the divergence blind (web4c).
    Junk here is retryable exactly like a broker outage: no
    clearance, claim removed, key stays usable."""
    if not isinstance(value, dict):
        raise BrokerUnavailable(
            "broker recheck returned no state object "
            f"(got {type(value).__name__})")
    nodes = 0

    def clean(item, depth: int):
        nonlocal nodes
        nodes += 1
        if nodes > _BROKER_MAX_NODES or depth > _BROKER_MAX_DEPTH:
            raise BrokerUnavailable(
                "broker recheck payload is unbounded")
        if item is None or isinstance(item, bool):
            return item
        if isinstance(item, int):
            if abs(item) > _MAX_SEQ:
                raise BrokerUnavailable(
                    "broker recheck payload has an absurd integer")
            return item
        if isinstance(item, float):
            if not math.isfinite(item):
                raise BrokerUnavailable(
                    "broker recheck payload has a non-finite number")
            return item
        if isinstance(item, str):
            if len(item) > _BROKER_MAX_STR or any(
                    ord(c) < 32 or 127 <= ord(c) <= 159
                    or 0xD800 <= ord(c) <= 0xDFFF for c in item):
                raise BrokerUnavailable(
                    "broker recheck payload has a corrupt string")
            return item
        if isinstance(item, (list, tuple)):
            return [clean(v, depth + 1) for v in item]
        if isinstance(item, dict):
            out = {}
            for k, v in item.items():
                if not isinstance(k, str) or len(k) > 128 or any(
                        ord(c) < 32 or 127 <= ord(c) <= 159
                        or 0xD800 <= ord(c) <= 0xDFFF for c in k):
                    raise BrokerUnavailable(
                        "broker recheck payload has a corrupt key")
                out[k] = clean(v, depth + 1)
            return out
        raise BrokerUnavailable(
            "broker recheck payload has an unserializable "
            f"{type(item).__name__}")

    return clean(value, 0)


# ---------------------------------------------------------------------------
# Claim protocol
# ---------------------------------------------------------------------------

# Lowercase only: the live box is Windows, whose filesystem is
# case-insensitive — "Key-1" and "key-1" are distinct
# idempotency keys that used to share one claim/lock file, and
# a reserved device stem (CON, NUL, COM1...) names a device,
# not a file, even with an extension (web4c).
_SAFE_KEY = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_RESERVED_STEMS = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)})


def _claim_paths(claims_dir: str, idempotency_key: str) -> tuple[str, str]:
    """(claim_file, lock_file). Keys with path-unsafe characters are mapped
    to their sha256 so a key can never escape claims_dir."""
    # Long keys hash too: a 300-char safe key overflowed the
    # filesystem's filename limit and 500'd the resolve.
    stem = idempotency_key.split(".", 1)[0]
    name = idempotency_key if (
        len(idempotency_key) <= 64
        and _SAFE_KEY.match(idempotency_key)
        and not idempotency_key.endswith(".")
        and stem not in _RESERVED_STEMS) else \
        hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()
    return (os.path.join(claims_dir, name + ".json"),
            os.path.join(claims_dir, name + ".lock"))


class _Claim:
    """A held claim: flock on the lock file + our claim file on disk."""

    def __init__(self, claim_path: str, lock_path: str, lock_fd: int,
                 owner_token: str):
        self.claim_path = claim_path
        self.lock_path = lock_path
        self.lock_fd = lock_fd
        self.owner_token = owner_token
        self._released = False

    def _is_mine(self) -> bool:
        """Verify the claim file still belongs to us before deleting it."""
        try:
            with open(self.claim_path, encoding="utf-8-sig") as f:
                return json.load(f).get("owner_token") == self.owner_token
        except (OSError, ValueError):
            return False

    def remove(self) -> None:
        """Delete ONLY our own claim file (owner_token-checked)."""
        if self._is_mine():
            try:
                os.remove(self.claim_path)
            except OSError:
                pass

    def release(self, *, remove_claim: bool) -> None:
        """Unlock. ``remove_claim=True`` deletes our claim file first;
        False leaves it on disk for a retry to reclaim (unknown outcome)."""
        if self._released:
            return
        self._released = True
        try:
            if remove_claim:
                self.remove()
        finally:
            try:
                _unlock(self.lock_fd)
            finally:
                os.close(self.lock_fd)


def _acquire_claim(claims_dir: str, idempotency_key: str, fingerprint: str,
                   *, timeout_s: float) -> _Claim:
    """Acquire the per-key claim, waiting up to ``timeout_s`` for a live
    holder to finish. A claim file present with a FREE flock is an orphan
    (holder died — flock is OS-released on death): delete and proceed.
    Raises PendingOperation if a live holder still holds the flock when
    the deadline expires."""
    if not isinstance(claims_dir, str) or not claims_dir.strip() \
            or "\x00" in claims_dir:
        raise ValidationError(
            f"claims_dir must be a non-empty string, "
            f"got {_safe_repr(claims_dir)}")
    os.makedirs(claims_dir, exist_ok=True)
    claim_path, lock_path = _claim_paths(claims_dir, idempotency_key)
    try:
        wait = float(timeout_s) \
            if not isinstance(timeout_s, (bool, str)) else 0.0
    except (TypeError, ValueError, OverflowError):
        wait = 0.0
    if not math.isfinite(wait) or wait < 0:
        wait = 0.0  # a corrupt timeout never wedges a worker forever
    deadline = time.monotonic() + min(wait, 60.0)
    # A pre-planted symlink at the lock path must never
    # redirect the flock onto another file (the journal):
    # O_NOFOLLOW fails closed instead.  Unlinking it would be
    # worse — a live holder may hold the flock through that
    # link, and a fresh lock file would admit a second worker
    # (web4c).  The claim path is O_EXCL, which already
    # refuses a symlink, and orphan reclaim removes the link
    # itself, never its target.
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    lock_fd = os.open(lock_path,
                      os.O_CREAT | os.O_RDWR | nofollow, 0o644)
    acquired = False
    try:
        while True:
            if _try_lock(lock_fd):
                acquired = True
                break  # we hold the lock
            else:
                if time.monotonic() >= deadline:
                    raise PendingOperation(
                        f"resolution for idempotency_key "
                        f"{_safe_repr(idempotency_key)} is already "
                        f"in progress (claim held by a live holder)")
                time.sleep(0.02)
        # Flock held: any existing claim file is an orphan — its holder is
        # gone, because a live holder holds this flock. Reclaim it.
        if os.path.exists(claim_path):
            try:
                os.remove(claim_path)
            except OSError:
                pass
        owner_token = uuid.uuid4().hex
        fd = os.open(claim_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        try:
            payload = {
                "owner_token": owner_token,
                "pid": os.getpid(),
                "fingerprint": fingerprint,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            os.write(fd, (json.dumps(payload) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return _Claim(claim_path, lock_path, lock_fd, owner_token)
    except BaseException:
        # Never leak the fd on the failure path. Once a _Claim is
        # returned, its release() owns the fd — this only fires before
        # that point.
        if not acquired:
            try:
                os.close(lock_fd)
            except OSError:
                pass
        else:
            # Flock held but claim creation failed: release flock + fd so
            # the (absent) claim cannot wedge later attempts.
            try:
                _unlock(lock_fd)
            finally:
                os.close(lock_fd)
        raise


# ---------------------------------------------------------------------------
# Core logic (HTTP-free)
# ---------------------------------------------------------------------------

def resolve_divergence_provenance(
    journal_path: str, *,
    trade_id: str,
    divergence_seq,
    reason: str,
    idempotency_key: str,
    actor: str,
    channel: str = "dashboard",
    broker_state=None,
    fetch_broker_state=None,
    now: datetime | None = None,
    claims_dir: str | None = None,
    pending_timeout_s: float = 5.0,
) -> dict:
    """Resolve one divergence with full provenance. See module docstring
    for the ordering guarantees.

    ``broker_state`` is used as-is when given; otherwise
    ``fetch_broker_state()`` is called for the broker recheck. If neither
    is supplied the recheck cannot run -> BrokerUnavailable.
    """
    # (a) Validate.
    journal_path = _validate_journal_path(journal_path)
    trade_id = _validate_str_field("trade_id", trade_id)
    reason = _validate_str_field("reason", reason)
    idempotency_key = _validate_str_field("idempotency_key", idempotency_key)
    actor = _validate_str_field("actor", actor)
    channel = _validate_str_field("channel", channel)
    seq = _normalize_divergence_seq(divergence_seq)
    fingerprint = _fingerprint(trade_id, seq, reason, actor, channel)
    legacy_fingerprint = _legacy_fingerprint(
        trade_id, seq, reason, actor, channel)
    if now is not None:
        # A junk/naive/ancient stamp is fabricated provenance:
        # it used to crash on .isoformat() after the broker
        # recheck (claim left behind) or land tz-less (web4c).
        try:
            aware = isinstance(now, datetime) \
                and now.tzinfo is not None \
                and now.utcoffset() is not None \
                and 2000 <= now.year <= 2100
        except Exception:  # noqa: BLE001 — evil tzinfo is junk
            aware = False
        if not aware:
            raise ValidationError(
                "field 'now': must be a timezone-aware datetime "
                f"in [2000, 2100], got {_safe_repr(now)}")
    if fetch_broker_state is not None \
            and not callable(fetch_broker_state):
        raise BrokerUnavailable(
            "broker recheck source is not callable")

    def _idempotency_outcome():
        """(b) Idempotency-first check. Returns a result dict, or None
        when no prior resolution exists, or raises IdempotencyKeyReused
        when the key was used with a different payload."""
        prior = _find_prior_resolution(journal_path, idempotency_key)
        if prior is None:
            return None
        prior_fp = prior.get("fingerprint")
        if prior_fp is not None and prior_fp not in (
                fingerprint, legacy_fingerprint):
            raise IdempotencyKeyReused(
                f"idempotency_key {_safe_repr(idempotency_key)} was "
                f"already used with a different payload "
                f"(fingerprint mismatch)")
        if prior_fp is None:
            # Legacy clearance without a fingerprint (e.g. the old
            # resolve_divergence()): same key cannot be proven identical,
            # so refuse rather than risk a double-clear.
            raise IdempotencyKeyReused(
                f"idempotency_key {_safe_repr(idempotency_key)} was "
                f"already used (prior clearance carries no "
                f"fingerprint)")
        return {
            "status": "duplicate",
            "journal_seq": _record_seq(prior.get("seq")),
            "trade_id": trade_id,
            "divergence_seq": seq,
            "idempotency_key": idempotency_key,
            "actor": actor,
            "channel": channel,
        }

    fast = _idempotency_outcome()
    if fast is not None:
        return fast

    # (d) Claim the key. Losers wait, then re-check idempotency inside the
    # claim and return the winner's result as "duplicate" — never a
    # second append.
    if claims_dir is None:
        claims_dir = os.path.join(
            os.path.dirname(os.path.abspath(journal_path)),
            "divergence_claims")
    claim = _acquire_claim(claims_dir, idempotency_key, fingerprint,
                           timeout_s=pending_timeout_s)
    try:
        again = _idempotency_outcome()
        if again is not None:
            claim.release(remove_claim=True)
            return again

        # (c) CAS: the active divergence's seq must equal divergence_seq.
        active_seq = _find_active_divergence_seq(journal_path, trade_id)
        if active_seq is None:
            claim.release(remove_claim=True)
            raise NoActiveDivergence(
                f"no active divergence for trade_id "
                f"{_safe_repr(trade_id)}")
        if active_seq != seq:
            claim.release(remove_claim=True)
            raise StaleDivergence(
                f"stale divergence_seq for trade_id "
                f"{_safe_repr(trade_id)}: active divergence is "
                f"seq {active_seq}, got {seq}")

        # (e) Broker recheck.  Any fetch failure is an outage,
        # not an unknown outcome: a raw RuntimeError used to
        # escape as a 500 with the claim file left behind,
        # instead of the retryable 503 (web4c).
        if fetch_broker_state is not None:
            try:
                broker = fetch_broker_state()
            except BrokerUnavailable:
                raise
            except Exception as exc:
                raise BrokerUnavailable(
                    "broker recheck failed: "
                    f"{type(exc).__name__}") from exc
        elif broker_state is not None:
            broker = broker_state
        else:
            claim.release(remove_claim=True)
            raise BrokerUnavailable(
                "no broker state source provided for recheck")
        broker = _validate_broker_state(broker)

        # (f) Append the clearance. The claim file STAYS if this raises
        # (unknown outcome — a retry reclaims it and idempotency decides).
        now = now or datetime.now(timezone.utc)
        record = {
            "v": JOURNAL_RECORD_VERSION,
            "type": "review",
            "event": DIVERGENCE_CLEARED,
            "trade_id": trade_id,
            "divergence_seq": seq,
            "reason": reason,
            "idempotency_key": idempotency_key,
            "fingerprint": fingerprint,
            "cleared_by": actor,
            "actor": actor,
            "channel": channel,
            "cleared_at": now.isoformat(),
            "broker_state": broker,
        }
        journal_seq = append_journal_record(journal_path, record)
        claim.release(remove_claim=True)
        return {
            "status": "resolved",
            "journal_seq": journal_seq,
            "trade_id": trade_id,
            "divergence_seq": seq,
            "idempotency_key": idempotency_key,
            "actor": actor,
            "channel": channel,
        }
    except BrokerUnavailable:
        # Broker down: remove ONLY our claim, NO clearance, NO terminal
        # record — the key stays retryable.
        claim.release(remove_claim=True)
        raise
    except DivergenceApiError:
        # Decided errors (stale / no-active / key-reused): claim already
        # released above where raised; release() is idempotent, so a
        # second call here is a safe no-op.
        claim.release(remove_claim=True)
        raise
    except BaseException:
        # Unknown outcome (append failure, crash, ...): claim file STAYS
        # for a retry to reclaim. Only the flock is released.
        claim.release(remove_claim=False)
        raise


# ---------------------------------------------------------------------------
# HTTP wrapper
# ---------------------------------------------------------------------------

def _resolve_actor(actor_from_token, token: str) -> str | None:
    """Verify a dashboard token -> actor name, or None when invalid.

    ``actor_from_token`` may be:
      - a callable verify_token(token) -> actor | None,
      - a dict {token: actor},
      - a single expected-token string (actor becomes "dashboard"),
      - None (no verifier configured -> every token is invalid).
    """
    if not token or not isinstance(token, str) \
            or len(token) > 4096:
        return None  # an empty token never authenticates, any config
    try:
        token_bytes = token.encode("utf-8")
    except UnicodeEncodeError:
        return None  # lone surrogates are not a credential

    def _actor(value):
        try:
            return _validate_str_field("actor", value)
        except ValidationError:
            return None

    if callable(actor_from_token):
        try:
            actor = actor_from_token(token)
        except Exception:
            return None
        return _actor(actor)
    if isinstance(actor_from_token, dict):
        # Constant-time per entry: dict lookup leaks match length
        # through timing on a network-facing compare.
        for configured, actor in actor_from_token.items():
            if not isinstance(configured, str) or not configured:
                continue
            try:
                configured_bytes = configured.encode("utf-8")
            except UnicodeEncodeError:
                continue
            if hmac.compare_digest(configured_bytes, token_bytes):
                return _actor(actor)
        return None
    if isinstance(actor_from_token, str):
        if not actor_from_token:
            return None
        try:
            configured_bytes = actor_from_token.encode("utf-8")
        except UnicodeEncodeError:
            return None
        return "dashboard" if hmac.compare_digest(
            configured_bytes, token_bytes) else None
    return None


def handle_resolve_request(
    headers: dict, body_json: dict, *,
    journal_path: str,
    fetch_broker_state=None,
    actor_from_token=None,
    claims_dir: str | None = None,
) -> tuple[int, dict]:
    """HTTP wrapper for POST /api/divergences/resolve.

    Returns (http_status, response_dict). Never leaks internals: error
    responses carry only the status and a safe message.
    """
    try:
        # Auth: "Bearer <token>" must verify to an actor. No journal work
        # happens before this passes.
        # Header names and the Bearer scheme are case-insensitive
        # (RFC 9110/6750); the handler preserves the client's case,
        # so an exact "Authorization"/"Bearer " match 401'd valid
        # clients that sent either in lower case.
        auth = None
        if isinstance(headers, dict):
            for key, value in headers.items():
                if isinstance(key, str) and \
                        key.lower() == "authorization":
                    if auth is not None and value != auth:
                        # Two different Authorization values under
                        # different cases: ambiguous credential,
                        # never first-wins (web4c).
                        return 401, {"status": "error",
                                     "error": "unauthorized"}
                    auth = value
        actor = None
        if isinstance(auth, str):
            scheme, _, rest = auth.partition(" ")
            if scheme.lower() == "bearer" and rest.strip():
                actor = _resolve_actor(actor_from_token, rest.strip())
        if actor is None:
            return 401, {"status": "error", "error": "unauthorized"}

        # Body: must be a dict with EXACTLY the 4 required fields.
        if not isinstance(body_json, dict):
            return 400, {"status": "error",
                         "error": "field 'body': must be a JSON object"}
        missing = [f for f in REQUIRED_FIELDS if f not in body_json]
        if missing:
            return 400, {"status": "error",
                         "error": f"field '{missing[0]}': missing"}
        extra = [k for k in body_json if k not in REQUIRED_FIELDS]
        if extra:
            return 400, {"status": "error",
                         "error": f"field {_safe_repr(extra[0], 40)}: "
                                  "unexpected field"}

        result = resolve_divergence_provenance(
            journal_path,
            trade_id=body_json["trade_id"],
            divergence_seq=body_json["divergence_seq"],
            reason=body_json["reason"],
            idempotency_key=body_json["idempotency_key"],
            actor=actor,
            channel="dashboard",
            fetch_broker_state=fetch_broker_state,
            claims_dir=claims_dir,
        )
        return 200, result
    except DivergenceApiError as exc:
        status = exc.http_status
        if isinstance(exc, PendingOperation):
            return status, {"status": "pending", "error": str(exc)}
        return status, {"status": "error", "error": str(exc)}
    except Exception:
        log.exception("divergence resolve failed")
        return 500, {"status": "error", "error": "internal error"}
