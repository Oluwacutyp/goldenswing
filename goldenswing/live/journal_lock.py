"""Crash-safe mutual exclusion for the append-only journal.

The journal is a plain file and sequence numbers are derived from the line
count, so concurrent writers would duplicate seqs and interleave lines.
This module is the transaction boundary everything journal-related flows
through.

Design:
- Inter-process: fcntl.flock(LOCK_EX). The OS releases the lock when the
  holder dies, so a crashed process can NEVER leave a stale lock behind.
  (PID lockfiles cannot promise this.) Crash recovery is safe by
  construction: the next acquirer always gets a clean lock.
- Intra-process: re-entrant via a process-local hold count, so a helper
  that appends (and locks) can be called inside a larger transaction
  (which also locks) without self-deadlock. Thread-safe via a mutex.

Torn-tail recovery: if a previous writer died mid-append, the file may end
with a partial line (no trailing newline). On acquisition we truncate back
to the last newline. Rationale: we always terminate records with "\\n", so
a final line WITHOUT one was never a complete record — and letting the
next append glue onto it would destroy two records instead of zero.

Contract:
- Every journal WRITE happens inside journal_transaction().
- blocking=False lets a tick detect a contested journal (recovery in
  progress) and skip its cycle cleanly instead of queuing behind it.
- Reads tolerate a torn tail (the parser skips bad lines), but writers
  always repair it first, so seq derivation (line count + 1) is stable
  inside the transaction.
"""
from __future__ import annotations

import errno
import hashlib
import json
import logging
import math
import os
import stat
import threading
import time
from contextlib import contextmanager

try:
    import fcntl
except ImportError:  # Windows (the live MT5 box): msvcrt byte-range locks
    fcntl = None
    import msvcrt

log = logging.getLogger(__name__)


def _lock_exclusive(f, blocking: bool, _msvcrt=None) -> bool:
    """Take the exclusive lock on open file ``f``. False = contested
    (non-blocking only); raises on a real locking failure."""
    if fcntl is not None and _msvcrt is None:
        flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.flock(f.fileno(), flags)
        except BlockingIOError:
            return False
        return True
    # msvcrt.locking locks a byte range from the current position and
    # raises OSError when another process holds it. LK_LOCK retries
    # internally for only ~10s then raises — but flock(LOCK_EX)
    # semantics (what every blocking caller here expects) wait as
    # long as the holder holds. A recovery holding the journal
    # past 10s made every blocking acquirer on Windows raise
    # instead of queue, so blocking acquisition polls LK_NBLCK
    # until it lands, matching flock.
    while True:
        f.seek(0)
        try:
            (_msvcrt or msvcrt).locking(
                f.fileno(), (_msvcrt or msvcrt).LK_NBLCK, 1)
            return True
        except OSError as exc:
            # Only lock contention is retryable/reportable as
            # contested; a real failure (EINVAL, bad fd) polled
            # forever when blocking and masqueraded as a holder
            # when not (conc4a).
            if exc.errno not in (errno.EACCES, errno.EAGAIN,
                                 errno.EDEADLK):
                raise
            if not blocking:
                return False
            time.sleep(0.05)


def _unlock(f) -> None:
    if fcntl is not None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        return
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

_state_lock = threading.Lock()
# (lock_path, thread_ident) -> [fileobj, hold_count]
# Thread-local: re-entrancy applies only within the SAME thread. A different
# thread is a genuinely different contender — it must go through flock
# (which serializes across file descriptions even in one process), so
# blocking=False correctly reports contention instead of barging in.
_holds: dict[tuple[str, int], list] = {}


def _key(lock_path: str) -> tuple[str, int]:
    return (lock_path, threading.get_ident())


def _sibling_path(journal_path: str, suffix: str) -> str:
    """Journal sibling (lock/skips) filename, bounded (win5c).

    A journal name near the 255-byte component limit made
    "<journal>.lock" itself uncreatable (ENAMETOOLONG) although
    the journal path validated fine.  Long names get a
    truncated stem + hash of the full journal path, so two
    journals differing only past the truncation still get
    distinct siblings.  Normal names keep the established
    "<journal><suffix>" spelling."""
    directory, name = os.path.split(journal_path)
    if len((name + suffix).encode("utf-8", "surrogatepass")) <= 255:
        return journal_path + suffix
    digest = hashlib.sha256(
        journal_path.encode("utf-8", "surrogatepass")
    ).hexdigest()[:16]
    stem = name
    while len((stem + "-" + digest + suffix).encode(
            "utf-8", "surrogatepass")) > 255 and stem:
        stem = stem[:-1]
    return os.path.join(directory, f"{stem}-{digest}{suffix}")


def _repair_torn_tail(journal_path: str) -> None:
    """Truncate a partial final line left by a crashed writer."""
    if not os.path.exists(journal_path):
        return
    if not stat.S_ISREG(os.stat(journal_path).st_mode):
        # FIFO/device/dir at the journal path (win5c): getsize
        # read 0 for a FIFO and the append then blocked.
        raise OSError(
            f"journal path is not a regular file: {journal_path}")
    if os.path.getsize(journal_path) == 0:
        return
    with open(journal_path, "rb+") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        # Scan back in bounded windows for the last \n.  A torn
        # line longer than one window has no newline in the
        # final window — the old code read that as "single torn
        # line is the whole file" and truncated the WHOLE
        # journal to 0.  Only a file with no newline anywhere
        # truncates to 0.
        end = size
        while end > 0:
            window = min(end, 65536)
            f.seek(end - window)
            tail = f.read(window)
            if end == size and tail.endswith(b"\n"):
                return  # clean
            idx = tail.rfind(b"\n")
            if idx != -1:
                f.truncate(end - window + idx + 1)
                f.flush()
                os.fsync(f.fileno())
                return
            end -= window
        f.truncate(0)  # no complete line anywhere
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def journal_transaction(journal_path: str, blocking: bool = True):
    """Exclusive transaction boundary for journal writes.

    blocking=True (default): wait for the lock. Use for the reconnection
      sequence and standalone appends.
    blocking=False: yields True if the lock was acquired, False if contested.
      Use for normal ticks: a contested journal means recovery is in
      progress, so the tick skips its cycle instead of evaluating
      mid-recovery state.

    The lock is held across the whole `with` body — the reconnection
    sequence keeps it from the first reconcile append through the final
    monitor check, making the batch one atomic unit. Crash-safe: the OS
    frees the lock if the holder dies.
    """
    # Canonical spelling: the same journal reached by a
    # relative and an absolute path must share ONE hold key —
    # two spellings made a nested same-thread transaction flock
    # against itself and deadlock (concurrency lane).
    # realpath, not abspath: a symlinked spelling of the same
    # journal took a DIFFERENT lock file, so two writers
    # derived duplicate seqs concurrently (journal4a).
    # Device/ADS paths fail closed like every journal seam.
    if type(blocking) is not bool:
        raise TypeError("blocking must be a bool")
    from goldenswing.state_io import validate_state_path
    journal_path = os.path.realpath(str(validate_state_path(
        journal_path, what="journal path")))
    lock_path = _sibling_path(journal_path, ".lock")
    os.makedirs(os.path.dirname(os.path.abspath(lock_path)), exist_ok=True)
    key = _key(lock_path)

    with _state_lock:
        hold = _holds.get(key)
        if hold is not None:
            hold[1] += 1
            reentrant = True
        else:
            reentrant = False
    if reentrant:
        try:
            yield True
        finally:
            with _state_lock:
                h = _holds.get(key)
                if h is not None:
                    h[1] -= 1
        return

    # a+ never truncates: truncating a byte-locked file
    # is refused on Windows (contested would raise, not
    # report False), and the lock file carries no content.
    # Identity loop (win5c): if the lock file was unlinked and
    # recreated while we waited, flocking the old inode does
    # not exclude a writer who locks the new file — both would
    # derive the same seq.  Verify the locked inode is still
    # the file at lock_path; otherwise re-acquire.  A FIFO /
    # device / directory at the lock path is refused, never
    # locked as if it were the lock file.
    if os.path.islink(lock_path):
        # A planted symlink lock locks an arbitrary target
        # file instead of the journal's own lock (journal5a).
        raise OSError(
            f"journal lock path is a symlink: {lock_path}")
    if os.path.exists(lock_path) and not stat.S_ISREG(
            os.stat(lock_path).st_mode):
        raise OSError(
            "journal lock path is not a regular file: "
            f"{lock_path}")
    f = None
    for _attempt in range(100):
        f = open(lock_path, "a+", encoding="utf-8",
                 errors="replace")
        try:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise OSError(
                    "journal lock path is not a regular file: "
                    f"{lock_path}")
            if not _lock_exclusive(f, blocking):
                f.close()
                yield False
                return
            held = os.fstat(f.fileno())
            try:
                on_disk = os.stat(lock_path)
            except OSError:
                on_disk = None
            if on_disk is not None and (
                    on_disk.st_dev, on_disk.st_ino) == (
                    held.st_dev, held.st_ino):
                break
            # Stale inode: drop it and lock the current file.
            try:
                _unlock(f)
            except OSError:
                pass
            f.close()
            f = None
        except BaseException:
            if f is not None:
                f.close()
            raise
    if f is None:
        raise OSError(
            f"journal lock file keeps being replaced: {lock_path}")

    with _state_lock:
        _holds[key] = [f, 1]
    try:
        _repair_torn_tail(journal_path)
        yield True
    finally:
        with _state_lock:
            _holds.pop(key, None)
        try:
            _unlock(f)
        except OSError:
            # Closing the fd releases the OS lock regardless; an
            # unlock failure must not mask the body's exception
            # or fail a successful transaction (conc4a).
            log.warning("journal unlock failed for %s; "
                        "close releases it", lock_path)
        finally:
            f.close()


# ---------------------------------------------------------------------------
# Timeout wrapper: bound blocking calls made while the journal lock is held.
#
# Health checks, broker fetches and backfills run inside the journal
# transaction (init holds it across the whole sequence; ticks hold it across
# the cycle). A hung network call must never hold the lock forever, so every
# such call goes through call_with_timeout().
# ---------------------------------------------------------------------------

class _CallOutcome:
    """One-shot box carrying a worker thread's result across the join.

    Single writer (the worker thread), single reader (the joining thread).
    Thread.join() on a finished thread is a memory barrier, so the box needs
    no lock — provided it is ONLY read after join() confirms the worker has
    finished. Reading it while the worker is alive would race a half-written
    box, which is why call_with_timeout() is strict about the read ordering.
    """
    __slots__ = ("settled", "value", "error")

    def __init__(self):
        self.settled = False
        self.value = None
        self.error = None


def call_with_timeout(fn, timeout_s, *, label="call"):
    """Run fn() in a daemon thread; return its value or re-raise its error.

    Raises TimeoutError if fn() is still running after timeout_s seconds.
    A timed-out worker is abandoned, never killed: fn must never take the
    journal lock (it runs in a different thread, so per-thread re-entrancy
    does not apply — a lock attempt would deadlock against the holder), and
    as a daemon thread the abandoned worker cannot block interpreter
    shutdown. (concurrent.futures.ThreadPoolExecutor is unsuitable here: its
    workers are non-daemon and its atexit hook joins them, so a hung future
    would wedge process exit.)

    Exception transparency: anything fn() raises — including
    KeyboardInterrupt/SystemExit — is re-raised in the calling thread.
    Python 3 appends the re-raise frame to the worker's original
    __traceback__, so the true origin is preserved, not masked.
    """
    if not callable(fn):
        raise TypeError("fn must be callable")
    if type(label) is not str:
        raise TypeError("label must be an exact str")
    if type(timeout_s) not in (int, float):
        # ValueError is this API's documented contract.
        raise ValueError(
            f"timeout_s must be positive, got {timeout_s!r}")
    try:
        timeout_s = float(timeout_s)
    except OverflowError:
        # float(10**400) crashed untyped (journal4a).
        raise ValueError(
            f"timeout_s must be positive, got {timeout_s!r}") from None
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError(f"timeout_s must be positive, got {timeout_s!r}")
    outcome = _CallOutcome()

    def _target():
        try:
            outcome.value = fn()
        except BaseException as exc:
            outcome.error = exc
        finally:
            outcome.settled = True

    worker = threading.Thread(target=_target, daemon=True,
                              name=f"watchdog-{label}")
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        raise TimeoutError(f"{label} timed out after {timeout_s:g}s")
    assert outcome.settled, (
        f"watchdog-{label}: thread finished without settling the outcome")
    if outcome.error is not None:
        raise outcome.error
    return outcome.value


# ---------------------------------------------------------------------------
# Atomic append path: the ONLY sanctioned way to add a journal record.
#
# Sequence numbers derive from the line count, so deriving them outside the
# lock is a TOCTOU race: two concurrent writers read the same count and emit
# colliding seqs (and worse, colliding seq-derived trade_ids). The count is
# only meaningful inside the lock anyway — acquisition repairs a torn tail
# first, and _journal_length counts non-blank lines, so a torn partial line
# observed outside the lock would corrupt the count by one.
# ---------------------------------------------------------------------------

def _journal_length(journal_path: str) -> int:
    """Number of complete records in the journal.

    MUST be called with the journal lock held: only then has any torn tail
    been repaired, making the count exact and stable for the critical section.
    """
    if not os.path.exists(journal_path):
        return 0
    with open(journal_path, encoding="utf-8",
              errors="replace") as f:
        return sum(1 for line in f if line.strip())


def append_journal_record(journal_path: str, record: dict) -> int:
    """Append one record, assigning its sequence number atomically.

    Derives seq, stamps record["seq"], appends with fsync — all inside one
    journal_transaction. Returns the assigned seq. Callers must NEVER compute
    seq themselves; any seq-derived content (e.g. default trade_ids) has to be
    resolved inside this critical section too.
    """
    if not isinstance(record, dict):
        raise TypeError(
            f"journal record must be a dict, "
            f"got {type(record).__name__}")

    def check_keys(value):
        # {1: "a", "1": "b"} wrote duplicate wire keys;
        # lying str-subclass keys collapse; deep nesting
        # crashed untyped (journal5a).
        seen: set[int] = set()
        stack = [(value, 0)]
        while stack:
            node, depth = stack.pop()
            if depth > 64:
                raise TypeError("journal record nesting too deep")
            if id(node) in seen:
                continue
            if isinstance(node, dict):
                seen.add(id(node))
                for key, sub in dict.items(node):
                    if type(key) is not str:
                        raise TypeError(
                            "journal record keys must be exact "
                            f"str, got {type(key).__name__}")
                    stack.append((sub, depth + 1))
            elif isinstance(node, (list, tuple)):
                seen.add(id(node))
                stack.extend((sub, depth + 1) for sub in node)

    check_keys(record)
    from goldenswing.state_io import validate_state_path
    journal_path = str(validate_state_path(
        journal_path, what="journal path"))
    os.makedirs(os.path.dirname(os.path.abspath(journal_path)), exist_ok=True)
    with journal_transaction(journal_path):
        seq = _journal_length(journal_path) + 1
        # Stamp a copy: the caller's record claimed a seq
        # even when the write then failed (journal4a).
        stamped = {**record, "seq": seq}
        # Serialize BEFORE opening: a huge-int record raised
        # inside f.write(json.dumps(...)) after open("a") had
        # already created an empty journal file (journal5a).
        from goldenswing.finite import sanitize_finite
        line = json.dumps(sanitize_finite(stamped),
                          allow_nan=False) + "\n"
        if os.path.exists(journal_path) and not stat.S_ISREG(
                os.stat(journal_path).st_mode):
            raise OSError(
                f"journal path is not a regular file: {journal_path}")
        with open(journal_path, "a", encoding="utf-8", errors="replace") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
    dict.__setitem__(record, "seq", seq)
    return seq


# ---------------------------------------------------------------------------
# Tick policy: how normal cycles behave when the journal is contested.
#
# A contested journal means the reconnection sequence holds the lock, i.e.
# recovery is in progress. The tick must NOT evaluate mid-recovery state
# (partially reconciled journal, unmarked suspect zones, stale heat).
#
# Policy: skip-fast, skip-visibly, skip-healably.
# - Skip-fast: bounded retry for the just-missed-it case, then give up. Never
#   block indefinitely — a hung recovery must not wedge the tick loop, and
#   waiting workers must not pile up behind it.
# - Skip-visibly: every contention skip is recorded in <journal>.skips.json.
#   N consecutive contention skips fire on_alert once per streak (default 3)
#   — a lock held across multiple tick intervals is pathological (or a
#   genuinely huge backfill) and the operator should know. This mirrors the
#   gap-escalation philosophy: automatic mechanism, human on pathology.
# - Skip-healably: a skip defers work, it never loses it. CALLER CONTRACT:
#   tick_fn must process bars from tracker.last_idx + 1 (catch-up), never
#   assume one-bar-per-tick. The next tick then replays the deferred bars
#   deterministically. (Same principle as the journal itself.)
#
# Note: the reconnection sequence already runs one monitor.check() at its
# end, so a skipped tick misses no evaluation — it avoids a duplicate.
# ---------------------------------------------------------------------------

def _skip_state_path(journal_path: str) -> str:
    return _sibling_path(journal_path, ".skips.json")


#: Serializes skip-state read-modify-write in-process (conc4a):
#: concurrent tick threads each loaded, incremented and saved
#: over each other — counts were lost, and the fixed
#: "<path>.tmp" name let writers interleave/crash on replace.
_skip_state_lock = threading.RLock()


def _skip_count(value) -> int:
    """A count from the skip file: exact non-negative int or 0.
    A corrupt/partial file ("many", null, -3, 1.5) crashed the
    tick on ``+ 1`` instead of restarting the count."""
    if type(value) is not int or value < 0 or value > 10 ** 9:
        return 0
    return value


def _load_skip_state(path: str) -> dict:
    try:
        from goldenswing.state_io import loads_state_json, read_state_text
        d = loads_state_json(read_state_text(path))
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d["consecutive_contention_skips"] = _skip_count(
        d.get("consecutive_contention_skips"))
    d["total_contention_skips"] = _skip_count(
        d.get("total_contention_skips"))
    d["alerted_for_streak"] = d.get("alerted_for_streak") is True
    return d


def _save_skip_state(path: str, state: dict) -> None:
    # Seam write (win5c): unique tmp, fsync file + directory,
    # validated destination; the hand-rolled copy skipped the
    # directory fsync and destination validation.
    from goldenswing.state_io import atomic_write_json
    atomic_write_json(path, state)


def _reset_contention_streak(journal_path: str) -> None:
    with _skip_state_lock:
        st = _load_skip_state(_skip_state_path(journal_path))
        if st.get("consecutive_contention_skips"):
            st["consecutive_contention_skips"] = 0
            st["alerted_for_streak"] = False
            _save_skip_state(_skip_state_path(journal_path), st)


def _record_contention_skip(journal_path: str, alert_after: int,
                            on_alert) -> None:
    p = _skip_state_path(journal_path)
    msg = None
    with _skip_state_lock:
        st = _load_skip_state(p)
        st["consecutive_contention_skips"] += 1
        st["total_contention_skips"] += 1
        st["last_skip_ts"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        n = st["consecutive_contention_skips"]
        if n >= alert_after and not st.get("alerted_for_streak"):
            st["alerted_for_streak"] = True
            msg = (f"journal contested for {n} consecutive ticks "
                   f"({journal_path}): recovery may be stuck")
        _save_skip_state(p, st)
    # Alert outside the lock: a callback that re-enters tick
    # accounting must not queue behind itself.
    if msg is not None:
        log.warning(msg)
        if on_alert is not None:
            try:
                on_alert(msg)
            except Exception:
                log.exception("on_alert failed for contention skip")


def run_tick_guarded(journal_path: str, tick_fn, *,
                     retry_attempts: int = 3, retry_delay_s: float = 5.0,
                     contention_alert_after: int = 3,
                     on_alert=None) -> tuple[str, object]:
    """Run one tick cycle, handling journal contention.

    Returns ("ran", tick_fn_result) or ("skipped", reason).

    tick_fn(journal_path) holds the journal lock for its whole body: health
    gate, T1–T4, journal appends, monitor check. It must be idempotent w.r.t.
    missed bars (process from tracker.last_idx + 1).

    On contention: retry a bounded number of times (the sequence may be
    seconds from finishing), then skip. A skip is routine — logged, counted,
    and healed by the next tick — not an error, so this returns normally
    rather than raising.
    """
    # Degenerate policy args crashed untyped inside range()/
    # sleep() or alerted every tick (journal4a).
    if not callable(tick_fn):
        raise TypeError("tick_fn must be callable")
    if type(retry_attempts) is not int \
            or not 1 <= retry_attempts <= 1000:
        raise ValueError(
            f"retry_attempts must be an exact int >= 1, "
            f"got {retry_attempts!r}")
    if type(retry_delay_s) not in (int, float) \
            or not math.isfinite(retry_delay_s) \
            or not 0 <= retry_delay_s <= 3600:
        raise ValueError(
            f"retry_delay_s must be finite >= 0, "
            f"got {retry_delay_s!r}")
    if type(contention_alert_after) is not int \
            or not 1 <= contention_alert_after <= 10 ** 6:
        raise ValueError(
            f"contention_alert_after must be an exact int >= 1, "
            f"got {contention_alert_after!r}")
    for attempt in range(retry_attempts):
        with journal_transaction(journal_path, blocking=False) as acquired:
            if acquired:
                _reset_contention_streak(journal_path)
                return ("ran", tick_fn(journal_path))
        if attempt < retry_attempts - 1:
            time.sleep(retry_delay_s)
    log.info("tick skipped: journal contested (recovery in progress)")
    _record_contention_skip(journal_path, contention_alert_after, on_alert)
    return ("skipped", "contention: journal locked (recovery in progress)")
