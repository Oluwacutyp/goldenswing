"""Fresh-data ingestion audit: is this export fit to remeasure?

Readiness is derived, not asserted: potential blocks come from
the real MTF feature frame (warmup and stale-timeframe tolerance
included) planned by the real ``plan_blocks`` coverage rule, the
first block must have ``MIN_TRAIN_ROWS`` purged training rows
before it, every MTF timeframe must itself carry fresh coverage
aligned with the H1 fresh span plus 63 bars of warmup history,
and a stack audited more than ``MAX_STACK_AGE_DAYS`` after its
last H1 close is stale, not ready. Source provenance is
verified, not asserted: readiness requires a complete source
set for every MTF timeframe whose SHA-256/byte counts are
re-derived here from ``source_paths`` (no-follow, capped) and
match the caller-supplied entries; absent sources block as
``sources_absent`` and anything else unverified (incomplete
set, all-zero hash, empty file, no paths to re-derive from,
or a hash/byte mismatch) blocks as ``sources_unverified``.
``live_allowed`` is always False; readiness only means fit
to hand to ``remeasure``. Readiness also requires a bound
export identity (terminal/account/symbol/point, login and
server HMAC-bound under the identity key -- see
``provenance.bind_export_identity``): an anonymous bundle,
however clean its bars, is not ready, and a median spread
below one symbol point blocks as fabricated friction.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

import numpy as np
import pandas as pd

from .fresh_pipeline import (
    BLOCK_BARS,
    FRESH_START,
    HORIZON,
    MIN_TRAIN_ROWS,
    plan_blocks,
)
from .mtf import MTF_TFS, TF_MINUTES, build_mtf_frame, close_stamped_frames
from .provenance import bind_export_identity

MANIFEST_SCHEMA = "forecast-fresh-ingest-v2"
WARMUP_BARS = 63
MAX_STACK_AGE_DAYS = 7
MAX_SOURCE_BYTES = 512 * 1024 * 1024
# Below this a "spread" is epsilon dressing, not friction:
# 1e-12 spread graded friction-free bars as measured. Gold
# spreads are >= a tick (0.01); 1e-3 stays well under that.
MIN_PLAUSIBLE_SPREAD = 1e-3
_ALLOWED_COLUMNS = {"open", "high", "low", "close", "volume",
                    "tick_volume", "real_volume", "spread"}
_SHA256_RE = re.compile(r"[0-9a-f]{64}")


def _open_no_follow(path: Path) -> int:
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


def source_manifest(paths: dict) -> list[dict]:
    """SHA-256 provenance for {timeframe: path} source files.

    No-follow regular files only, streamed and capped; the
    manifest carries the basename, never an absolute local path.
    Callers that parse the bytes hash the same bytes they parsed
    (the loaders do); this helper is for unparsed files.
    """
    if type(paths) is not dict:
        raise ValueError("source_manifest: paths is not a mapping")
    out = []
    for tf in sorted(paths):
        path = Path(paths[tf])
        fd = _open_no_follow(path)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise ValueError(f"{path.name}: not a regular file")
            digest = hashlib.sha256()
            total = 0
            with os.fdopen(os.dup(fd), "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_SOURCE_BYTES:
                        raise ValueError(
                            f"{path.name}: source exceeds "
                            f"{MAX_SOURCE_BYTES} bytes")
                    digest.update(chunk)
        finally:
            os.close(fd)
        out.append({"timeframe": tf, "path": path.name,
                    "sha256": digest.hexdigest(),
                    "bytes": total})
    return out


MAX_IDENTITY_BYTES = 64 * 1024


def load_export_identity(path) -> dict:
    """Raw export identity claim from a private JSON file.

    No-follow, capped, JSON object. The file holds the raw
    login/server: it stays on the operator's machine, is never
    committed, and only its HMAC-bound sanitised block reaches
    a manifest or report.
    """
    path = Path(path)
    fd = _open_no_follow(path)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"{path.name}: not a regular file")
        if os.name == "posix" and info.st_mode & 0o077:
            # Raw login/server: operator-only means enforced,
            # not advised. A group/world-readable identity
            # file refuses by name (chmod 600).
            raise ValueError(
                f"{path.name}: identity file is group/world "
                "accessible; chmod 600")
        chunks, total = [], 0
        with os.fdopen(os.dup(fd), "rb") as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_IDENTITY_BYTES:
                    raise ValueError(
                        f"{path.name}: identity file exceeds "
                        f"{MAX_IDENTITY_BYTES} bytes")
                chunks.append(chunk)
    finally:
        os.close(fd)
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate_keys")
            obj[key] = value
        return obj
    try:
        identity = json.loads(
            b"".join(chunks).decode("utf-8"),
            object_pairs_hook=_no_dupes)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        detail = "duplicate keys" \
            if str(exc) == "duplicate_keys" \
            else type(exc).__name__
        raise ValueError(
            f"identity file is not valid JSON: {detail}") \
            from exc
    if type(identity) is not dict:
        raise ValueError("identity file is not a JSON object")
    return identity


def _validate_sources(sources) -> list[dict]:
    if sources is None:
        return []
    if type(sources) is not list:
        raise ValueError("audit_frames: sources is not a list")
    seen = set()
    for entry in sources:
        if type(entry) is not dict or set(entry) != {
                "timeframe", "path", "sha256", "bytes"}:
            raise ValueError(
                "audit_frames: source entry shape is not "
                "timeframe/path/sha256/bytes")
        tf, path = entry["timeframe"], entry["path"]
        if tf not in MTF_TFS or tf in seen:
            raise ValueError(
                "audit_frames: source timeframe is unknown "
                "or duplicated")
        seen.add(tf)
        if type(path) is not str or not path or path.startswith(
                ("/", "~")) or ".." in Path(path).parts:
            raise ValueError(
                "audit_frames: source path is not a relative label")
        if type(entry["sha256"]) is not str or not _SHA256_RE.fullmatch(
                entry["sha256"]):
            raise ValueError(
                "audit_frames: source sha256 is not a SHA-256")
        if type(entry["bytes"]) is not int or not (
                0 <= entry["bytes"] <= MAX_SOURCE_BYTES):
            raise ValueError(
                "audit_frames: source bytes is not a capped count")
    return sources


def _verify_sources(sources, source_paths):
    """(verified, blocker) for caller-supplied source entries.

    Shape alone never verifies: a complete MTF set with
    non-zero hashes and non-empty byte counts must re-derive
    exactly from ``source_paths`` under the no-follow capped
    reader. Forged all-zero hashes, ``sources=None`` and a
    complete-but-unrederived set all block by name.
    """
    if not sources:
        return False, "sources_absent"
    present = {entry["timeframe"] for entry in sources}
    if present != set(MTF_TFS):
        missing = ",".join(tf for tf in MTF_TFS
                           if tf not in present)
        return False, f"sources_unverified:incomplete:{missing}"
    forged = [entry["timeframe"] for entry in sources
              if entry["sha256"] == "0" * 64
              or entry["bytes"] <= 0]
    if forged:
        return False, ("sources_unverified:zero_hash_or_empty:"
                       + ",".join(sorted(forged)))
    if source_paths is None:
        return False, "sources_unverified:not_rederived"
    if type(source_paths) is not dict or set(source_paths) != set(
            MTF_TFS):
        return False, "sources_unverified:paths_incomplete"
    try:
        rederived = {entry["timeframe"]: entry
                     for entry in source_manifest(source_paths)}
    except (OSError, ValueError, TypeError) as exc:
        return False, ("sources_unverified:rederive_failed:"
                       + type(exc).__name__)
    mismatch = [entry["timeframe"] for entry in sources
                if rederived[entry["timeframe"]]["sha256"]
                != entry["sha256"]
                or rederived[entry["timeframe"]]["bytes"]
                != entry["bytes"]]
    if mismatch:
        return False, ("sources_unverified:mismatch:"
                       + ",".join(sorted(mismatch)))
    return True, None


def _validate_frame(tf, frame) -> None:
    if type(frame) is not pd.DataFrame:
        raise ValueError(f"audit_frames: {tf} is not a DataFrame")
    if frame.columns.duplicated().any() or any(
            type(c) is not str or c not in _ALLOWED_COLUMNS
            for c in frame.columns):
        raise ValueError(f"audit_frames: {tf} corrupt columns")
    idx = frame.index
    if not isinstance(idx, pd.DatetimeIndex) or idx.tz is None \
            or idx.hasnans or idx.has_duplicates \
            or not idx.is_monotonic_increasing:
        raise ValueError(
            f"audit_frames: {tf} index is not a chronological "
            "timezone-aware DatetimeIndex")
    for col in ("open", "high", "low", "close"):
        if col not in frame.columns \
                or frame[col].dtype.kind not in "fiu":
            raise ValueError(f"audit_frames: {tf} corrupt {col}")
        vals = frame[col].to_numpy(dtype=float)
        if not np.isfinite(vals).all() or (vals < 0.01).any() \
                or (vals > 1e6).any():
            raise ValueError(f"audit_frames: {tf} corrupt {col}")
    o = frame["open"].to_numpy(dtype=float)
    h = frame["high"].to_numpy(dtype=float)
    lo = frame["low"].to_numpy(dtype=float)
    c = frame["close"].to_numpy(dtype=float)
    if (h < lo).any() or (o > h).any() or (o < lo).any() \
            or (c > h).any() or (c < lo).any():
        raise ValueError(f"audit_frames: {tf} impossible OHLC")
    for col in ("volume", "tick_volume", "real_volume"):
        if col not in frame.columns:
            continue
        if frame[col].dtype.kind not in "fiu":
            raise ValueError(f"audit_frames: {tf} corrupt {col}")
        vals = frame[col].to_numpy(dtype=float)
        # NaN volume is corrupt, not unknown: isinf/<0/>cap
        # checks all pass NaN, which then graded as a bar.
        if not np.isfinite(vals).all() or (vals < 0).any() \
                or (vals > 1e12).any():
            raise ValueError(f"audit_frames: {tf} corrupt {col}")
    if "spread" in frame.columns:
        if frame["spread"].dtype.kind not in "fiu":
            raise ValueError(f"audit_frames: {tf} corrupt spread")
        vals = frame["spread"].to_numpy(dtype=float)
        # NaN spread stays unknown (spread_partial blocks);
        # infinite/negative spread is fabricated friction.
        if np.isinf(vals).any() or (vals < 0).any() \
                or (vals > 1e12).any():
            raise ValueError(f"audit_frames: {tf} corrupt spread")


def _frame_summary(tf, frame, now):
    idx = frame.index
    minutes = TF_MINUTES[tf]
    # Resolution-independent minutes: idx.asi8 units follow
    # the index resolution (ns vs us in newer pandas), so
    # asi8/60e9 read a 5-minute cadence as 0.005 minutes.
    gaps = np.asarray((idx[1:] - idx[:-1])
                      / pd.Timedelta(minutes=1), dtype=float) \
        if len(idx) > 1 else np.array([])
    spread = None
    if "spread" in frame.columns and len(frame):
        vals = frame["spread"].to_numpy(dtype=float)
        known = np.isfinite(vals) & (vals >= 0)
        plausible = np.isfinite(vals) & (
            vals >= MIN_PLAUSIBLE_SPREAD)
        spread = {
            # Coverage counts only plausible friction: 49%
            # zero spread or an all-1e-12 spread is partial,
            # never full coverage with a positive median.
            "coverage": float(plausible.mean()),
            "zero_fraction": float(
                (np.isfinite(vals) & (vals == 0)).mean()),
            # Median is in POINTS (bar spread column),
            # never dollars: named both ways, legacy
            # "median" kept for existing readers.
            "median": float(np.median(vals[known]))
            if known.any() else None,
            "median_points": float(np.median(vals[known]))
            if known.any() else None,
            "units": "points",
        }
    close_idx = idx + pd.Timedelta(minutes=minutes)
    fresh = idx >= FRESH_START
    fresh_gaps = gaps[idx[1:] >= FRESH_START] if len(gaps) \
        else np.array([])
    return {
        "rows": int(len(frame)),
        "start": str(idx.min()) if len(idx) else None,
        "end": str(idx.max()) if len(idx) else None,
        "end_close": str(close_idx.max()) if len(idx) else None,
        "duplicates": int(idx.duplicated().sum()),
        "monotonic": bool(idx.is_monotonic_increasing),
        "median_cadence_minutes": float(np.median(gaps))
        if len(gaps) else None,
        "dense_gap_fraction": float(
            (gaps < minutes * 55 / 60).mean()) if len(gaps) else 0.0,
        "gaps_over_1p5x_cadence": int(
            (gaps > 1.5 * minutes).sum()) if len(gaps) else 0,
        "largest_gap_minutes": float(gaps.max()) if len(gaps)
        else None,
        "largest_fresh_gap_minutes": float(fresh_gaps.max())
        if len(fresh_gaps) else None,
        "fresh_rows": int(fresh.sum()),
        "fresh_start": str(idx[fresh].min()) if fresh.any() else None,
        "fresh_end": str(idx[fresh].max()) if fresh.any() else None,
        "warmup_bars_before_fresh": int(
            (close_idx <= FRESH_START).sum()),
        "spread": spread,
        "trailing_bar_forming": bool(
            len(idx) and close_idx.max() > now),
    }


def _cross_tf_closes(frames):
    stamped = {}
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is not None and len(frame):
            s = frame["close"].astype(float).copy()
            s.index = s.index + pd.Timedelta(
                minutes=TF_MINUTES[tf])
            stamped[tf] = s
    pairs, mismatches, worst = [], 0, 0.0
    tfs = sorted(stamped, key=lambda t: TF_MINUTES[t])
    for i, a in enumerate(tfs):
        for b in tfs[i + 1:]:
            common = stamped[a].index.intersection(stamped[b].index)
            if not len(common):
                # A shifted timeframe (e.g. M5 +2min) shares no
                # close instant with the stack; omitting the
                # pair silently read misalignment as agreement.
                pairs.append({"pair": f"{a}/{b}",
                              "common_close_instants": 0,
                              "mismatches": 0,
                              "max_abs_diff": None})
                continue
            diff = (stamped[a].loc[common]
                    - stamped[b].loc[common]).abs()
            bad = int((diff > 1e-6).sum())
            mismatches += bad
            worst = max(worst, float(diff.max()))
            pairs.append({"pair": f"{a}/{b}",
                          "common_close_instants": int(len(common)),
                          "mismatches": bad,
                          "max_abs_diff": float(diff.max())})
    return {"pairs": pairs, "total_mismatches": mismatches,
            "max_abs_diff": worst,
            "pairs_without_common_closes": [
                pair["pair"] for pair in pairs
                if pair["common_close_instants"] == 0]}


def _planned_blocks(frames, now):
    try:
        X = build_mtf_frame(frames)
    except Exception as exc:  # noqa: BLE001 - named, not hidden
        return [], 0, None, None, 0, type(exc).__name__
    if not len(X):
        return [], 0, None, None, 0, None
    try:
        from .labels import build_labels_for_horizon
        from .mtf import _atr
        h1_close = close_stamped_frames(frames)["H1"]
        labels = build_labels_for_horizon(
            h1_close, _atr(h1_close).to_numpy(dtype=float), HORIZON)
        yu = labels["y_up"].reindex(X.index).to_numpy(dtype=float)
        yd = labels["y_dn"].reindex(X.index).to_numpy(dtype=float)
    except Exception as exc:  # noqa: BLE001
        return [], int(len(X)), str(X.index.min()), \
            str(X.index.max()), 0, type(exc).__name__
    pos = np.arange(len(X))
    known = np.isfinite(yu) & np.isfinite(yd) & (yu + yd <= 1) \
        & (pos + HORIZON < len(X)) \
        & np.asarray(X.index + pd.Timedelta(hours=HORIZON) <= now)
    blocks = plan_blocks(X.index, known)
    train_rows = int(
        (known & (pos + HORIZON < blocks[0].min())).sum()) \
        if blocks else 0
    return blocks, int(len(X)), str(X.index.min()), \
        str(X.index.max()), train_rows, None


def audit_frames(frames: dict, sources: list[dict] | None = None,
                 *, now=None, source_paths: dict | None = None,
                 identity: dict | None = None,
                 identity_key=None,
                 ignored_timeframes=None) -> dict:
    """Ingestion manifest + readiness verdict. Never promotes."""
    if type(frames) is not dict or any(
            type(tf) is not str for tf in frames):
        raise ValueError("audit_frames: frames is not a TF mapping")
    sources = _validate_sources(sources)
    if now is None:
        now = pd.Timestamp.now(tz="UTC")
    else:
        if isinstance(now, (bool, int, float, str)):
            raise ValueError("audit_frames: now is not a timestamp")
        now = pd.Timestamp(now)
        if pd.isna(now) or now.tz is None:
            raise ValueError(
                "audit_frames: now must be timezone-aware; "
                "a naive clock is refused, never guessed UTC")
        now = now.tz_convert("UTC")
    relevant = {}
    for tf in MTF_TFS:
        frame = frames.get(tf)
        if frame is not None and len(frame):
            _validate_frame(tf, frame)
            relevant[tf] = frame
    ignored = sorted(
        {tf for tf in frames if tf not in MTF_TFS}
        | {tf for tf in (ignored_timeframes or [])
           if tf in ("M30", "H2")})
    summaries = {tf: _frame_summary(tf, relevant[tf], now)
                 for tf in sorted(relevant)}
    blockers = []
    sources_verified, source_blocker = _verify_sources(
        sources, source_paths)
    if source_blocker:
        blockers.append(source_blocker)
    identity_block, identity_blockers = bind_export_identity(
        identity, identity_key)
    blockers.extend(identity_blockers)
    symbol_point = identity_block["symbol"]["point"] \
        if identity_block["identity_bound"] else None
    if identity_block["identity_bound"] and source_paths:
        # The filename symbol must be the bound symbol: EURUSD
        # files under an XAUUSDm identity readied as gold.
        import re as _re
        for tf in MTF_TFS:
            path = source_paths.get(tf)
            if path is None:
                continue
            name = Path(path).name
            segment = name[len(f"mt5-{tf}-"):-4] \
                if name.startswith(f"mt5-{tf}-") \
                and name.endswith(".csv") else ""
            if _re.fullmatch(r"[A-Z]{6}m?", segment) and \
                    segment != identity_block["symbol"]["name"]:
                blockers.append(
                    f"filename_symbol_mismatch:{tf}:{segment}")
    if now > pd.Timestamp.now(tz="UTC") + pd.Timedelta(days=1):
        blockers.append("audit_clock_future")
    missing = [tf for tf in MTF_TFS if tf not in summaries]
    if missing:
        blockers.append(f"missing_timeframes:{','.join(missing)}")
    h1 = summaries.get("H1")
    h1_end_close = pd.Timestamp(h1["end_close"]) if h1 else None
    for tf, s in summaries.items():
        minutes = TF_MINUTES[tf]
        if s["trailing_bar_forming"]:
            blockers.append(f"trailing_bar_forming:{tf}")
        if pd.Timestamp(s["end_close"]) > now + pd.Timedelta(days=1):
            blockers.append(f"future_bars:{tf}")
        if s["spread"] is None:
            blockers.append(f"spread_absent:{tf}")
        else:
            if s["spread"]["coverage"] < 1.0:
                blockers.append(f"spread_partial:{tf}")
            if s["spread"]["zero_fraction"] > 0:
                blockers.append(
                    f"spread_zero_fraction:{tf}:"
                    f"{s['spread']['zero_fraction']:.3f}")
            if s["spread"]["median"] == 0:
                blockers.append(f"spread_zero:{tf}")
            elif s["spread"]["median"] < MIN_PLAUSIBLE_SPREAD:
                blockers.append(f"spread_below_floor:{tf}")
            elif symbol_point is not None:
                # MT5 bar spread is in points (integer), not
                # price units: every bar must carry integral
                # points >= 1, and the median price spread
                # (median points x point) must be plausible
                # gold friction, never epsilon dressing.
                vals = relevant[tf]["spread"].to_numpy(
                    dtype=float)
                finite = vals[np.isfinite(vals)]
                if len(finite) != len(vals) or (
                        finite < 1).any() or (
                        np.abs(finite - np.round(finite))
                        > 1e-9).any():
                    blockers.append(
                        f"spread_not_integral_points:{tf}")
                elif not 0.01 <= s["spread"]["median"] \
                        * symbol_point <= 5.0:
                    blockers.append(
                        f"spread_median_implausible:{tf}")
        if s["fresh_rows"] == 0:
            blockers.append(f"no_fresh_rows:{tf}")
        if s["warmup_bars_before_fresh"] < WARMUP_BARS:
            blockers.append(
                f"insufficient_warmup_history:{tf}:"
                f"{s['warmup_bars_before_fresh']}<{WARMUP_BARS}")
        median = s["median_cadence_minutes"]
        if median is None or not (
                minutes * 55 / 60 <= median <= minutes * 65 / 60):
            blockers.append(f"cadence_mismatch:{tf}")
        if s["dense_gap_fraction"] > 0.02:
            blockers.append(f"dense_cadence:{tf}")
        if s["largest_fresh_gap_minutes"] is not None and \
                s["largest_fresh_gap_minutes"] > 4 * 24 * 60:
            blockers.append(f"fresh_gap:{tf}")
        if h1_end_close is not None and tf != "H1":
            tol = pd.Timedelta(minutes=max(2 * minutes, 65)) + (
                pd.Timedelta(days=2) if tf in ("H4", "D1")
                else pd.Timedelta(0))
            if pd.Timestamp(s["end_close"]) < h1_end_close - tol:
                blockers.append(f"stale_timeframe:{tf}")
    fresh_h1 = h1["fresh_rows"] if h1 else 0
    stack_age_days = float(
        (now - h1_end_close) / pd.Timedelta(days=1)) \
        if h1_end_close is not None else None
    if stack_age_days is not None and \
            stack_age_days > MAX_STACK_AGE_DAYS:
        blockers.append(
            f"stale_stack_age:{stack_age_days:.1f}d>"
            f"{MAX_STACK_AGE_DAYS}d")
    if missing:
        blocks, feature_rows = [], 0
        feature_start = feature_end = None
        train_rows, plan_error = 0, None
    else:
        blocks, feature_rows, feature_start, feature_end, \
            train_rows, plan_error = _planned_blocks(relevant, now)
    potential = len(blocks)
    if plan_error:
        blockers.append(f"mtf_frame_unbuildable:{plan_error}")
    if fresh_h1 == 0:
        blockers.append("zero_fresh_h1_rows")
    elif potential == 0 and not missing:
        blockers.append("no_complete_fresh_block_possible")
    if blocks and train_rows < MIN_TRAIN_ROWS:
        blockers.append(
            f"insufficient_train_rows_before_first_block:"
            f"{train_rows}<{MIN_TRAIN_ROWS}")
    if feature_rows and h1 and h1["fresh_start"] is not None:
        first_fresh_close = pd.Timestamp(h1["fresh_start"]) \
            + pd.Timedelta(minutes=TF_MINUTES["H1"])
        if pd.Timestamp(feature_start) > first_fresh_close:
            blockers.append("warmup_history_missing_at_fresh_start")
    cross = _cross_tf_closes(relevant)
    if cross["total_mismatches"]:
        blockers.append("cross_timeframe_close_mismatch")
    for pair in cross["pairs_without_common_closes"]:
        blockers.append(
            f"cross_timeframe_no_common_closes:{pair}")
    manifest = {
        "artifact": MANIFEST_SCHEMA,
        "fresh_start": str(FRESH_START),
        "block_bars": BLOCK_BARS,
        "horizon": HORIZON,
        "warmup_bars_required": WARMUP_BARS,
        "min_train_rows": MIN_TRAIN_ROWS,
        "max_stack_age_days": MAX_STACK_AGE_DAYS,
        "stack_age_days": stack_age_days,
        "audited_at": str(now),
        "sources": sources,
        "sources_verified": sources_verified,
        "source_verification": (
            "complete MTF source set re-derived from "
            "source_paths (no-follow, capped) and matched "
            "sha256/bytes" if sources_verified else
            "not verified; readiness blocked by name"),
        "min_plausible_spread": MIN_PLAUSIBLE_SPREAD,
        "frames": summaries,
        "frames_missing_from_full_stack": missing,
        "ignored_timeframes": ignored,
        "fresh_h1_rows": fresh_h1,
        "feature_rows": feature_rows,
        "feature_span": [feature_start, feature_end],
        "potential_complete_blocks": int(potential),
        "train_rows_before_first_block": train_rows,
        "cross_timeframe_closes": cross,
        "export_identity": identity_block,
        "identity_bound": identity_block["identity_bound"],
        "ready_for_remeasure": not blockers,
        "blockers": blockers,
        "live_allowed": False,
        "evidence_level": (
            "ingestion provenance/readiness only; not a gate "
            "measurement and never a promotion"),
        "limits": [
            "Readiness means fit to hand to remeasure; the "
            "p5-gates-v1 verdict is remeasure's alone.",
            "Potential blocks are planned by the real MTF "
            "frame and plan_blocks coverage rule, not row "
            "arithmetic; they are not blocks evaluated.",
            "Absent/partial/zero/epsilon spread blocks "
            "readiness; friction is never read as zero.",
            "Caller-supplied source hashes alone never verify; "
            "readiness requires re-derivation from source "
            "paths, else sources_absent/sources_unverified.",
            "A timeframe sharing no close instant with "
            "another stack timeframe blocks; misalignment is "
            "never omitted as agreement.",
            "A forming trailing bar blocks readiness; partial "
            "bars are not graded as complete.",
            f"A stack audited more than {MAX_STACK_AGE_DAYS} "
            "days after its last H1 close is stale, not ready.",
            "Readiness requires a bound export identity "
            "(terminal/account/symbol/point, login and server "
            "HMAC-bound under the identity key); an anonymous "
            "bundle blocks as export_identity_absent. Identity "
            "is an operator-attested claim bound to the bundle, "
            "not proof of capture from that terminal.",
        ],
    }
    canonical = json.dumps(
        manifest, sort_keys=True, default=str, allow_nan=False)
    manifest["manifest_hash"] = hashlib.sha256(
        canonical.encode()).hexdigest()
    return manifest
