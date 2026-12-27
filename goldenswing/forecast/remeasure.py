"""Fresh-window forecast remeasurement with causal honesty.

The fresh gate (``fresh_pipeline``) already grades prequentially:
complete post-2026-12-12 blocks only, horizon-purged training,
predeclared variant order, p5-gates-v1 unchanged. What was missing
is a repo-reproducible remeasurement artifact: the verdict numbers
lived in prose / an external export, and "zero fresh blocks" left
no committed record distinguishing *measured and failed* from
*never measured*.

This module closes that gap without inventing numbers:

- ``remeasure`` runs the real ``evaluate_frames`` on the supplied
  frames and records data provenance (per-source rows, span and
  SHA-256 supplied by the caller), frames used vs the full MTF
  stack, feature columns, blocks evaluated, per-variant measured
  values (null when unmeasured, never filled), and the verdict.
- ``causal_audit`` proves the two causal claims the verdict rests
  on, on the actual data: mutating every bar after a cut cannot
  move feature rows or regime labels at or before the cut
  (truncation invariance). Train/label purge and variant
  selection order are pinned by the fresh-pipeline tests.
- Fail-closed: a failed causal audit forces ``live_allowed``
  False whatever the gate arithmetic said, and zero complete
  fresh blocks is recorded as ``inconclusive_zero_blocks`` —
  blocked, with nothing claimed measured.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import stat
from pathlib import Path

import numpy as np
import pandas as pd

from .fresh_pipeline import (
    _live_tape_fresh,
    _provenance_state,
    cap_frames,
    BLOCK_BARS,
    FRESH_START,
    HORIZON,
    THRESHOLD,
    VARIANTS,
    evaluate_frames,
    regime_labels,
)
from .governance import GATE_SET_VERSION
from .mtf import MTF_TFS, build_mtf_frame, close_stamped_frames

ARTIFACT_SCHEMA = "forecast-fresh-remeasure-v1"

MAX_REPO_SOURCE_BYTES = 512 * 1024 * 1024

REPO_SOURCES = {
    "H1": "data/OANDA_XAU_USD_H1_20241001_20261012.csv",
    "M15": "data/OANDA_XAU_USD_M15_20241001_20261012.csv",
    "M5": "data/OANDA_XAU_USD_M5_20260401_20261012.csv",
}


def _finite(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(float(value)) else None
    return value


def _open_no_follow(path: Path) -> int:
    """Descriptor-relative open refusing every symlink
    component, mirroring the export loader / ingest reader."""
    absolute = Path(path).absolute()
    parts = absolute.parts
    fd = os.open(parts[0], os.O_RDONLY
                 | getattr(os, "O_DIRECTORY", 0))
    try:
        for part in parts[1:-1]:
            nxt = os.open(
                part,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NONBLOCK", 0),
                dir_fd=fd)
            os.close(fd)
            fd = nxt
        leaf = os.open(
            parts[-1],
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=fd)
        os.close(fd)
        return leaf
    except BaseException:
        os.close(fd)
        raise


def _read_repo_source(path: Path) -> bytes:
    """No-follow regular-file read, streamed under a cap.

    ``path.read_bytes()`` followed symlinks and read without
    bound; a swapped/huge repo CSV could redirect or exhaust
    the measurement. Same discipline as the export path.
    """
    fd = _open_no_follow(path)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"{path.name}: not a regular file")
        raw = bytearray()
        with os.fdopen(os.dup(fd), "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > MAX_REPO_SOURCE_BYTES:
                    raise ValueError(
                        f"{path.name}: source exceeds "
                        f"{MAX_REPO_SOURCE_BYTES} bytes")
        return bytes(raw)
    finally:
        os.close(fd)


def load_repo_frames(root) -> tuple[dict, list[dict]]:
    """Repo OANDA frames + provenance. Partial stack, named:
    H4/D1 and spread are absent from the repo data, so a verdict
    from these frames is a causal/block-count audit, not the
    full-stack gate measurement."""
    root = Path(root)
    frames, sources = {}, []
    for tf, rel in REPO_SOURCES.items():
        path = root / rel
        # Hash exactly the bytes parsed, read once,
        # no-follow/regular/capped like the export path.
        raw = _read_repo_source(path)
        frame = pd.read_csv(io.BytesIO(raw), parse_dates=["ts"])
        frame = frame.set_index("ts").sort_index()
        frames[tf] = frame
        sources.append({
            "timeframe": tf,
            "path": rel,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "rows": int(len(frame)),
            "start": str(frame.index.min()),
            "end": str(frame.index.max()),
        })
    return frames, sources


def causal_audit(frames: dict) -> dict:
    """Future-mutation invariance on the supplied frames.

    Every bar after the cut is scaled +5%; feature rows and
    regime labels at or before the cut must be bit-identical.
    A builder reading future bars (full-sample ranks, centred
    windows, bfill) moves past rows and fails here.
    """
    X = build_mtf_frame(frames)
    if len(X) < 100:
        return {"status": "inconclusive", "rows_compared": 0,
                "max_abs_diff": None, "cut": None,
                "reason": "too few feature rows to audit"}
    cut = X.index[len(X) // 2]
    mutated = {}
    for tf, frame in frames.items():
        if frame is None or len(frame) == 0:
            mutated[tf] = frame
            continue
        copy = frame.copy()
        idx = copy.index
        aware = idx if idx.tz is not None else idx.tz_localize("UTC")
        # Frames are open-stamped; a bar is future relative to the
        # cut when it opens after the cut decision instant.
        future = np.asarray(aware > cut)
        for col in ("open", "high", "low", "close"):
            if col in copy.columns:
                copy.loc[future, col] = (
                    copy.loc[future, col].astype(float) * 1.05)
        mutated[tf] = copy
    X2 = build_mtf_frame(mutated)
    common = X.index[X.index <= cut].intersection(X2.index)
    if len(common) == 0 or list(X.columns) != list(X2.columns):
        return {"status": "fail", "rows_compared": int(len(common)),
                "max_abs_diff": None, "cut": str(cut),
                "reason": "feature shape changed under future "
                          "mutation"}
    diff = float(np.nanmax(np.abs(
        X.loc[common].to_numpy(dtype=float)
        - X2.loc[common].to_numpy(dtype=float))))
    # Regime labels on the H1 close/ATR the pipeline uses.
    h1 = close_stamped_frames(frames)["H1"]
    h1m = close_stamped_frames(mutated)["H1"]
    from .mtf import _atr
    reg = regime_labels(h1["close"], _atr(h1))
    reg2 = regime_labels(h1m["close"], _atr(h1m))
    past = reg.index[reg.index <= cut].intersection(reg2.index)
    regime_same = bool(
        (reg.loc[past].to_numpy() == reg2.loc[past].to_numpy()).all())
    ok = diff == 0.0 and regime_same
    return {
        "status": "pass" if ok else "fail",
        "cut": str(cut),
        "rows_compared": int(len(common)),
        "max_abs_diff": diff,
        "regime_labels_unchanged": regime_same,
        "method": "scale every bar opening after the cut by "
                  "1.05; past feature rows and regime labels "
                  "must be identical",
    }


def remeasure(frames: dict, sources: list[dict] | None = None,
              *, now=None, provenance=None) -> dict:
    """Run the fresh gate on ``frames`` and return the artifact.

    Never promotes: ``live_allowed`` is the gate verdict AND a
    passing causal audit AND at least one complete fresh block
    AND verified provenance whose source hashes match the
    stated sources. Absent/empty/unverified sources are
    fixture_or_unverified: labelled, live blocked.
    """
    prov = _provenance_state(provenance)
    stated = {s.get("timeframe"): s.get("sha256")
              for s in sources or []
              if isinstance(s, dict)
              and s.get("timeframe") in MTF_TFS}
    if prov["verified"] and (
            set(stated) != set(MTF_TFS)
            or sorted(stated.values())
            != sorted(prov["sources_sha256"])):
        provenance = None
    if provenance is not None and prov["verified"]:
        # File hashes name the bundle; frame hashes name the
        # tape. Both must match what will be evaluated.
        from .provenance import ProvenanceToken
        if type(provenance) is not ProvenanceToken \
                or not provenance.frames_bound(frames):
            provenance = None
    # Cap once: verdict, causal audit, feature rows/span
    # and frames_used all describe the evaluated tape,
    # never the uncapped tape beside a capped verdict.
    capped, _cap = cap_frames(frames, now)
    audit = causal_audit(capped)
    result = evaluate_frames(frames, now=now,
                             provenance=provenance)
    frames = capped
    X = build_mtf_frame(frames)
    blocks = int(result["blocks_evaluated"])
    variants = {}
    for spec in VARIANTS:
        entry = result["variants"][spec["name"]]
        verdict = entry["verdict"]
        variants[spec["name"]] = {
            "n_scored": _finite(entry["n_scored"]),
            "abstained": _finite(entry["abstained"]),
            "auc_up": _finite(entry["auc_up"]),
            "auc_dn": _finite(entry["auc_dn"]),
            "ece_up": _finite(entry.get("ece_up")),
            "ece_dn": _finite(entry.get("ece_dn")),
            "fired": _finite(entry["fired"]),
            "hit_rate": _finite(entry["hit_rate"]),
            "live_allowed": bool(verdict["live_allowed"]),
            "blockers": list(verdict["blockers"]),
        }
    _prov = result["provenance"]
    # Freshness judged at the stated decision clock so
    # historical recompute reproduces; wall-clock live
    # trust is fresh_gate_live/causal aged findings.
    _fresh = _live_tape_fresh(
        _prov.get("cap_timestamp"),
        _prov.get("evaluated_last_bar_close"), at=_cap)
    live = bool(result["live_allowed"]) and blocks > 0 \
        and audit["status"] == "pass" and _fresh
    if not _fresh:
        # Variant level too: no live statement anywhere
        # in an aged/stale artifact.
        for _entry in variants.values():
            _entry["live_allowed"] = False
    if blocks == 0:
        status = "inconclusive_zero_blocks"
    elif audit["status"] != "pass":
        status = "blocked_causal_audit"
    else:
        status = "live" if live else "blocked"
    used = [tf for tf in MTF_TFS
            if frames.get(tf) is not None and len(frames[tf])]
    artifact = {
        "artifact": ARTIFACT_SCHEMA,
        "gate_set_version": GATE_SET_VERSION,
        "fresh_start": str(FRESH_START),
        "block_bars": BLOCK_BARS,
        "horizon": HORIZON,
        "threshold": THRESHOLD,
        "variant_order": [s["name"] for s in VARIANTS],
        "selection_rule": "first predeclared variant passing all "
                          "gates; never best score, never flipped",
        "sources": sources or [],
        "provenance": result["provenance"],
        "friction_spread_source":
            result["friction_spread_source"],
        "frames_used": used,
        "frames_missing_from_full_stack": [
            tf for tf in MTF_TFS if tf not in used],
        "feature_rows": int(len(X)),
        "feature_columns": list(X.columns),
        "feature_span": [str(X.index.min()), str(X.index.max())]
        if len(X) else [None, None],
        "blocks_evaluated": blocks,
        "fresh_rows_graded": int(result["fresh_rows_graded"]),
        "variants": variants,
        "live_variant": result["live_variant"] if live else None,
        "live_allowed": live,
        "status": status,
        "causal_audit": audit,
        "evidence_level": (
            ("" if result["provenance"]["verified"] else
             "fixture_or_unverified: ")
            + ("repo-data causal audit + fresh block count; "
               "not a gate measurement until complete fresh "
               "blocks exist"
               if blocks == 0 else
               "prequential fresh-window gate measurement on "
               "the frames named above")),
        "limits": [
            "Unmeasured gate values are null, never invented.",
            "Zero complete fresh blocks measures nothing; the "
            "forecast stays blocked.",
            "Frames missing from the full MTF stack are named; "
            "a partial-stack verdict is not the live-stack "
            "measurement.",
            "Absent spread stays unknown and refuses at the "
            "friction gate; it is never read as zero friction.",
            "Absent, empty or unverified provenance is "
            "fixture_or_unverified and forces live_allowed "
            "false; only verified provenance may pass.",
            "A live statement expires with its cap and "
            "tape: an aged cap or stale last bar forces "
            "live_allowed false; historical numbers stay "
            "reproducible.",
        ],
    }
    if artifact["provenance"]["verified"]:
        # Attestation binds THIS artifact (cap/evaluated
        # record included), not only the gate payload:
        # causal verification checks it here. No key =
        # attestation stays None and live stays blocked.
        from .provenance import sign_payload
        attestation = sign_payload(artifact)
        if attestation is not None:
            artifact["provenance"] = {
                **artifact["provenance"],
                "attestation_hmac": attestation}
        elif artifact["live_allowed"]:
            artifact["live_allowed"] = False
            artifact["live_variant"] = None
            artifact["status"] = "blocked"
    return artifact
