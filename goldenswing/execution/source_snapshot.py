"""Source snapshot + journal provenance (audit P0).

The harvest audit could not reconstruct exact source-to-runtime
provenance: the manifest said build ``4bd5a5d`` but ``dirty_tree:
true``, and records spanned four commits.  A run whose source
cannot be named cannot be trusted.

This module is the one place that names the source:

- :func:`capture_source_snapshot` — the HEAD commit, whether the
  tree is dirty, and the full uncommitted diff (plus its sha256)
  so a later audit can reconstruct exactly what ran.  A dirty
  tree is NAMED (dirty_tree + diff_hash), never silently accepted.
- :func:`save_source_snapshot` — writes the snapshot JSON + the
  diff copy to disk at run start.
- :func:`provenance_fields` — the three fields every journal
  record carries: commit, dirty_tree, run_id.

Stdlib only, never raises: a runtime without git still journals
its records — the commit is then honestly "unknown" and the dirty
flag honestly None.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import time
from pathlib import Path

from ..state_io import sanitize_name_component

# Battery92 (batch08 stall): untracked hashing is bounded
# in time and memory — streamed in chunks, regular files
# only (read_bytes on an untracked fifo blocks forever; a
# multi-GB data artifact was loaded whole), and past the
# budget the remaining files are named honestly as
# unhashed instead of stalling startup.
_HASH_BUDGET_SECONDS = 10.0
_HASH_CHUNK = 1024 * 1024


def _git_out(argv: list[str], repo_root: Path,
             timeout: float = 3.0) -> str | None:
    """One git call's stdout, or None when it cannot answer."""
    try:
        res = subprocess.run(
            ["git", "-C", str(repo_root), *argv],
            capture_output=True, text=True, timeout=timeout,
            check=False, encoding="utf-8",
            errors="replace")
    except Exception:  # noqa: BLE001 - best-effort marker
        return None
    if res.returncode != 0:
        return None
    return res.stdout


def capture_source_snapshot(repo_root: str | Path | None = None,
                            timeout: float = 3.0) -> dict:
    """Name the source state of a checkout.

    commit: GS_COMMIT env wins, else the short git HEAD, else
    "unknown".  dirty_tree: True/False from ``git status
    --porcelain``, None when git cannot answer.  diff: the full
    uncommitted diff (``git diff HEAD``) when dirty, else "".
    diff_hash: sha256 of the diff when dirty, else None.
    """
    root = Path(repo_root) if repo_root is not None else Path(
        __file__).resolve().parent.parent.parent
    commit = os.environ.get("GS_COMMIT") or ""
    if not commit:
        head = _git_out(["rev-parse", "--short", "HEAD"], root,
                        timeout)
        commit = (head or "").strip()
    # Status gets a floor: on a loaded box `git status` over
    # this tree takes >3s, and the 3s cap journaled
    # dirty_tree=None — provenance unnamed exactly when the
    # box was busy (battery13).  Cached once per runner, so
    # the floor costs startup seconds only when git is slow.
    status = _git_out(["status", "--porcelain"], root,
                      max(timeout, 15.0))
    dirty: bool | None = None
    if status is not None:
        dirty = bool(status.strip())
    diff = ""
    diff_hash: str | None = None
    if dirty:
        # Same floor as status (battery92): the 3s cap on
        # a loaded box timed the diff out and journaled an
        # empty diff under dirty_tree=True — provenance
        # named but unreconstructable.  --no-ext-diff /
        # --no-textconv: external drivers are unbounded
        # per-file subprocesses and their output is not
        # the raw source diff an audit reconstructs from.
        raw = _git_out(
            ["diff", "--no-ext-diff", "--no-textconv",
             "HEAD"], root, max(timeout, 15.0))
        diff = raw or ""
        # Untracked files make the tree dirty but never appear
        # in ``git diff HEAD``: a tree dirty ONLY from untracked
        # files (the live box always carries data/ artifacts)
        # hashed the empty string and saved no diff at all —
        # dirty_tree named, provenance unreconstructable
        # (battery2).  Name every untracked path with size +
        # sha256 in the saved diff so the snapshot is honest
        # and the hash covers what actually differed.
        # ls-files only when status actually names an
        # untracked path ("??" porcelain lines): a tree
        # dirty only in tracked files paid the extra git
        # call on every capture (battery92).
        names = []
        if status is not None and any(
                line.startswith("??")
                for line in status.splitlines()):
            untracked = _git_out(
                ["ls-files", "--others",
                 "--exclude-standard"], root, timeout)
            names = [n for n in (untracked or "").splitlines()
                     if n.strip()]
        if names:
            lines = ["# untracked files (not in git diff HEAD):"]
            deadline = time.monotonic() \
                + _HASH_BUDGET_SECONDS
            for name in names:
                path = root / name
                try:
                    mode = path.stat().st_mode
                except OSError:
                    lines.append(f"#   {name} (unreadable)")
                    continue
                if not stat.S_ISREG(mode):
                    lines.append(
                        f"#   {name} (not a regular file)")
                    continue
                if time.monotonic() > deadline:
                    lines.append(
                        f"#   {name} (unhashed: "
                        "snapshot budget)")
                    continue
                try:
                    hasher = hashlib.sha256()
                    size = 0
                    complete = False
                    with path.open("rb") as handle:
                        while True:
                            chunk = handle.read(_HASH_CHUNK)
                            if not chunk:
                                complete = True
                                break
                            hasher.update(chunk)
                            size += len(chunk)
                            if time.monotonic() > deadline:
                                break
                    if not complete:
                        lines.append(
                            f"#   {name} size={size} "
                            "(unhashed: snapshot budget)")
                    else:
                        lines.append(
                            f"#   {name} size={size} "
                            f"sha256={hasher.hexdigest()}")
                except OSError:
                    lines.append(f"#   {name} (unreadable)")
            section = "\n".join(lines) + "\n"
            diff = (diff + "\n" + section) if diff else section
        diff_hash = hashlib.sha256(diff.encode("utf-8")).hexdigest()
    return {"commit": commit or "unknown", "dirty_tree": dirty,
            "diff": diff, "diff_hash": diff_hash}


def save_source_snapshot(snapshot: dict, directory: str | Path,
                         run_id: str) -> dict:
    """Write the snapshot JSON + the diff copy to ``directory``.

    Returns {"json": Path, "diff": Path | None}: the .diff file
    exists only when the tree was dirty (a clean tree has no diff
    to save).  Best-effort, never raises — a failed save is
    reported by the returned paths being absent, never by an
    exception into the startup path.
    """
    directory = Path(directory)
    # run_id is a filename component, never a path: a
    # traversal/ADS/surrogate run_id must not write outside
    # ``directory`` or onto a device.  The payload keeps the
    # caller's run_id verbatim; only the name is sanitized.
    safe_id = sanitize_name_component(run_id, fallback="run")
    json_path = directory / f"source_snapshot_{safe_id}.json"
    diff_path = directory / f"source_snapshot_{safe_id}.diff"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        payload = {k: snapshot.get(k) for k in
                   ("commit", "dirty_tree", "diff_hash")}
        payload["run_id"] = run_id
        json_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=True),
            encoding="utf-8")
        if snapshot.get("diff"):
            diff_path.write_text(snapshot["diff"],
                                 encoding="utf-8",
                                 errors="replace")
            return {"json": json_path, "diff": diff_path}
        return {"json": json_path, "diff": None}
    except (OSError, ValueError):
        return {"json": json_path, "diff": None}


def provenance_fields(snapshot: dict, run_id: str) -> dict:
    """The three provenance fields every journal record carries."""
    return {"commit": snapshot.get("commit", "unknown"),
            "dirty_tree": snapshot.get("dirty_tree"),
            "run_id": run_id}
