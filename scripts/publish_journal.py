"""Crash-journaled multi-file publish.

A publish that swaps several files (vertical bundle +
sidecar, gate verdict + basis sidecar, context map) used
to be single-transaction only while the process lived:
a crash mid-swap left a sha mismatch a validator refused
but nothing recovered. This module journals the swap so
the next run recovers deterministically:

- stage every new file + copy-backup every original,
  fsync both, then write the journal (schema, txid,
  per-file old/new sha256, staged/backup names, modes)
  and fsync journal + directory. That is the prepare
  point: before it, targets are untouched; after it,
  recovery can always finish the job one way or other.
- swap staged -> target in caller order (commit marker
  last), fsync directory, delete backups + journal.
- recovery (recover_publish): if the commit file (last
  in journal order) already carries its new sha, roll
  FORWARD (swap remaining staged files, verified by
  sha); otherwise roll BACK to the backups. Either way
  the directory ends byte-identical to the pre- or
  post-publish state, never a mix. A target carrying
  neither old nor new sha is foreign modification:
  recovery refuses by name and keeps the journal.
  Staged/backup bytes that do not match the journal sha
  likewise refuse; nothing is guessed.
- a journal already present blocks a new publish until
  recovered (publish refuses naming recovery owed), and
  readers use journal_blocks() to refuse half-published
  state instead of validating a mix.

Legacy directories without a journal are untouched by
recovery except orphan stage/backup cleanup (a crash
before the prepare point leaves only orphans; targets
were never swapped). Charge/populations unchanged:
this moves bytes, it stamps nothing.

Journal authentication (schema /3): when a key is
available (GS_PUBLISH_JOURNAL_KEY, else the terminal
identity key GS_TERMINAL_IDENTITY_KEY, domain-separated
either way; >=32 bytes or publish refuses by name --
a weak key is never silently dropped to unauthenticated)
the journal carries an HMAC-SHA256 over its canonical
body plus a key fingerprint. Recovery of an
authenticated journal requires the same key: missing,
wrong, or MAC-mismatched refuses as foreign, journal
kept. With no key available the journal is written
auth=unauthenticated_no_key, named as such in the
journal and in every recovery result -- never dressed
as authenticated. An unauthenticated (or legacy /1)
journal found while a key IS available is a downgrade:
recovery refuses unless the operator passes
allow_unauthenticated=True explicitly, named in the
result. HMAC proves key-holder authorship of the
journal, not that the publish was wise.

Directory binding (schema /3): the journal carries a
dir_binding hash of the canonical publish directory
(realpath + inode, hashed -- the path itself is
never stored), inside the MAC when authenticated. A
journal transplanted to another directory, or left in
a moved/recreated directory, mismatches and recovery
refuses by name (journal kept) unless the operator
passes allow_unbound=True explicitly (or env
GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1), named in the
result auth_mode. Migration: an authenticated /2
journal has no binding, so it is an unbound downgrade
under the same gate; an unauthenticated /2 or /1
journal was never authenticated, so it recovers named
*-unbound-legacy without the gate (binding an
unauthenticated journal is forgeable anyway; the /3
unauthenticated binding only catches accidental
transplant, never dressed as authentication).

Mixed-version exclusion: publish/recovery hold BOTH
flock on the directory fd AND flock on the legacy
.publish-journal.lock file, which is created if absent
and never unlinked (unlinking would let a newcomer
lock a fresh inode beside a live holder). An
old-version publisher holding only the legacy lock is
therefore excluded, and vice versa. The empty lock
file persisting in the publish directory is the price
of that exclusion, by design. Kernel releases both
locks on process death.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat as _stat
from pathlib import Path

JOURNAL_NAME = ".publish-journal.json"
LOCK_NAME = ".publish-journal.lock"
_SCHEMA = "publish-journal/3"
_V2_SCHEMA = "publish-journal/2"
_LEGACY_SCHEMA = "publish-journal/1"
JOURNAL_KEY_ENV = "GS_PUBLISH_JOURNAL_KEY"
_IDENTITY_KEY_ENV = "GS_TERMINAL_IDENTITY_KEY"
_AUTH_DOMAIN = b"gs-publish-journal/2\x00"
_DIR_DOMAIN = b"gs-publish-journal-dir/1\x00"
_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]*")
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_TXID_RE = re.compile(r"[0-9a-f]{16}")
_STAGE_PREFIX = ".journal-stage-"
_BACKUP_PREFIX = ".journal-backup-"


class PublishRefused(ValueError):
    """Named refusal; journal (if any) is kept."""


class SimulatedCrash(BaseException):
    """Test fault: process death. Publish must not run
    rollback/cleanup for this; the journal recovers."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _journal_key(explicit=None):
    """(key_bytes|None, source). Explicit key wins, then
    dedicated env, then identity env. A present-but-weak
    or junk key refuses by name: silently falling back
    to unauthenticated would dress a downgrade as normal.
    Key material is never echoed."""
    raw, source = None, None
    if explicit is not None:
        raw, source = explicit, "explicit"
    elif JOURNAL_KEY_ENV in os.environ:
        # Present-but-empty dedicated secret (unset CI
        # secret interpolating to "") refuses by name:
        # silently unauthenticated now bricks recovery
        # when the secret is configured later.
        raw, source = os.environ[JOURNAL_KEY_ENV], JOURNAL_KEY_ENV
    elif os.environ.get(_IDENTITY_KEY_ENV):
        raw, source = os.environ[_IDENTITY_KEY_ENV], _IDENTITY_KEY_ENV
    if raw is None:
        return None, None
    if type(raw) is str:
        try:
            raw = raw.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise PublishRefused(
                f"publish journal key from {source} not "
                "utf-8 encodable; refusing") from exc
    if type(raw) is bytearray:
        raw = bytes(raw)
    if type(raw) is not bytes or len(raw) < 32:
        if source == _IDENTITY_KEY_ENV:
            # Identity key is a fallback the caller never
            # opted into for journal auth; provenance
            # treats <32 as absent, so do the same --
            # never brick existing consumers.
            return None, None
        raise PublishRefused(
            f"publish journal key from {source} junk/"
            "<32 bytes; refusing (never silently "
            "unauthenticated)")
    # Domain-separate from every other use of the key.
    # Derivation is source-independent: the same secret
    # via explicit/dedicated/identity is the same key.
    return hmac.new(raw, _AUTH_DOMAIN,
                    hashlib.sha256).digest(), source


def _key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:16]


def _journal_mac(key: bytes, body: dict) -> str:
    canon = json.dumps(body, sort_keys=True,
                       separators=(",", ":"),
                       allow_nan=False).encode("utf-8")
    return hmac.new(key, _AUTH_DOMAIN + canon,
                    hashlib.sha256).hexdigest()


def _dir_binding(directory: Path, fd=None) -> str:
    """Hash of canonical directory identity: realpath
    plus inode (not device: a remount changing st_dev
    must not brick recovery). Same dir via relative/absolute/
    trailing-slash paths binds identically; a copied,
    moved, or recreated directory does not. The path
    itself is never stored in the journal."""
    real = os.path.realpath(str(directory))
    try:
        info = os.stat(real)
    except OSError as exc:
        raise PublishRefused(
            f"publish dir unstatable: {directory}") from exc
    if fd is not None:
        held = os.fstat(fd)
        if held.st_ino != info.st_ino:
            raise PublishRefused(
                "publish dir moved/aliased under lock; "
                "refusing")
        info = held
    try:
        raw = real.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PublishRefused(
            "publish dir path not utf-8 encodable; "
            "refusing") from exc
    return hashlib.sha256(
        _DIR_DOMAIN + raw + b"\x00"
        + str(info.st_ino).encode()
    ).hexdigest()


def _assert_dir_identity(directory, lock_fds,
                         expected_binding=None) -> None:
    """Per-swap identity re-verification: path-based
    ops must still name the locked directory (rename+
    replace split-brain refuses) and the legacy lock
    path must still name the locked legacy inode."""
    if not lock_fds:
        return
    dir_fd, legacy_fd = lock_fds
    binding = _dir_binding(directory, dir_fd)
    if expected_binding is not None \
            and binding != expected_binding:
        raise PublishRefused(
            "publish dir_binding mismatch mid-operation "
            "(directory replaced); refusing")
    try:
        held = os.fstat(legacy_fd)
        named = os.stat(directory / LOCK_NAME)
    except OSError as exc:
        raise PublishRefused(
            "publish legacy lock vanished mid-operation "
            "(mixed-version overlap); refusing") from exc
    if held.st_ino != named.st_ino or held.st_nlink != 1:
        raise PublishRefused(
            "publish legacy lock replaced mid-operation "
            "(mixed-version overlap); refusing")


def _fsync_dir(directory: Path) -> None:
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_fsync(path: Path, raw: bytes, mode: int) -> None:
    fd = os.open(str(path),
                 os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    os.chmod(path, mode)


def _regular(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return (_stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1)


def _check_dir(directory) -> Path:
    if type(directory) is not str \
            and not isinstance(directory, Path):
        raise PublishRefused(
            f"publish dir junk: {type(directory).__name__}")
    if type(directory) is str and not directory.strip():
        raise PublishRefused("publish dir junk: empty")
    directory = Path(os.path.abspath(str(directory)))
    _abs = directory
    if directory.is_symlink() or not directory.is_dir() \
            or any(parent.is_symlink()
                   for parent in _abs.parents):
        raise PublishRefused(
            f"publish dir missing/aliased: {directory}")
    return directory


def _check_name(name) -> str:
    if type(name) is not str or not _NAME_RE.fullmatch(name) \
            or ".." in name or name == JOURNAL_NAME \
            or name != name.strip() or name.endswith(".") \
            or len(name.encode("utf-8")) > 200:
        raise PublishRefused(f"publish file name junk: {name!r}")
    return name


def _journal_path(directory: Path) -> Path:
    return directory / JOURNAL_NAME


def _load_journal(directory: Path, key=None,
                  allow_unauthenticated=None,
                  allow_unbound=None, _lock_fd=None,
                  _derived=None, _skip_auth=False) -> dict | None:
    """Parsed+validated+authenticated journal, None when
    absent. Junk/foreign journal refuses by name (never
    guessed away). Authenticated journal requires the
    same key; unauthenticated/legacy journal while a key
    is available is a downgrade and refuses unless
    allow_unauthenticated (explicit operator override)."""
    path = _journal_path(directory)
    if not os.path.lexists(path):
        return None
    if not _regular(path):
        raise PublishRefused(
            f"publish journal aliased: {path}; "
            "recovery owed, refusing")
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc:
                raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc

    def _no_constant(name):
        raise ValueError(f"non-finite constant {name}")

    try:
        doc = json.loads(
            path.read_bytes().decode("utf-8"),
            object_pairs_hook=_no_dupes,
            parse_constant=_no_constant)
    except (OSError, ValueError, UnicodeDecodeError,
            RecursionError) as exc:
        raise PublishRefused(
            f"publish journal unreadable: {exc}; "
            "recovery owed, refusing") from exc
    legacy = type(doc) is dict and \
        doc.get("schema") == _LEGACY_SCHEMA
    bound_schema = type(doc) is dict and \
        doc.get("schema") == _SCHEMA
    if type(doc) is not dict or set(doc) != (
            {"schema", "txid", "files"} if legacy else
            {"schema", "txid", "files", "auth"}) \
            or doc.get("schema") not in (
                _SCHEMA, _V2_SCHEMA, _LEGACY_SCHEMA) \
            or type(doc.get("txid")) is not str \
            or not _TXID_RE.fullmatch(doc["txid"]) \
            or type(doc.get("files")) is not list \
            or not doc["files"]:
        raise PublishRefused(
            "publish journal schema junk; recovery owed, "
            "refusing")
    txid = doc["txid"]
    seen = set()
    for entry in doc["files"]:
        if type(entry) is not dict or set(entry) != {
                "name", "staged", "backup", "new_sha256",
                "old_sha256", "mode"}:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        name = _check_name(entry["name"])
        if name in seen:
            raise PublishRefused(
                "publish journal duplicate file; "
                "recovery owed, refusing")
        seen.add(name)
        if entry["staged"] != f"{_STAGE_PREFIX}{txid}-{name}" \
                or type(entry["new_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["new_sha256"]) \
                or type(entry["mode"]) is not int \
                or isinstance(entry["mode"], bool) \
                or not 0 <= entry["mode"] <= 0o7777:
            raise PublishRefused(
                "publish journal entry junk; recovery "
                "owed, refusing")
        if entry["old_sha256"] is None:
            if entry["backup"] is not None:
                raise PublishRefused(
                    "publish journal backup junk; "
                    "recovery owed, refusing")
        elif type(entry["old_sha256"]) is not str \
                or not _SHA_RE.fullmatch(entry["old_sha256"]) \
                or entry["backup"] != \
                f"{_BACKUP_PREFIX}{txid}-{name}":
            raise PublishRefused(
                "publish journal backup junk; recovery "
                "owed, refusing")
    # Authentication / downgrade gate.
    if legacy:
        mode = "unauthenticated_legacy"
        auth = {"mode": mode}
    else:
        auth = doc["auth"]
        if type(auth) is not dict or auth.get("mode") not in (
                "hmac-sha256", "unauthenticated_no_key"):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
        mode = auth["mode"]
        if mode == "hmac-sha256" and (
                set(auth) != ({"mode", "key_id", "mac",
                               "dir_binding"}
                              if bound_schema else
                              {"mode", "key_id", "mac"})
                or type(auth["key_id"]) is not str
                or not re.fullmatch(r"[0-9a-f]{16}",
                                    auth["key_id"])
                or type(auth["mac"]) is not str
                or not _SHA_RE.fullmatch(auth["mac"])):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
        if bound_schema and (
                type(auth.get("dir_binding")) is not str
                or not _SHA_RE.fullmatch(
                    auth["dir_binding"])):
            raise PublishRefused(
                "publish journal dir_binding junk; "
                "recovery owed, refusing")
        if mode == "unauthenticated_no_key" and \
                set(auth) != ({"mode", "dir_binding"}
                              if bound_schema else {"mode"}):
            raise PublishRefused(
                "publish journal auth junk; recovery owed, "
                "refusing")
    # Tri-state: None = operator env may decide,
    # explicit False vetoes the env, True allows.
    if allow_unauthenticated is not None and \
            type(allow_unauthenticated) is not bool:
        raise PublishRefused(
            "allow_unauthenticated junk (exact bool only)")
    if allow_unbound is not None and \
            type(allow_unbound) is not bool:
        raise PublishRefused(
            "allow_unbound junk (exact bool only)")
    if allow_unbound is None:
        allow_unbound = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND") == "1"
    if allow_unauthenticated is None:
        # Operator-reachable downgrade override for
        # existing callers that pass no parameter;
        # explicit False vetoes it.
        allow_unauthenticated = os.environ.get(
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED") == "1"
    available = _derived if _derived is not None \
        else _journal_key(key)[0]
    if _skip_auth:
        doc["auth_mode"] = mode
        return doc
    if mode == "hmac-sha256":
        if available is None:
            raise PublishRefused(
                "publish journal authenticated but no key "
                "available; foreign/unverifiable, journal "
                "kept, refusing")
        if auth["key_id"] != _key_id(available):
            raise PublishRefused(
                "publish journal key_id mismatch (foreign "
                "journal or wrong key); journal kept, "
                "refusing")
        body_auth = {"mode": mode,
                     "key_id": auth["key_id"]}
        if bound_schema:
            body_auth["dir_binding"] = auth["dir_binding"]
        body = {"schema": doc["schema"],
                "txid": doc["txid"], "files": doc["files"],
                "auth": body_auth}
        if not hmac.compare_digest(
                auth["mac"], _journal_mac(available, body)):
            raise PublishRefused(
                "publish journal MAC mismatch (foreign/"
                "tampered journal); journal kept, refusing")
        if bound_schema:
            if auth["dir_binding"] != _dir_binding(
                    directory, _lock_fd):
                if not allow_unbound:
                    raise PublishRefused(
                        "publish journal dir_binding "
                        "mismatch (transplanted/moved/"
                        "recreated directory); journal "
                        "kept, refusing -- operator may "
                        "pass allow_unbound=True or set "
                        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1")
                mode = "hmac-sha256-dir-mismatch-override"
        elif not allow_unbound:
            raise PublishRefused(
                "publish journal authenticated but "
                "unbound legacy /2 (no directory "
                "binding; transplantable); journal kept, "
                "refusing -- operator may pass "
                "allow_unbound=True explicitly")
        else:
            mode = "hmac-sha256-unbound-legacy-override"
    elif available is not None and not allow_unauthenticated:
        raise PublishRefused(
            f"publish journal {mode} while a key is "
            "available (downgrade/foreign); journal kept, "
            "refusing -- operator may pass "
            "allow_unauthenticated=True or set "
            "GS_PUBLISH_JOURNAL_ALLOW_UNAUTHENTICATED=1")
    elif mode != "hmac-sha256":
        # Unauthenticated: binding (when present) is
        # forgeable, so it only catches accidental
        # transplant; unbound legacy recovers named,
        # never dressed as bound/authenticated.
        if bound_schema:
            if auth["dir_binding"] != _dir_binding(
                    directory, _lock_fd):
                if not allow_unbound:
                    raise PublishRefused(
                        "publish journal dir_binding "
                        "mismatch (transplanted/moved/"
                        "recreated directory); journal "
                        "kept, refusing -- operator may "
                        "pass allow_unbound=True or set "
                        "GS_PUBLISH_JOURNAL_ALLOW_UNBOUND=1")
                mode = mode + "-dir-mismatch-override"
        else:
            mode = mode + "-unbound-legacy"
        if available is not None:
            mode = mode + "-downgrade-override"
    doc["auth_mode"] = mode
    return doc


def journal_blocks(directory, names=None, key=None,
                   allow_unauthenticated=None,
                   allow_unbound=None) -> str | None:
    """Reader guard: refusal naming recovery owed when a
    journal covers any of `names` (all files when None),
    else None. Read-only; junk journal also blocks."""
    if names is not None:
        if type(names) is str:
            names = [names]
        if type(names) is not list or any(
                type(n) is not str for n in names):
            return "journal_blocks names junk; refusing"
    try:
        directory = _check_dir(directory)
        doc = _load_journal(directory, _skip_auth=True)
    except PublishRefused as exc:
        return str(exc)
    if doc is None:
        return None
    covered = [e["name"] for e in doc["files"]]
    if names is not None:
        covered = [n for n in covered if n in set(names)]
        if not covered:
            return None
    try:
        doc = _load_journal(directory, key,
                            allow_unauthenticated,
                            allow_unbound)
    except PublishRefused as exc:
        return str(exc)
    if doc is None:
        return None  # recovery completed between loads
    return ("publish journal present (auth="
            + doc["auth_mode"] + ") for "
            + ", ".join(covered)
            + "; crash recovery owed before reading "
            "(recover_publish), refusing half-published "
            "state")


def _acquire_lock(directory: Path):
    """Hold BOTH locks: flock on the directory fd and
    flock on the legacy .publish-journal.lock file
    (created if absent, never unlinked). Old-version
    publishers hold only the legacy lock, so holding it
    excludes them and vice versa; unlinking it would
    let a newcomer lock a fresh inode beside a live
    holder. Kernel releases both on process death.
    Returns (dir_fd, legacy_fd); close both to release."""
    fd = os.open(str(directory), os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0))
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise PublishRefused(
            "publish lock held by a live publisher/"
            "recovery; refusing") from exc
    if directory.is_symlink() or any(
            parent.is_symlink()
            for parent in directory.parents):
        os.close(fd)
        raise PublishRefused(
            f"publish dir aliased under lock: {directory}")
    legacy_lock = directory / LOCK_NAME
    created = False
    try:
        lfd = os.open(str(legacy_lock),
                      os.O_RDWR | os.O_CREAT | os.O_EXCL
                      | getattr(os, "O_NOFOLLOW", 0), 0o644)
        created = True
    except FileExistsError:
        if not _regular(legacy_lock):
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock aliased: {legacy_lock}")
        try:
            lfd = os.open(str(legacy_lock), os.O_RDWR
                          | getattr(os, "O_NOFOLLOW", 0))
        except OSError as exc:
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock unopenable: {exc}; "
                "refusing") from exc
    except OSError as exc:
        os.close(fd)
        raise PublishRefused(
            f"publish legacy lock uncreatable: {exc}; "
            "refusing") from exc
    try:
        fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock held by a live "
            "old-version publisher; refusing") from exc
    # The path must still name the inode we locked: an
    # old version unlinking/recreating it mid-acquire
    # would otherwise split the lock domain.
    try:
        held = os.fstat(lfd)
        named = os.stat(legacy_lock)
    except OSError as exc:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock vanished under acquire "
            "(mixed-version race); refusing") from exc
    if (held.st_dev, held.st_ino) != \
            (named.st_dev, named.st_ino) \
            or held.st_nlink != 1:
        os.close(lfd)
        os.close(fd)
        raise PublishRefused(
            "publish legacy lock replaced under acquire "
            "(mixed-version race); refusing")
    if created:
        try:
            _fsync_dir(directory)
        except OSError as exc:
            os.close(lfd)
            os.close(fd)
            raise PublishRefused(
                f"publish legacy lock fsync failed: {exc}; "
                "refusing") from exc
    return fd, lfd


def _release_lock(fds) -> None:
    if fds is None:
        return
    if type(fds) is int:
        fds = (fds,)
    for fd in reversed(fds):
        try:
            os.close(fd)
        except OSError:
            pass


def _cleanup(directory: Path, doc: dict) -> None:
    for entry in doc["files"]:
        for key in ("staged", "backup"):
            name = entry[key]
            if name is not None:
                try:
                    os.unlink(directory / name)
                except OSError:
                    pass
    try:
        os.unlink(_journal_path(directory))
    except OSError as exc:
        raise PublishRefused(
            f"publish cleanup: journal unlink failed "
            f"({exc}); state swapped but journal remains, "
            "readers blocked, recovery owed") from exc
    try:
        _fsync_dir(directory)
    except OSError as exc:
        raise PublishRefused(
            f"publish cleanup: journal deleted but dir "
            f"fsync failed ({exc}); state is post-swap, "
            "durability unproven") from exc


def _recheck(directory: Path, entry, state) -> None:
    """Foreign modification between classify/backup and
    swap must not be silently overwritten."""
    target = directory / entry["name"]
    if state == "missing":
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "reappeared foreign; journal kept")
        return
    expected = entry["new_sha256"] if state == "new" \
        else entry["old_sha256"]
    if expected is None:
        if os.path.lexists(target):
            raise PublishRefused(
                f"publish recovery: {entry['name']} "
                "foreign; journal kept")
        return
    if not _regular(target) or _sha(
            target.read_bytes()) != expected:
        raise PublishRefused(
            f"publish recovery: {entry['name']} changed "
            "foreign before swap; journal kept")


def recover_publish(directory, _lock_held=False,
                    key=None,
                    allow_unauthenticated=None,
                    allow_unbound=None) -> dict:
    """Recover a crashed publish deterministically.

    Returns {action: none|orphans_cleaned|rolled_back|
    rolled_forward, files: [...]}. Idempotent: a second
    call after recovery is action=none. Refuses (journal
    kept) on foreign modification or staged/backup sha
    mismatch -- recovery never guesses."""
    directory = _check_dir(directory)
    _fds = None if _lock_held else _acquire_lock(directory)
    try:
        return _recover_locked(
            directory, key, allow_unauthenticated,
            allow_unbound, _lock_fds=_fds)
    finally:
        _release_lock(_fds)


def _recover_locked(directory: Path, key=None,
                    allow_unauthenticated=None,
                    allow_unbound=None, _lock_fds=None,
                    _derived=None) -> dict:
    doc = _load_journal(
        directory, key, allow_unauthenticated,
        allow_unbound,
        _lock_fds[0] if _lock_fds else None,
        _derived=_derived)
    if doc is None:
        orphans = []
        _orphan_re = re.compile(
            r"(?:\.journal-(?:stage|backup)-[0-9a-f]{16}-"
            r"[A-Za-z0-9][A-Za-z0-9_.+\- ]*"
            r"|\.journal-tmp-[0-9a-f]{16})")
        for child in sorted(directory.iterdir()):
            if _orphan_re.fullmatch(child.name) \
                    and _regular(child):
                os.unlink(child)
                orphans.append(child.name)
        if orphans:
            _fsync_dir(directory)
            return {"action": "orphans_cleaned",
                    "files": orphans,
                    "auth_mode": "no_journal"}
        return {"action": "none", "files": [],
                "auth_mode": "no_journal"}

    entries = doc["files"]
    _expected = doc["auth"].get("dir_binding") \
        if type(doc.get("auth")) is dict else None
    if "override" in doc["auth_mode"]:
        _expected = None  # operator-authorized mismatch
    # Classify every target before touching anything.
    states = []
    for entry in entries:
        target = directory / entry["name"]
        if os.path.lexists(target):
            if not _regular(target):
                raise PublishRefused(
                    f"publish recovery: target aliased "
                    f"{entry['name']}; journal kept")
            current = _sha(target.read_bytes())
            if current == entry["new_sha256"]:
                states.append("new")
            elif entry["old_sha256"] is not None \
                    and current == entry["old_sha256"]:
                states.append("old")
            else:
                raise PublishRefused(
                    f"publish recovery: {entry['name']} "
                    "carries neither old nor new sha "
                    "(foreign modification); journal kept, "
                    "refusing to guess")
        elif entry["old_sha256"] is None:
            states.append("old")
        else:
            states.append("missing")

    commit_new = states[-1] == "new" and \
        entries[-1]["old_sha256"] != \
        entries[-1]["new_sha256"]
    if commit_new:
        # Roll forward: remaining staged files verified
        # by sha before any swap.
        for entry, state in zip(entries, states):
            if state == "new":
                continue
            staged = directory / entry["staged"]
            if not _regular(staged) or _sha(
                    staged.read_bytes()) \
                    != entry["new_sha256"]:
                raise PublishRefused(
                    f"publish recovery: staged "
                    f"{entry['name']} missing/sha "
                    "mismatch; journal kept")
        for entry, state in zip(entries, states):
            if state != "new":
                _assert_dir_identity(
                    directory, _lock_fds, _expected)
                _recheck(directory, entry, state)
                os.chmod(directory / entry["staged"],
                         entry["mode"])
                os.replace(directory / entry["staged"],
                           directory / entry["name"])
        _fsync_dir(directory)
        _assert_dir_identity(directory, _lock_fds, _expected)
        _cleanup(directory, doc)
        return {"action": "rolled_forward",
                "files": [e["name"] for e in entries],
                "auth_mode": doc["auth_mode"]}
    # Roll back: backups verified by sha before any swap.
    for entry, state in zip(entries, states):
        if state == "old":
            continue
        if entry["old_sha256"] is None:
            continue  # created by publish; unlink below
        backup = directory / entry["backup"]
        if not _regular(backup) or _sha(
                backup.read_bytes()) \
                != entry["old_sha256"]:
            raise PublishRefused(
                f"publish recovery: backup "
                f"{entry['name']} missing/sha mismatch; "
                "journal kept")
    for entry, state in reversed(list(zip(entries, states))):
        if state == "old":
            continue
        target = directory / entry["name"]
        _assert_dir_identity(directory, _lock_fds, _expected)
        _recheck(directory, entry, state)
        if entry["old_sha256"] is None:
            os.unlink(target)
        else:
            os.chmod(directory / entry["backup"],
                     entry["mode"])
            os.replace(directory / entry["backup"], target)
    _fsync_dir(directory)
    _cleanup(directory, doc)
    return {"action": "rolled_back",
            "files": [e["name"] for e in entries],
            "auth_mode": doc["auth_mode"]}


def publish_files(directory, writes, *,
                  _crash_hook=None, key=None):
    """Journaled publish of [(name, bytes), ...] in order
    (commit marker last). Returns the txid.

    Refuses when a journal is already present (recovery
    owed), on aliased targets, junk names/bytes. A normal
    OSError mid-swap rolls back through the journal; a
    SimulatedCrash from _crash_hook (test fault) leaves
    journal+staged+backups exactly as process death
    would, for recover_publish."""
    directory = _check_dir(directory)
    journal_key, _key_source = _journal_key(key)
    if os.path.lexists(_journal_path(directory)):
        raise PublishRefused(
            "publish journal present; crash recovery "
            "owed before publishing (recover_publish)")
    if type(writes) is not list or not writes:
        raise PublishRefused("publish writes junk/empty")
    prepared = []
    seen = set()
    for item in writes:
        if type(item) is not tuple or len(item) != 2:
            raise PublishRefused("publish write junk")
        name, raw = item
        name = _check_name(name)
        if name in seen:
            raise PublishRefused(
                f"publish duplicate file {name}")
        seen.add(name)
        if type(raw) is not bytes:
            raise PublishRefused(
                f"publish bytes junk for {name}")
        target = directory / name
        if os.path.lexists(target) and not _regular(target):
            raise PublishRefused(
                f"publish target aliased: {name}")
        prepared.append((name, raw))

    txid = secrets.token_hex(8)
    _lock_fd = _acquire_lock(directory)
    if os.path.lexists(_journal_path(directory)):
        _release_lock(_lock_fd)
        raise PublishRefused(
            "publish journal appeared under lock; crash "
            "recovery owed before publishing "
            "(recover_publish)")
    entries = []
    staged_paths = []
    try:
        for name, raw in prepared:
            target = directory / name
            mode = (target.stat().st_mode & 0o7777
                    if target.exists() else 0o644)
            staged = f"{_STAGE_PREFIX}{txid}-{name}"
            _write_fsync(directory / staged, raw, mode)
            staged_paths.append(directory / staged)
            backup = None
            old_sha = None
            if target.exists():
                old_raw = target.read_bytes()
                old_sha = _sha(old_raw)
                backup = f"{_BACKUP_PREFIX}{txid}-{name}"
                _write_fsync(directory / backup,
                             old_raw, mode)
                staged_paths.append(directory / backup)
            entries.append({
                "name": name, "staged": staged,
                "backup": backup,
                "new_sha256": _sha(raw),
                "old_sha256": old_sha, "mode": mode})
        binding = _dir_binding(directory, _lock_fd[0])
        if journal_key is not None:
            auth = {"mode": "hmac-sha256",
                    "key_id": _key_id(journal_key),
                    "dir_binding": binding}
            body = {"schema": _SCHEMA, "txid": txid,
                    "files": entries, "auth": auth}
            auth = {**auth,
                    "mac": _journal_mac(journal_key, body)}
        else:
            auth = {"mode": "unauthenticated_no_key",
                    "dir_binding": binding}
        doc = {"schema": _SCHEMA, "txid": txid,
               "files": entries, "auth": auth}
        journal_raw = (json.dumps(
            doc, indent=2, sort_keys=True,
            allow_nan=False) + "\n").encode("utf-8")
        if os.path.lexists(_journal_path(directory)):
            raise PublishRefused(
                "publish journal appeared during staging "
                "(mixed-version overlap); crash recovery "
                "owed before publishing (recover_publish)")
        tmp = directory / f".journal-tmp-{txid}"
        _write_fsync(tmp, journal_raw, 0o644)
        os.replace(tmp, _journal_path(directory))
        _fsync_dir(directory)
    except BaseException:
        # Before the prepare point targets are untouched;
        # staged/backup/journal-tmp are orphans. Remove
        # what we made (a real crash here leaves orphans
        # recover_publish cleans; same end state).
        for path in staged_paths:
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.unlink(directory / f".journal-tmp-{txid}")
        except OSError:
            pass
        _release_lock(_lock_fd)
        raise

    try:
        for index, entry in enumerate(entries):
            # A mixed-version publisher that slipped the
            # lock domain (legacy lock unlinked under it
            # by a /2 publisher) must not swap under us:
            # the journal on disk must still be ours.
            _assert_dir_identity(
                directory, _lock_fd, binding)
            if not _regular(_journal_path(directory)) or \
                    _journal_path(directory).read_bytes() \
                    != journal_raw:
                raise PublishRefused(
                    "publish journal replaced foreign "
                    "mid-swap (mixed-version overlap); "
                    "recovery owed, refusing")
            _recheck(directory, entry, "old")
            os.chmod(directory / entry["staged"],
                     entry["mode"])
            os.replace(directory / entry["staged"],
                       directory / entry["name"])
            if _crash_hook is not None:
                _crash_hook(index, entry["name"])
        _fsync_dir(directory)
        _assert_dir_identity(directory, _lock_fd, binding)
        _cleanup(directory, doc)
    except SimulatedCrash:
        raise
    except (OSError, KeyboardInterrupt) as exc:
        try:
            # Captured derived key, never re-derived from
            # a possibly rotated/removed env mid-publish.
            result = _recover_locked(
                directory, _derived=journal_key,
                allow_unauthenticated=journal_key is None,
                _lock_fds=_lock_fd)
        except PublishRefused as rb_exc:
            raise PublishRefused(
                f"publish failed ({exc}) and rollback "
                f"refused: {rb_exc}") from exc
        raise PublishRefused(
            f"publish failed and "
            f"{result['action'].replace('_', ' ')}: "
            f"{exc}") from exc
    finally:
        _release_lock(_lock_fd)
    return txid
