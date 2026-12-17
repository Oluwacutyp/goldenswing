"""Warm-resume state store — restart mid-stream, don't replay 11k bars.

The live loop keeps a rolling bar buffer (default 2000 H1 bars — more
than the reader's deepest warmup: 800-bar pools, 252-bar ATR
percentile, ~1440-bar daily EMA).  The store persists:

- ``bars.pkl`` — the rolling OHLCV buffer (pickle; corruption is
  reported, never silently used),
- ``meta.json`` — last processed bar time, last signal bar, instrument,
- ``playbooks/<name>.json`` — playbook working state (pending setups,
  cursors), via the ``Playbook.export_state / import_state`` hook.

On restart: load the buffer, fetch only the missing bars from the
feed, re-read.  The tail states match a full-history run to within
indicator warmup — the cold-start path (full fetch + full read)
remains the fallback and the reference.

The store never touches risk state (``RiskGuards`` owns its file) or
the journal (append-only) — those are separate concerns with their
own durability contracts.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import pickle
import re
import stat
import tempfile
import threading
import time
from pathlib import Path

import pandas as pd

from ..state_io import (
    MAX_STATE_BYTES,
    atomic_write_json,
    canonical_lock_key,
    fsync_dir,
    loads_state_json,
    read_state_bytes,
    read_state_text,
    replace_with_retry,
    validate_state_dir,
    validate_state_path,
)

#: Bars kept in the rolling buffer.  Must exceed the reader's deepest
#: lookback (800-bar pools, 252-bar ATR percentile, daily EMA ~1440).
BUFFER_BARS = 2000

#: One lock per store directory, process-wide (conc4a):
#: clear() rmtree racing another instance's save deleted its
#: tmp/dir mid-replace (crash) and load raced partial stores.
#: Every public op is one critical section per store path.
_STORE_LOCKS: dict[str, threading.RLock] = {}
_STORE_LOCKS_GUARD = threading.Lock()


def _store_lock(path: Path) -> threading.RLock:
    key = canonical_lock_key(path)
    with _STORE_LOCKS_GUARD:
        return _STORE_LOCKS.setdefault(key, threading.RLock())


def _locked(fn):
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class StateStore:
    def __init__(self, path: str | Path,
                 buffer_bars: int = BUFFER_BARS) -> None:
        # Degenerate dirs (""/"."/"/"/device) named cwd/root and
        # clear() deleted store-shaped files there (win6c); a
        # symlinked store dir writes/deletes through to its
        # victim.  The HMAC key sibling needs component room.
        self.path = validate_state_dir(path, what="state store dir")
        if len(self.path.name.encode(
                "utf-8", "surrogatepass")) > 246:
            raise ValueError(
                "state store dir name too long for its key file")
        if self.path.is_symlink():
            raise ValueError(
                f"state store dir is a symlink: {self.path}")
        if os.path.lexists(self.path) and not self.path.is_dir():
            # Existing file/FIFO at the store path (win7c):
            # loads read fresh {} (paths under a file lexist
            # False) while saves crashed on mkdir — silent
            # cold start masking a degenerate store.
            raise ValueError(
                f"state store path is not a directory: {self.path}")
        # Degenerate config falls back to the default buffer:
        # tail(-2) silently kept almost everything, tail(0)
        # kept nothing — neither is a buffer size.
        self.buffer_bars = (
            buffer_bars if isinstance(buffer_bars, int)
            and not isinstance(buffer_bars, bool)
            and 0 < buffer_bars <= 100_000 else BUFFER_BARS)
        self.load_error: str | None = None
        self._lock = _store_lock(self.path)

    def _swapped(self) -> bool:
        """Store dir swapped for a symlink / non-dir AFTER
        construction (win7c): saves wrote through to the
        victim store and loads read its state as ours.
        clear() already refused the swap; every op must."""
        return self.path.is_symlink() or (
            os.path.lexists(self.path) and not self.path.is_dir())

    def _assert_not_swapped(self) -> None:
        if self._swapped():
            raise OSError(
                f"state store dir swapped for a symlink/non-dir: "
                f"{self.path}")

    # ---------------------------------------------------------------- paths
    @property
    def _bars_path(self) -> Path:
        return self.path / "bars.pkl"

    @property
    def _meta_path(self) -> Path:
        return self.path / "meta.json"

    def _legacy_playbook_path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_" else "_"
                       for c in name)
        if safe != name or not safe:
            digest = hashlib.sha256(
                name.encode("utf-8", "surrogatepass")).hexdigest()[:8]
            safe = f"{safe or 'playbook'}-{digest}"
        return self.path / "playbooks" / f"{safe}.json"

    def _playbook_path(self, name: str) -> Path:
        name = str(name)
        # Canonical names keep their established file.  Any
        # other name (win5c): reserved device stems (CON.json
        # was refused by the seam, so that playbook could never
        # persist), case-only variants (Alpha/alpha merged on
        # the case-insensitive MT5 filesystem), huge names
        # (>255-byte component), and unicode-normalization
        # variants get a bounded sanitized stem + a hash of the
        # exact name, so distinct playbooks never share a file.
        # Lowercase reserved stems match the canonical shape
        # (win7c): "con"/"nul"/"com1" minted con.json, which
        # the seam refuses as a device — that playbook could
        # never persist.  Reserved names take the hashed branch.
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,40}", name) \
                and name.upper() not in (
                    {"CON", "PRN", "AUX", "NUL"}
                    | {f"COM{d}" for d in "0123456789"}
                    | {f"LPT{d}" for d in "0123456789"}):
            return self.path / "playbooks" / f"{name}.json"
        safe = "".join(c if c.isalnum() or c in "-_" else "_"
                       for c in name)
        safe = safe.strip("-_")[:40].rstrip("-_") or "playbook"
        digest = hashlib.sha256(
            name.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        return (self.path / "playbooks"
                / f"{safe}-{digest}.json")

    # Exec5: pickle.load on a forged bars.pkl executed code.
    # Pickles are HMAC-signed with a key OUTSIDE the store dir
    # (sibling file); unsigned/legacy/forged = corrupt cold
    # start, never loaded.
    @property
    def _key_path(self) -> Path:
        return self.path.parent / (self.path.name + ".hmac-key")

    def _read_sign_key(self) -> bytes | None:
        try:
            # A symlinked key is attacker-known key material
            # (planted link to a known file forges signed
            # pickles); a FIFO key blocks the read (win5c).
            info = self._key_path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                # Hardlinked key (win7c) is attacker-known key
                # material exactly like the planted symlink.
                return None
            # Bounded: a planted multi-MB "key" was read whole
            # into memory at every load (win6c).
            key = read_state_bytes(self._key_path, max_bytes=4096)
            return key if len(key) >= 16 else None
        except (OSError, ValueError):
            return None

    def _sign_key(self, create: bool = False) -> bytes | None:
        if os.path.lexists(self._key_path):
            return self._read_sign_key()
        if not create:
            return None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            key = os.urandom(32)
            try:
                fd = os.open(self._key_path,
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600)
            except FileExistsError:
                # Another process won the create race (win5c):
                # read its key (briefly, while it writes)
                # instead of failing this save outright.
                for _ in range(50):
                    existing = self._read_sign_key()
                    if existing is not None:
                        return existing
                    time.sleep(0.01)
                return None
            with os.fdopen(fd, "wb") as f:
                f.write(key)
                f.flush()
                os.fsync(f.fileno())
            # The key must be durable before any pickle signed
            # with it is: a crash that kept bars.pkl but lost
            # the key made the buffer permanently unreadable.
            fsync_dir(self.path.parent)
            return key
        except OSError:
            return None

    def _signed_pickle_bytes(self, obj) -> bytes:
        import io
        buf = io.BytesIO()
        pickle.dump(obj, buf, protocol=pickle.HIGHEST_PROTOCOL)
        payload = buf.getvalue()
        key = self._sign_key(create=True)
        if key is None:
            raise OSError("state store signing key unavailable")
        sig = hmac.new(key, payload, hashlib.sha256).digest()
        return b"GSSTATE1" + sig + payload

    def _load_signed_pickle(self, path: Path):
        raw = read_state_bytes(path)
        key = self._sign_key()
        if key is None or not raw.startswith(b"GSSTATE1") \
                or len(raw) <= 8 + 32:
            raise ValueError("unsigned state pickle refused")
        sig, payload = raw[8:40], raw[40:]
        expect = hmac.new(key, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expect):
            raise ValueError("state pickle signature mismatch")
        return pickle.loads(payload)

    def _atomic_pickle(self, dest: Path, obj) -> None:
        """Pickle via a UNIQUE tmp in the same directory:
        the fixed ``bars.pkl.tmp`` name let two writers
        interleave into one torn file and replace each
        other's state (the state_io seam's whole point)."""
        self._assert_not_swapped()
        data = self._signed_pickle_bytes(obj)
        if len(data) > MAX_STATE_BYTES:
            # Past the reader cap the buffer loads as corrupt
            # cold start (win7c); refuse, old buffer intact.
            raise OSError(
                f"state pickle oversized ({len(data)} > "
                f"{MAX_STATE_BYTES} bytes)")
        self.path.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=dest.name + ".",
                                   suffix=".tmp",
                                   dir=str(self.path))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            replace_with_retry(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        fsync_dir(self.path)

    # ----------------------------------------------------------------- bars
    @_locked
    def save_bars(self, df: pd.DataFrame) -> None:
        """Persist the rolling buffer (tail of ``df``)."""
        if not isinstance(df, pd.DataFrame):
            raise TypeError("bar buffer must be a DataFrame")
        self._atomic_pickle(
            self._bars_path, df.tail(self.buffer_bars))

    @_locked
    def load_bars(self) -> pd.DataFrame | None:
        """The persisted buffer, or None when there is nothing (or it
        is corrupt — corruption is reported, never silently used)."""
        if self._swapped():
            self.load_error = "state store dir swapped; cold start"
            return None
        if not os.path.lexists(self._bars_path):
            return None
        try:
            df = self._load_signed_pickle(self._bars_path)
            if not isinstance(df, pd.DataFrame):
                raise TypeError(
                    f"bar buffer is not a frame "
                    f"(got {type(df).__name__})")
            df = df.sort_index()
            # defensive: drop any duplicated timestamps, keep the last
            df = df[~df.index.duplicated(keep="last")]
            return df
        except Exception as exc:
            self.load_error = f"bar buffer unreadable ({exc}); cold start"
            return None

    # ----------------------------------------------------------------- meta
    @_locked
    def save_meta(self, meta: dict) -> None:
        if not isinstance(meta, dict):
            raise TypeError("meta must be a dict")
        self._assert_not_swapped()
        self.path.mkdir(parents=True, exist_ok=True)
        # timestamps -> isoformat for JSON safety
        clean = {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                 for k, v in meta.items()}
        atomic_write_json(self._meta_path, clean, indent=1)

    @_locked
    def load_meta(self) -> dict:
        if self._swapped():
            self.load_error = "state store dir swapped; cold start"
            return {}
        if not os.path.lexists(self._meta_path):
            return {}
        try:
            data = loads_state_json(read_state_text(self._meta_path))
            if not isinstance(data, dict):
                raise TypeError("meta is not an object")
            return data
        except Exception as exc:
            self.load_error = f"meta unreadable ({exc}); cold start"
            return {}

    # ------------------------------------------------------------- playbooks
    @_locked
    def save_playbook(self, name: str, state: dict) -> None:
        if not isinstance(state, dict):
            raise TypeError("playbook state must be a dict")
        self._assert_not_swapped()
        p = self._playbook_path(name)
        if os.path.lexists(p.parent) and (
                p.parent.is_symlink() or not p.parent.is_dir()):
            # Ancestor-symlink write-through: playbooks/ planted
            # as a link wrote every playbook into the victim
            # directory (win6c).
            raise OSError(
                f"playbooks dir is not a real directory: {p.parent}")
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, state, indent=1)

    @_locked
    def load_playbook(self, name: str) -> dict:
        if self._swapped():
            self.load_error = "state store dir swapped; cold start"
            return {}
        p = self._playbook_path(name)
        if os.path.lexists(p.parent) and (
                p.parent.is_symlink() or not p.parent.is_dir()):
            # Ancestor-symlink read-through (win7c): save
            # refused it, load read the victim's playbook.
            self.load_error = (
                "playbooks dir is not a real directory; cold start")
            return {}
        if not os.path.lexists(p):
            # Pre-win5c file for a non-canonical name (e.g.
            # Alpha.json): warm resume must not cold-start
            # just because the naming got safer.  A dangling
            # symlink at either spelling is corrupt state with
            # a named load_error, never a silent fresh {} — and
            # a device-shaped legacy name (CON.json) is never
            # opened at all (win6c).
            legacy = self._legacy_playbook_path(str(name))
            try:
                validate_state_path(legacy, what="legacy state")
            except ValueError:
                return {}
            if legacy != p and os.path.lexists(legacy):
                p = legacy
            else:
                return {}
        try:
            data = loads_state_json(read_state_text(p))
            if not isinstance(data, dict):
                raise TypeError("playbook state is not an object")
            return data
        except Exception as exc:
            # Was silent: a corrupt playbook state vanished
            # without a trace.  Report like every other load.
            self.load_error = (
                f"playbook state unreadable ({exc}); cold start")
            return {}

    # -------------------------------------------------------- paper state
    @property
    def _paper_path(self) -> Path:
        return self.path / "paper.json"

    @_locked
    def save_paper(self, state: dict) -> None:
        """Persist the paper executor snapshot (cron --once resume)."""
        if not isinstance(state, dict):
            raise TypeError("paper state must be a dict")
        self._assert_not_swapped()
        self.path.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._paper_path, state, indent=1,
                          default=str)

    @_locked
    def load_paper(self) -> dict:
        if self._swapped():
            self.load_error = "state store dir swapped; cold start"
            return {}
        p = self._paper_path
        if not os.path.lexists(p):
            return {}
        try:
            data = loads_state_json(read_state_text(p))
            if not isinstance(data, dict):
                raise TypeError("paper state is not an object")
            return data
        except Exception as exc:
            self.load_error = f"paper state unreadable ({exc}); cold start"
            return {}

    # ------------------------------------------- multi-TF stack (MTF)
    @property
    def _stack_path(self) -> Path:
        return self.path / "stack.pkl"

    @_locked
    def save_stack(self, frames: dict) -> None:
        """Persist the all-timeframe stack (one frame per TF).

        Tailed per TF so the file stays bounded (D1 800, H4 1500,
        H1 2000, M15/M30/M5 4000 bars).  Cursors live in ``meta.json``
        under ``stack_cursors`` (see ``save_meta`` callers).  A store
        without ``stack.pkl`` is a pre-MTF store: callers cold-start
        the stack from the feed (forward-compatible, never an error).
        """
        if not isinstance(frames, dict):
            raise TypeError("stack frames must be a dict")
        caps = {"D1": 800, "H4": 1500, "H1": 2000,
                "M15": 4000, "M30": 4000, "M5": 4000}
        tailed = {}
        for tf, df in frames.items():
            if df is None:
                continue
            if not isinstance(df, pd.DataFrame):
                raise TypeError(f"stack frame {tf} is not a frame")
            if len(df):
                tailed[str(tf)] = df.tail(caps.get(str(tf), 2000))
        self._atomic_pickle(self._stack_path, tailed)

    @_locked
    def load_stack(self) -> dict | None:
        """The persisted stack frames, or None when there is nothing
        (pre-MTF store) or it is corrupt — corruption is reported,
        never silently used."""
        if self._swapped():
            self.load_error = "state store dir swapped; cold start"
            return None
        if not os.path.lexists(self._stack_path):
            return None
        try:
            frames = self._load_signed_pickle(self._stack_path)
            if not isinstance(frames, dict):
                raise TypeError("stack is not a frame map")
            out = {}
            for tf, df in frames.items():
                if not isinstance(df, pd.DataFrame):
                    raise TypeError(
                        f"stack frame {tf} is not a frame")
                df = df.sort_index()
                df = df[~df.index.duplicated(keep="last")]
                out[tf] = df
            return out
        except Exception as exc:
            self.load_error = (f"MTF stack unreadable ({exc}); "
                               f"cold start")
            return None

    # ----------------------------------------------------------------- misc
    @_locked
    def clear(self) -> None:
        """Wipe the store (fresh cold start).

        Exec5: unguarded rmtree(self.path) deleted any dir it
        was pointed at.  Only known store files are removed;
        foreign files survive, and a dir with no store files
        is untouched."""
        import shutil
        if self.path.is_symlink():
            # Swapped for a link after construction: deleting
            # known names through it wipes the victim store
            # (win6c).  The link itself is not ours to clear.
            return
        known = [self._bars_path, self._meta_path,
                 self._paper_path, self._stack_path]
        playbooks = self.path / "playbooks"
        # lexists, not exists (win5c): dangling symlinks at
        # known paths read as "no store" and survived clear().
        if not any(os.path.lexists(p) for p in known) \
                and not os.path.lexists(playbooks):
            return
        for p in known:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                # Known file replaced by a directory (win7c):
                # remove it only if empty — a non-empty dir is
                # foreign content, never rmtree'd.
                try:
                    p.rmdir()
                except OSError:
                    pass
        if playbooks.is_symlink() or (
                os.path.lexists(playbooks)
                and not playbooks.is_dir()):
            # Remove the link/file itself, never its target:
            # rmtree on a symlinked playbooks dir either
            # refused (leaving the store half-cleared) or, on
            # other shapes, walked foreign files.
            try:
                playbooks.unlink(missing_ok=True)
            except OSError:
                pass
        elif playbooks.is_dir():
            shutil.rmtree(playbooks, ignore_errors=True)
        try:
            self.path.rmdir()  # only if now empty
        except OSError:
            pass
