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
import json
import os
import pickle
import tempfile
import threading
from pathlib import Path

import pandas as pd

from ..state_io import atomic_write_json, fsync_dir, replace_with_retry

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
    key = str(Path(path).resolve())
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
        self.path = Path(path)
        # Degenerate config falls back to the default buffer:
        # tail(-2) silently kept almost everything, tail(0)
        # kept nothing — neither is a buffer size.
        self.buffer_bars = (
            buffer_bars if isinstance(buffer_bars, int)
            and not isinstance(buffer_bars, bool)
            and 0 < buffer_bars <= 100_000 else BUFFER_BARS)
        self.load_error: str | None = None
        self._lock = _store_lock(self.path)

    # ---------------------------------------------------------------- paths
    @property
    def _bars_path(self) -> Path:
        return self.path / "bars.pkl"

    @property
    def _meta_path(self) -> Path:
        return self.path / "meta.json"

    def _playbook_path(self, name: str) -> Path:
        name = str(name)
        safe = "".join(c if c.isalnum() or c in "-_" else "_"
                       for c in name)
        if safe != name or not safe:
            # Sanitization must not merge two playbooks into
            # one state file ("a/b" vs "a_b"): names that
            # needed rewriting carry a hash of the original.
            digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
            safe = f"{safe or 'playbook'}-{digest}"
        return self.path / "playbooks" / f"{safe}.json"

    # Exec5: pickle.load on a forged bars.pkl executed code.
    # Pickles are HMAC-signed with a key OUTSIDE the store dir
    # (sibling file); unsigned/legacy/forged = corrupt cold
    # start, never loaded.
    @property
    def _key_path(self) -> Path:
        return self.path.parent / (self.path.name + ".hmac-key")

    def _sign_key(self, create: bool = False) -> bytes | None:
        try:
            if self._key_path.exists():
                key = self._key_path.read_bytes()
                return key if len(key) >= 16 else None
            if not create:
                return None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            key = os.urandom(32)
            fd = os.open(self._key_path,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(key)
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
        raw = path.read_bytes()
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
        self.path.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=dest.name + ".",
                                   suffix=".tmp",
                                   dir=str(self.path))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(self._signed_pickle_bytes(obj))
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
        if not self._bars_path.exists():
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
        self.path.mkdir(parents=True, exist_ok=True)
        # timestamps -> isoformat for JSON safety
        clean = {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                 for k, v in meta.items()}
        atomic_write_json(self._meta_path, clean, indent=1)

    @_locked
    def load_meta(self) -> dict:
        if not self._meta_path.exists():
            return {}
        try:
            data = json.loads(self._meta_path.read_text(encoding="utf-8-sig"))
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
        p = self._playbook_path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, state, indent=1)

    @_locked
    def load_playbook(self, name: str) -> dict:
        p = self._playbook_path(name)
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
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
        self.path.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self._paper_path, state, indent=1,
                          default=str)

    @_locked
    def load_paper(self) -> dict:
        p = self._paper_path
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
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
        if not self._stack_path.exists():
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
        known = [self._bars_path, self._meta_path,
                 self._paper_path, self._stack_path]
        playbooks = self.path / "playbooks"
        if not any(p.exists() for p in known) \
                and not playbooks.exists():
            return
        for p in known:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        if playbooks.is_dir():
            shutil.rmtree(playbooks, ignore_errors=True)
        try:
            self.path.rmdir()  # only if now empty
        except OSError:
            pass
