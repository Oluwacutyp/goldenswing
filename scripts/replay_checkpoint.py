"""Checkpoint / resume for the refusal-split replay.

The 10-day replay chunk needs ~110 min but the VM lives ~2h and the
driver used to wipe the chunk tmpdir on every start, so a kill lost the
whole chunk.  This module lets a run resume from the last completed
simulated UTC day instead of restarting the chunk.

DESIGN
-------
* A checkpoint is written at each UTC day boundary, at the top of the
  loop iteration for the first bar of the new day -- i.e. after the
  previous day's last bar (including broker_step + _reconcile) has fully
  processed.  ``next_index`` is that iteration's index; the journal is
  truncated to the checkpoint's line count on resume, which discards the
  partial day's records.
* The checkpoint lives INSIDE the chunk tmpdir (the same tmpdir the
  script already owns):
    - ``checkpoint_<day>.pkl`` -- the state bundle (day-specific name so
      a kill mid-write never destroys the previous day's bundle).
    - ``ckpt_files_<day>/``   -- a copy of the whole tmpdir state at the
      boundary (every file except the journal and the checkpoint
      artifacts).  The runner persists most state to disk incrementally
      (write-through), so these files ARE the durable half of the state.
    - ``checkpoint.json``     -- the manifest, written LAST by atomic
      replace; it is the commit point.  It names the pickle + ckpt dir,
      the params, ``next_index``/``next_day``, the journal line count
      and the pickle sha256.
* The journal itself is NOT copied.  On resume it is truncated in place
  to the manifest's line count, which removes the partial-day records
  and any torn tail line appended after the checkpoint.  A kill can only
  tear the last line being appended at kill time, which is always beyond
  the checkpoint count.
* The runner state is ``runner.__dict__`` pickled per key.  Fourteen
  attributes cannot pickle (script-installed lambdas, the engine
  holding a lambda, locks, open files, a sqlite connection); those are
  EXCLUDED and rebuilt on restore (see REBUILD_KEYS).  Three
  disk-backed caches are dropped (not failed) if they ever stop
  pickling -- their disk files are the authority and the runner reloads
  them lazily (see LAZY_DISK_KEYS).  A pickle failure on any other key
  raises CheckpointError: the checkpoint for that day is skipped LOUDLY
  and the run continues without one (it retries at the next boundary).
* The runner is rebuilt WITHOUT ``__init__`` (``object.__new__``):
  ``__init__`` would re-run the boot notes, re-read the scenario book
  (journaling a "restored N live + M closed" note) and re-fire the
  RiskGuards legacy-halt note -- all of which would add journal records
  the uninterrupted run never writes.  The restored bundle IS the
  state; the script then re-installs its wrappers and continues the
  loop from ``next_index``.
* One deliberate inexactness: ``TradeJournal.append`` stamps every
  record with wall-clock ``ts``, so two runs of the same window differ
  in that field even with no kill.  Literal byte-identical journals are
  therefore impossible; the identity proof compares counts exactly and
  journals after stripping top-level ``ts`` (see the proof script).
  A second residual: EntryGate's wall-clock cooldowns (300s loss /
  3600s fingerprint) keep counting during the kill->resume gap, so a
  resume that comes back hours later can diverge on a cooldown edge.
  Resume promptly; the proof measures it for the 2-day window.
"""

from __future__ import annotations

import hashlib
import json


def _strict_loads(text):
    """JSON refusing duplicate keys / non-finite numbers.

    Duplicate keys read last-wins: a row stating
    row_basis_applies true then false skipped the
    append-basis check, a checkpoint manifest stating
    format 999 then 1 resumed, and a publish receipt
    stating a foreign dir hash then the matching one
    chained.  Ambiguous or non-finite input is
    malformed, named generically.
    """
    def _no_dupes(pairs):
        doc = {}
        for key, value in pairs:
            if key in doc:
                raise ValueError("duplicate JSON key")
            doc[key] = value
        return doc

    def _no_constant(_name):
        raise ValueError("non-finite JSON constant")

    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer out of range")
        return int(token)

    return json.loads(text, object_pairs_hook=_no_dupes,
                      parse_constant=_no_constant,
                      parse_float=_bounded_float,
                      parse_int=_bounded_int)
import os
import pickle
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from goldenswing.engine.runtime import DeterministicRuntime
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import DATA_DIR, MT5Runner
from goldenswing.execution.risk import RiskConfig, RiskGuards
from goldenswing.feed.tick_log import TickLogger
from goldenswing.live.hot_scalp import HotScalpConfig, HotScalpResearchEngine
from goldenswing.live.news import NewsCalendar
from goldenswing.live.setup_store import SetupStore
from goldenswing.live.zones import ZoneCache

FORMAT = 1
MANIFEST_NAME = "checkpoint.json"

# Runner attributes never pickled into the bundle; rebuilt on restore.
# (Proven unpicklable at 200 ticks: the script-installed lambdas, the
# engine holding a RiskGuards lambda, lock-holders, the open tick file,
# the sqlite connection.)
REBUILD_KEYS = frozenset(
    {
        "journal",
        "feed",
        "cfg",
        "guards",
        "news",
        "deterministic",
        "_tick_logger",
        "_zone_cache",
        "_zone_store",
        "_situation_keeper",
        "_engine",
        "_build_chart",
        "_send_alert",
        "_maybe_forecast_alert",
        "_judgment_audit_cycle",
        "_forecast_calibration_cycle",
        "_apply_lifecycle_routing",
        "_run_live_signal",
    }
)

# Runner attributes that may be DROPPED (not failed) if they ever stop
# pickling: each is a disk-backed cache whose file is in the ckpt dir and
# which the runner reloads lazily from disk on first use.
LAZY_DISK_KEYS = frozenset(
    {
        "_judgment_audit_state",
        "_seen_instances",
        "_scenario_book",
    }
)

# The journal + checkpoint artifacts are never copied into ckpt_files_*.
EXCLUDE_FROM_COPY = frozenset({"mt5_journal.jsonl", MANIFEST_NAME})


class CheckpointError(Exception):
    """A checkpoint could not be written or a stored one is invalid."""


# ------------------------------------------------------------------ utils


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _dumps(obj, what: str) -> bytes:
    """Pickle one value; on failure name it (so the log says what broke)."""
    try:
        return pickle.dumps(obj, protocol=4)
    except Exception as exc:
        raise CheckpointError(f"cannot pickle {what}: {exc!r}") from exc


def journal_line_count(path: Path) -> int:
    """Number of newline-terminated lines in the journal file."""
    n = 0
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            n += block.count(b"\n")
    return n


def _journal_last_line_parses(path: Path, n_lines: int) -> bool:
    """True when the n-th line (1-based) parses as JSON.

    A kill can only tear the line being appended at kill time; the
    checkpoint's last line was complete when the manifest was written.
    If it does not parse now, the checkpoint is not trusted.
    """
    if n_lines <= 0:
        return True
    # The n-th line specifically: later partial-day lines may
    # parse while the kept line is torn (and vice versa).
    last = None
    with path.open("rb") as fh:
        for i, line in enumerate(fh, 1):
            if i == n_lines:
                last = line
                break
    if last is None:
        return False
    try:
        _strict_loads(last)
    except Exception:  # noqa: BLE001 -- any parse failure = untrusted
        return False
    return True


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    if tmp.is_symlink() or (tmp.exists() and not tmp.is_file()):
        # Pre-planted symlink/FIFO at the tmp path: writing
        # would follow it out of the tmpdir or block forever.
        raise CheckpointError(
            f"refusing non-regular checkpoint tmp path {tmp}")
    if path.is_symlink() or (path.exists()
                             and not path.is_file()):
        raise CheckpointError(
            f"refusing non-regular checkpoint path {path}")
    with tmp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# -------------------------------------------------------------- snapshot


def snapshot_bundle(
    runner: MT5Runner,
    script_state: dict,
    *,
    params: dict,
    next_index: int,
    next_day: str,
    journal_lines: int,
    feed_now,
) -> dict:
    """Capture the full sim state into a bundle (plain data + pickles).

    ``script_state`` is the replay script's cross-day state (slots,
    sent_alerts, armed, lc_stats, lc_filled, lc_closed, h1_closes,
    stats).  Every value is pickled per key so a failure names the key.
    """
    runner_state: dict[str, bytes] = {}
    skipped: list[str] = []
    hot_scalp_rebuild = False
    for key, value in runner.__dict__.items():
        if key in REBUILD_KEYS:
            continue
        try:
            runner_state[key] = pickle.dumps(value, protocol=4)
        except Exception:  # noqa: BLE001 -- handled per key below
            if key in LAZY_DISK_KEYS:
                # Disk-backed cache: the restored disk file is the
                # authority; the runner reloads it lazily.  Loudly.
                skipped.append(key)
                print(
                    f"[ckpt] snapshot: {key} no longer picklable; "
                    "dropped, will reload from restored disk file",
                    flush=True,
                )
                continue
            if key == "_hot_scalp" and value is not None:
                # The engine holds a sqlite connection only if it was
                # opened per-operation; if it ever stops pickling,
                # rebuild it fresh on the restored DB (its in-memory
                # state is a cache over that DB).
                skipped.append(key)
                hot_scalp_rebuild = True
                print(
                    "[ckpt] snapshot: _hot_scalp not picklable; "
                    "will rebuild on the restored DB",
                    flush=True,
                )
                continue
            raise CheckpointError(
                f"cannot pickle runner attribute {key!r}; checkpoint skipped"
            ) from None

    # Sub-states for the attributes rebuilt on restore.
    sub: dict = {}
    sub["guards"] = _dumps(
        {
            "state": runner.guards._state,
            "legacy_halt_voided": runner.guards.legacy_halt_voided,
            "load_error": runner.guards.load_error,
        },
        "guards sub-state",
    )
    try:
        sub["news"] = _dumps(
            {"cached": runner.news._cached, "cached_at": runner.news._cached_at},
            "news cache",
        )
    except CheckpointError:
        # A fresh calendar reloads the same events from the cache file;
        # losing the in-memory cache is safe.
        sub["news"] = None
        print(
            "[ckpt] snapshot: news cache not picklable; "
            "will reload from the cache file on restore",
            flush=True,
        )
    sub["zone_cache"] = _dumps(runner._zone_cache._current, "zone cache snapshot")
    sub["det_error"] = runner._det_error
    sub["hot_scalp_rebuild"] = hot_scalp_rebuild

    script_bytes: dict[str, bytes] = {}
    for key, value in script_state.items():
        script_bytes[key] = _dumps(value, f"script state {key!r}")

    return {
        "format": FORMAT,
        "params": params,
        "next_index": next_index,
        "next_day": next_day,
        "journal_lines": journal_lines,
        "wall_time": time.time(),
        "feed_now": feed_now,
        "runner_state": runner_state,
        "sub": sub,
        "skipped": skipped,
        "script_state": script_bytes,
    }


# ---------------------------------------------------------------- write


def _copy_tmpdir_state(tmp: Path, dest: Path) -> None:
    """Copy every state file in tmp/ into dest/ (journal excluded).

    The checkpoint runs between ticks in a single-threaded loop, so no
    file is mid-write.  The journal is handled by truncation, not copy.
    """
    if dest.is_symlink() or (dest.exists()
                             and not dest.is_dir()):
        raise CheckpointError(
            f"refusing non-directory ckpt dest {dest}")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for entry in sorted(tmp.iterdir()):
        if entry.name in EXCLUDE_FROM_COPY:
            continue
        if entry.name.startswith("checkpoint_") and entry.suffix == ".pkl":
            continue
        if entry.name.startswith("ckpt_files_"):
            continue
        if entry.suffix == ".tmp":
            continue
        target = dest / entry.name
        if entry.is_symlink():
            raise CheckpointError(
                f"refusing symlinked state entry {entry}")
        if entry.is_dir():
            shutil.copytree(entry, target)
        elif entry.is_file():
            shutil.copy2(entry, target)
        else:
            raise CheckpointError(
                f"refusing non-regular state entry {entry}")


def write_checkpoint(tmp: Path, bundle: dict) -> dict:
    """Write a checkpoint; returns the committed manifest.

    Order matters: day-specific pickle first, then the ckpt dir, then
    the manifest LAST (atomic replace = the commit point).  A kill
    anywhere before the manifest leaves the previous day's complete set
    intact.  Older day sets are removed only after the commit.
    """
    day = bundle["next_day"]
    if (type(day) is not str or len(day) != 10
            or day[4] != "-" or day[7] != "-"
            or not (day[:4] + day[5:7] + day[8:]).isdigit()):
        # A traversal day ("../../x") would write/rmtree
        # outside the tmpdir.
        raise CheckpointError(f"invalid checkpoint day {day!r}")
    for _k in ("next_index", "journal_lines"):
        _v = bundle.get(_k)
        if type(_v) is not int or _v < 0:
            raise CheckpointError(
                f"invalid checkpoint {_k} {_v!r}")
    pkl_name = f"checkpoint_{day}.pkl"
    ckpt_dir_name = f"ckpt_files_{day}"
    pkl_path = tmp / pkl_name
    ckpt_dir = tmp / ckpt_dir_name

    data = pickle.dumps(bundle, protocol=4)
    _atomic_write_bytes(pkl_path, data)
    _copy_tmpdir_state(tmp, ckpt_dir)

    manifest = {
        "format": FORMAT,
        "params": bundle["params"],
        "next_index": bundle["next_index"],
        "next_day": day,
        "journal_lines": bundle["journal_lines"],
        "wall_time": bundle["wall_time"],
        "pickle_file": pkl_name,
        "pickle_sha256": hashlib.sha256(data).hexdigest(),
        "ckpt_dir": ckpt_dir_name,
    }
    _atomic_write_bytes(
        tmp / MANIFEST_NAME,
        json.dumps(manifest, indent=2, sort_keys=True).encode(),
    )

    # Commit done: drop superseded day sets (never before the commit).
    for old in sorted(tmp.glob("checkpoint_*.pkl")):
        if old.name != pkl_name:
            old.unlink()
    for old in sorted(tmp.glob("ckpt_files_*")):
        if old.name != ckpt_dir_name:
            shutil.rmtree(old, ignore_errors=True)
    return manifest


def remove_checkpoint_files(tmp: Path) -> None:
    """Remove every checkpoint artifact from a tmpdir (fresh start)."""
    for old in tmp.glob("checkpoint_*.pkl"):
        old.unlink()
    for old in tmp.glob("ckpt_files_*"):
        if old.is_symlink() or not old.is_dir():
            old.unlink()
        else:
            shutil.rmtree(old, ignore_errors=True)
    manifest = tmp / MANIFEST_NAME
    if manifest.exists():
        manifest.unlink()
    stray = tmp / (MANIFEST_NAME + ".tmp")
    if stray.exists():
        stray.unlink()

WIPE_MARKER = ".gs_replay_tmpdir"
_KNOWN_STATE = frozenset({
    WIPE_MARKER, "checkpoint.json", "mt5_journal.jsonl", "mt5_risk.json",
    "mt5_KILL", "regime_state.json", "setup_lifecycle.json",
    "candidate_instances.json", "scenario_book.json",
    "judgment_audit_state.json", "judgment_thesis_state.json",
    "situations.jsonl", "situation_latest.json", "hot_scalp_setups.db",
    "zones.db", "deterministic", "mt5_charts", "binding_counts.json",
    "funnel_counts.json", "refusal_split_counts.json", "alerts.json",
    "store_trigger_counts.json",
})
_WIPE_BASENAME = ("replay", "probe", "tmpdir", "checkpoint", "funnel",
                  "refusal", "store_trigger", "family_binding")


def _known_state_name(name: str) -> bool:
    return (name in _KNOWN_STATE
            or name.startswith(("mt5_ticks_", "checkpoint_",
                                "ckpt_files_"))
            or name.endswith(".jsonl"))


def _wipe_refusal(tmp) -> str | None:
    """Why ``tmp`` must not be wiped/cleaned, or None if it may.

    Refuses symlinks (the target is not the dir the caller named),
    root/home/repo/cwd and their ancestors, and any pre-existing
    dir that does not look like a replay tmpdir: no marker, not
    under the system temp dir, not empty/known-state-only, and a
    basename/parent that does not name it a replay dir.  A fresh
    dir is claimed by prepare_tmpdir() writing the marker.
    """
    import tempfile

    p = Path(tmp)
    if p.is_symlink():
        return f"refusing to wipe symlinked tmpdir {p}"
    if not p.exists():
        return f"refusing to wipe nonexistent tmpdir {p}"
    if not p.is_dir():
        return f"refusing to wipe non-directory {p}"
    resolved = p.resolve()
    protected = {Path("/").resolve(), Path.home().resolve(),
                 Path(__file__).resolve().parents[1],
                 Path.cwd().resolve()}
    for base in protected:
        if resolved == base or resolved in base.parents:
            return f"refusing to wipe protected path {resolved}"
    if (resolved / WIPE_MARKER).exists():
        return None
    try:
        resolved.relative_to(Path(tempfile.gettempdir()).resolve())
        return None
    except ValueError:
        pass
    entries = list(resolved.iterdir())
    if not entries or all(_known_state_name(e.name) for e in entries):
        return None
    parts = set(resolved.name.replace("-", "_").split("_"))
    if (parts & set(_WIPE_BASENAME)
            or resolved.name in _WIPE_BASENAME
            or resolved.parent.name == "tmp"):
        return None
    return (f"refusing to wipe {resolved}: not a marked replay "
            f"tmpdir (no {WIPE_MARKER}, unknown contents)")


def prepare_tmpdir(tmp) -> Path:
    """Validate BEFORE mkdir/wipe, create if needed, claim marker.

    Raises ValueError for a symlinked/protected/unmarked existing
    dir; callers turn that into exit 2 before anything is deleted.
    """
    p = Path(tmp)
    if p.is_symlink():
        raise ValueError(f"refusing symlinked tmpdir {p}")
    if p.exists():
        refusal = _wipe_refusal(p)
        if refusal:
            raise ValueError(refusal)
    else:
        # A not-yet-existing path under a protected ancestor chain
        # is fine (repo/tmp/...); the protected paths themselves
        # exist, so existence check above covers them.  Refuse a
        # path whose existing parent chain crosses a symlink.
        for parent in p.parents:
            if parent.is_symlink():
                raise ValueError(
                    f"refusing tmpdir under symlinked parent {parent}")
            if parent.exists():
                break
        p.mkdir(parents=True)
    marker = p / WIPE_MARKER
    if marker.is_symlink() or (marker.exists()
                               and not marker.is_file()):
        raise ValueError(f"refusing non-regular marker {marker}")
    marker.write_text("gs replay tmpdir\n", encoding="utf-8")
    return p


def wipe_tmpdir(tmp: Path) -> None:
    """Remove EVERYTHING in the tmpdir (fresh start).

    The runner's state files are not a fixed list: _clean_state
    misses the tick CSVs (mt5_ticks_*.csv) and regime_state.json,
    and a stale tick CSV from a previous window in a reused tmpdir
    contaminates a fresh run -- the logger seeds its tails from it
    and the day-rollover prune deletes it, journaling a note the
    clean run never writes (this bit the proof's run A: a Sep-11
    CSV left by a killed run in the same tmpdir).  A fresh start
    owns nothing in the tmpdir, so wipe it wholesale; only the
    resume path preserves contents.  The tmpdir itself is kept.
    Guarded: _wipe_refusal must pass (symlink/protected/unmarked
    dirs raise ValueError, nothing deleted).
    """
    refusal = _wipe_refusal(tmp)
    if refusal:
        raise ValueError(refusal)
    tmp = Path(tmp).resolve()
    for entry in list(tmp.iterdir()):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            try:
                entry.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ read


def read_checkpoint(tmp: Path, params: dict) -> dict | None:
    """Load and validate a checkpoint; None when absent or invalid.

    Invalid means: no manifest, wrong format, params mismatch (a
    different --start/--days/--frame-bars/--no-reader), missing or
    hash-mismatched pickle, missing ckpt dir, journal shorter than the
    manifest's line count, or a torn last kept journal line.  Every
    invalid case prints its reason and is treated as "no checkpoint"
    (the caller wipes and starts fresh) -- never resumed from.
    """
    manifest_path = tmp / MANIFEST_NAME
    if not manifest_path.exists():
        print("[ckpt] no manifest in tmpdir; fresh start", flush=True)
        return None
    try:
        manifest = _strict_loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:  # noqa: BLE001 -- corrupt manifest
        print(f"[ckpt] manifest unreadable ({exc!r}); treating as absent", flush=True)
        return None
    if not isinstance(manifest, dict):
        print("[ckpt] manifest is not an object; treating as absent",
              flush=True)
        return None
    if manifest.get("format") != FORMAT:
        print(
            f"[ckpt] manifest format {manifest.get('format')!r} != {FORMAT}; "
            "treating as absent",
            flush=True,
        )
        return None
    def _strict_eq(a, b):
        # 1 == True == 1.0 in Python; a respelled-typed params
        # dict is a different run, not a resume match.
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            return (a.keys() == b.keys() and all(
                _strict_eq(a[k], b[k]) for k in a))
        if isinstance(a, (list, tuple)):
            return len(a) == len(b) and all(
                _strict_eq(x, y) for x, y in zip(a, b))
        return a == b

    if not _strict_eq(manifest.get("params"), params):
        print(
            "[ckpt] params mismatch: "
            f"manifest {manifest.get('params')!r} != current {params!r}; "
            "treating as absent",
            flush=True,
        )
        return None

    # Manifest names are plain file names inside the tmpdir; a
    # traversal name ("../x") must never resolve outside it.
    for _key in ("pickle_file", "ckpt_dir"):
        _name = manifest.get(_key, "")
        if (not isinstance(_name, str) or not _name
                or Path(_name).name != _name):
            print(f"[ckpt] manifest {_key} {_name!r} is not a plain "
                  f"name; treating as absent", flush=True)
            return None
    pkl_path = tmp / manifest.get("pickle_file", "")
    if pkl_path.is_symlink() or (pkl_path.exists()
                                 and not pkl_path.is_file()):
        print("[ckpt] pickle is a symlink/non-regular file; "
              "treating as absent", flush=True)
        return None
    if not pkl_path.exists():
        print(f"[ckpt] pickle {pkl_path.name} missing; treating as absent", flush=True)
        return None
    if _sha256(pkl_path) != manifest.get("pickle_sha256"):
        print("[ckpt] pickle sha256 mismatch; treating as absent", flush=True)
        return None
    try:
        bundle = pickle.loads(pkl_path.read_bytes())
    except Exception as exc:  # noqa: BLE001 -- corrupt pickle
        print(f"[ckpt] pickle unreadable ({exc!r}); treating as absent", flush=True)
        return None
    if not isinstance(bundle, dict):
        print("[ckpt] bundle is not an object; treating as absent",
              flush=True)
        return None
    if bundle.get("format") != FORMAT:
        print("[ckpt] bundle format mismatch; treating as absent", flush=True)
        return None

    # Manifest and bundle must agree on the resume point; a
    # mismatched pair resumes at a fabricated index/journal.
    for _k in ("next_index", "next_day", "journal_lines",
               "params"):
        if not _strict_eq(manifest.get(_k), bundle.get(_k)):
            print(f"[ckpt] manifest/bundle {_k} mismatch; "
                  "treating as absent", flush=True)
            return None
    if type(bundle.get("next_index")) is not int \
            or bundle["next_index"] < 0:
        print("[ckpt] bundle next_index invalid; treating "
              "as absent", flush=True)
        return None
    ckpt_dir = tmp / manifest.get("ckpt_dir", "")
    if ckpt_dir.is_symlink() or not ckpt_dir.is_dir():
        print(f"[ckpt] ckpt dir {ckpt_dir.name} missing; treating as absent", flush=True)
        return None

    journal_path = tmp / "mt5_journal.jsonl"
    if journal_path.is_symlink() or (journal_path.exists()
                                     and not journal_path.is_file()):
        print("[ckpt] journal is a symlink/non-regular file; "
              "treating as absent", flush=True)
        return None
    if not journal_path.exists():
        print("[ckpt] journal missing; treating as absent", flush=True)
        return None
    journal_lines = bundle.get("journal_lines")
    if (not isinstance(journal_lines, int)
            or isinstance(journal_lines, bool) or journal_lines < 0):
        print(f"[ckpt] bundle journal_lines {journal_lines!r} "
              f"invalid; treating as absent", flush=True)
        return None
    lines = journal_line_count(journal_path)
    if lines < journal_lines:
        print(
            f"[ckpt] journal has {lines} lines < manifest "
            f"{journal_lines}; treating as absent",
            flush=True,
        )
        return None
    if not _journal_last_line_parses(journal_path, journal_lines):
        print("[ckpt] last kept journal line torn; treating as absent", flush=True)
        return None

    return {"bundle": bundle, "manifest": manifest, "ckpt_dir": ckpt_dir}


# --------------------------------------------------------------- restore


def _truncate_journal(journal_path: Path, n_lines: int) -> None:
    """Truncate the journal in place to exactly n_lines lines."""
    if journal_path.is_symlink() or not journal_path.is_file():
        raise CheckpointError(
            f"refusing non-regular journal {journal_path}")
    offset = 0
    seen = 0
    with journal_path.open("rb") as fh:
        while seen < n_lines:
            line = fh.readline()
            if not line:
                break
            offset = fh.tell()
            seen += 1
    if seen != n_lines:
        raise CheckpointError(
            f"journal has {seen} lines, expected >= {n_lines}; refusing resume"
        )
    with journal_path.open("r+b") as fh:
        fh.truncate(offset)
        fh.flush()
        os.fsync(fh.fileno())


def _restore_tmpdir_files(tmp: Path, ckpt_dir: Path) -> None:
    """Copy the checkpoint's state files back over the tmpdir."""
    for entry in sorted(ckpt_dir.iterdir()):
        target = tmp / entry.name
        if entry.is_symlink() or target.is_symlink():
            # copy2 would write through a target symlink
            # outside the tmpdir.
            raise CheckpointError(
                f"refusing symlinked restore entry {entry}")
        if entry.is_dir():
            if target.exists():
                if not target.is_dir():
                    raise CheckpointError(
                        f"restore target not a dir: {target}")
                shutil.rmtree(target)
            shutil.copytree(entry, target)
        elif entry.is_file():
            if target.exists() and not target.is_file():
                raise CheckpointError(
                    f"restore target non-regular: {target}")
            shutil.copy2(entry, target)
        else:
            raise CheckpointError(
                f"refusing non-regular restore entry {entry}")


def restore_runner(bundle: dict, *, cfg, feed, journal_path: Path) -> MT5Runner:
    """Rebuild the runner from a bundle WITHOUT running __init__.

    __init__ would re-run the boot notes, re-read the scenario book
    (journaling a "restored" note) and re-fire the RiskGuards legacy-halt
    note -- records the uninterrupted run never writes.  The bundle IS
    the state; the unpicklable attributes are reconstructed fresh and
    pointed at the restored disk state.
    """
    runner = object.__new__(MT5Runner)
    for key, data in bundle["runner_state"].items():
        runner.__dict__[key] = pickle.loads(data)

    runner.cfg = cfg
    runner.feed = feed
    runner.journal = TradeJournal(journal_path)

    # RiskGuards: construct fresh, then overwrite its state with the
    # snapshot and sync it to disk.  today_fn returns the checkpoint's
    # wall date so construction never rolls a period spuriously; the
    # _state overwrite then makes the roll question moot.
    from goldenswing.live.market_hours import trading_day
    _wall = datetime.fromtimestamp(
        bundle["wall_time"], tz=timezone.utc)
    ckpt_date = trading_day(_wall) or _wall.date()
    guards = RiskGuards(
        cfg.risk_state_path,
        RiskConfig(max_total_risk_pct=0.0),
        kill_switch_path=cfg.kill_switch_path,
        today_fn=lambda: ckpt_date,
    )
    g = pickle.loads(bundle["sub"]["guards"])
    guards._state = g["state"]
    guards.legacy_halt_voided = g["legacy_halt_voided"]
    guards.load_error = g["load_error"]
    guards._save()
    runner.guards = guards

    # News calendar: fresh, then restore the in-memory cache (or reload
    # it from the cache file when the snapshot had none).
    news = NewsCalendar(cache_path=DATA_DIR / "news_cache.json")
    if bundle["sub"].get("news") is not None:
        n = pickle.loads(bundle["sub"]["news"])
        news._cached = n["cached"]
        news._cached_at = n["cached_at"]
    runner.news = news

    # Deterministic runtime: fresh on the restored dir (loads its frames
    # from disk); on failure it stays None exactly as __init__ does.
    try:
        det_dir = cfg.deterministic_dir or (journal_path.parent / "deterministic")
        runner.deterministic = DeterministicRuntime(det_dir)
    except Exception as exc:  # noqa: BLE001 -- mirrors __init__ fallback
        runner.deterministic = None
        runner._det_error = str(exc)
    else:
        runner._det_error = bundle["sub"].get("det_error")

    # Tick logger: fresh; it seeds its tails from the restored day CSVs.
    runner._tick_logger = (
        TickLogger(
            journal_path.parent,
            symbol=cfg.symbol,
            retain_days=cfg.tick_csv_retain_days,
        )
        if cfg.tick_log
        else None
    )

    # Zone cache: fresh, pointed at the pickled snapshot.
    zc = ZoneCache()
    if bundle["sub"].get("zone_cache") is not None:
        zc._current = pickle.loads(bundle["sub"]["zone_cache"])
    runner._zone_cache = zc

    # Lazy-rebuilt on first use (zone store reopens zones.db; the
    # situation keeper replays the restored JSONL tail; the engine is
    # re-created with the restored guards/journal).
    runner._zone_store = None
    runner._situation_keeper = None
    runner._engine = None

    # Hot-scalp engine: restored from the bundle when it pickled;
    # otherwise rebuilt fresh on the restored DB (its in-memory state
    # is a cache over that DB; the replay's M1 stream is empty).
    if bundle["sub"].get("hot_scalp_rebuild"):
        hs_store = SetupStore(cfg.hot_scalp_db_path)
        runner._hot_scalp = HotScalpResearchEngine(
            hs_store,
            HotScalpConfig(
                enabled=True,
                multi_target_planning_enabled=bool(
                    cfg.hot_scalp_multi_target_enabled
                ),
            ),
            instance_id=runner._hot_scalp_instance_id,
        )

    # Rebind the TF reader to the restored stack's frames: the per-key
    # pickle gave the reader its own copy of the frame objects, and the
    # stack appends would otherwise leave the reader on stale frames.
    if getattr(runner, "_tf_reader", None) is not None and getattr(
        runner, "_stack", None
    ) is not None:
        runner._tf_reader.refresh(runner._stack.frames)

    # __init__-only wiring that the __new__ restore bypassed:
    # (1) the journal's shared-evidence provider (set in __init__ at
    # mt5_runner.py:1927).  Without it every signal record in the
    # resumed run lacks shared_evidence (signal_log.py attaches it
    # only when the provider is callable).
    runner.journal.shared_evidence_provider = (
        runner._build_shared_signal_evidence
    )
    # (2) the situation keeper, built EAGERLY here.  The evaluations
    # read it via the direct-getattr accessors (_current_situation /
    # _current_situation_id), which do NOT trigger the lazy build --
    # so a None keeper means the first resumed tick's evaluations
    # lose their situation_contribution.  Construction only replays
    # the restored JSONL tail (no journal writes), so the state at
    # the resume point is exactly the checkpoint's.
    runner._situation_keeper_get()

    return runner


def restore_script_state(bundle: dict) -> dict:
    """Unpickle the script's cross-day state."""
    return {
        key: pickle.loads(data)
        for key, data in bundle["script_state"].items()
    }


def resume_checkpoint(tmp: Path, params: dict, *, cfg, feed, journal_path: Path):
    """Full resume: validate, truncate the journal, restore files and runner.

    Returns (runner, script_state, next_index) or None when there is no
    valid checkpoint.  Raises CheckpointError only when a manifest
    validated but the restore itself cannot complete (the caller then
    wipes and starts fresh).
    """
    found = read_checkpoint(tmp, params)
    if found is None:
        return None
    bundle = found["bundle"]
    manifest = found["manifest"]
    _truncate_journal(journal_path, bundle["journal_lines"])
    _restore_tmpdir_files(tmp, found["ckpt_dir"])
    runner = restore_runner(
        bundle, cfg=cfg, feed=feed, journal_path=journal_path
    )
    script_state = restore_script_state(bundle)
    print(
        f"[ckpt] RESUMED from {manifest['next_day']} "
        f"(next_index={manifest['next_index']}, "
        f"journal truncated to {bundle['journal_lines']} lines)",
        flush=True,
    )
    return runner, script_state, manifest["next_index"]


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("replay_checkpoint is a library; import it")
        raise SystemExit(0)
    print("replay_checkpoint is a library; import it",
          file=_sys.stderr)
    raise SystemExit(2)
