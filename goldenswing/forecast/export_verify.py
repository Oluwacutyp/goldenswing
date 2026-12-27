"""Independent verification of a fresh MT5 export bundle.

The ingest manifest (``forecast-fresh-ingest-v2``) is a claim, not
proof. This verifier trusts none of it: it re-reads every export
file once from a no-follow descriptor under a byte cap, hashes
exactly the bytes it parses, recomputes per-timeframe row counts,
spans, cadence, gaps, duplicates, monotonicity, OHLC sanity,
spread presence, cross-timeframe close alignment, fresh-window
coverage against ``FRESH_START``, warmup and -- via the real
``audit_frames`` readiness derivation on the independently parsed
frames -- potential complete blocks and purged train rows. Every
manifest field that can be recomputed is compared -- the exact
top-level key set, ``stack_age_days``, ``feature_span``,
``evidence_level``, ``limits``, ``audited_at``, and the whole
cross-timeframe close claim including every pair -- so a
correctly re-hashed forgery with extra keys (say a fake
``gate_verdict``) or altered unchecked claims still blocks by
name. The bound export identity (terminal/account/symbol/
point) is re-derived from the raw identity claim and identity
key supplied at verification; without them, or on mismatch,
verification blocks by name and never fits. Non-finite
(NaN/Inf) manifest claims are named blockers
in a completed verification, never a crash.  Tampering, forgery
(including claiming ``live_allowed`` or altered constants) and
bundle/manifest divergence are named blockers, never silently
absorbed.

The only positive verdict is ``fit_for_remeasure``. This module
evaluates no gate block and invents no gate number: gate metrics
are always ``None`` here, ``live_allowed`` and
``promotion_authorized`` are always ``False``, and a bundle with
zero fresh rows reports zero potential blocks honestly.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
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
)
from .ingest import (
    MANIFEST_SCHEMA,
    MAX_SOURCE_BYTES,
    MIN_PLAUSIBLE_SPREAD,
    MAX_STACK_AGE_DAYS,
    WARMUP_BARS,
    _open_no_follow,
    audit_frames,
)
from .mtf import MTF_TFS, TF_MINUTES
from .provenance import (
    attest_export_report,
    empty_export_identity,
    export_identity_block_valid,
    frame_sources,
    identity_key_id,
    verify_export_identity,
)

VERIFY_SCHEMA = "forecast-fresh-export-verify-v1"
EXTRA_TFS = ("M30", "H2")
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
_ALLOWED_COLUMNS = {"time", "open", "high", "low", "close",
                    "volume", "tick_volume", "real_volume",
                    "spread"}
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_TZ_SUFFIX_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$")
_MT5_FILE_RE = re.compile(r"mt5-([A-Za-z0-9]+)-.*\.csv")
# The exact ingest-manifest claim surface (ingest.audit_frames).
# Any extra key -- a fake gate_verdict, a promotion claim, anything
# -- or any missing key is a named blocker, re-hashed or not.
MANIFEST_KEYS = {
    "artifact", "fresh_start", "block_bars", "horizon",
    "warmup_bars_required", "min_train_rows", "max_stack_age_days",
    "stack_age_days", "audited_at", "sources", "frames",
    "frames_missing_from_full_stack", "ignored_timeframes",
    "fresh_h1_rows", "feature_rows", "feature_span",
    "potential_complete_blocks", "train_rows_before_first_block",
    "cross_timeframe_closes", "ready_for_remeasure", "blockers",
    "live_allowed", "evidence_level", "limits", "manifest_hash",
    # Carried ingest (#6) provenance claims: compared below
    # against recomputation/constants, never merely allowed.
    "sources_verified", "source_verification",
    "min_plausible_spread",
    # Bound export identity (terminal/account/symbol/point):
    # re-derived from the raw identity + key at verify time,
    # never trusted from the manifest alone.
    "export_identity", "identity_bound",
}
_SOURCE_VERIFIED_TEXT = (
    "complete MTF source set re-derived from "
    "source_paths (no-follow, capped) and matched "
    "sha256/bytes")
_SOURCE_UNVERIFIED_TEXT = (
    "not verified; readiness blocked by name")
_EXPECTED_EVIDENCE_LEVEL = (
    "ingestion provenance/readiness only; not a gate "
    "measurement and never a promotion")
_EXPECTED_LIMITS = [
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
]


def _read_capped_no_follow(path: Path, cap: int) -> bytes:
    fd = _open_no_follow(path)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"{path.name}: not a regular file")
        chunks, total = [], 0
        with os.fdopen(os.dup(fd), "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    raise ValueError(
                        f"{path.name}: exceeds {cap} bytes")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def load_manifest(path) -> dict:
    """Read an ingest manifest: no-follow, capped, JSON object."""
    raw = _read_capped_no_follow(Path(path), MAX_MANIFEST_BYTES)
    try:
        # NaN/Infinity tokens parse to non-finite floats here and
        # are blocked by name in verification (exit 3), not
        # refused as unreadable.  Deep nesting / huge integers are
        # garbage JSON: named ValueError, never a traceback.
        def _no_dupes(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("duplicate_keys")
                obj[key] = value
            return obj
        manifest = json.loads(raw.decode("utf-8"),
                              object_pairs_hook=_no_dupes)
    except (UnicodeDecodeError, ValueError, RecursionError,
            MemoryError) as exc:
        detail = "duplicate keys" \
            if str(exc) == "duplicate_keys" \
            else type(exc).__name__
        raise ValueError(
            f"manifest is not valid JSON: {detail}") from exc
    if type(manifest) is not dict:
        raise ValueError("manifest is not a JSON object")
    return manifest


def _parse_export(tf, name, raw, blockers):
    """Parse one export's hashed bytes; name every defect.

    Returns a frame indexed by bar-open time (UTC) or ``None``
    when the bytes cannot yield a frame at all. Defective but
    parseable frames are returned alongside their blockers so
    the report still shows recomputed statistics; nothing is
    sorted, deduplicated or coerced into looking clean.
    """
    try:
        df = pd.read_csv(io.BytesIO(raw))
    except Exception as exc:  # noqa: BLE001 - named, not hidden
        blockers.append(f"unparseable_export:{tf}:{type(exc).__name__}")
        return None
    if df.columns.duplicated().any() or any(
            type(c) is not str or c not in _ALLOWED_COLUMNS
            for c in df.columns) or "time" not in df.columns:
        blockers.append(f"corrupt_columns:{tf}")
        return None
    if not len(df):
        blockers.append(f"empty_export:{tf}")
        return None
    raw_times = df["time"].astype(str)
    if not raw_times.str.contains(_TZ_SUFFIX_RE).all():
        # The pipeline loader would silently assume UTC; a
        # broker-local naive tape graded as UTC is a different
        # clock. Named and blocking, never guessed.
        blockers.append(f"naive_timestamps_assumed_utc:{tf}")
    times = pd.to_datetime(df["time"], utc=True, errors="coerce")
    if times.isna().any():
        blockers.append(
            f"unparseable_timestamps:{tf}:{int(times.isna().sum())}")
        return None
    frame = df.drop(columns=["time"]).copy()
    frame.index = pd.DatetimeIndex(times)
    for col in frame.columns:
        if frame[col].dtype.kind not in "fiu":
            blockers.append(f"corrupt_column:{tf}:{col}")
    return frame


def _frame_stats(tf, frame, now, blockers):
    """Recomputed per-TF statistics + defect blockers."""
    idx = frame.index
    minutes = TF_MINUTES[tf]
    duplicates = int(idx.duplicated().sum())
    monotonic = bool(idx.is_monotonic_increasing)
    if duplicates:
        blockers.append(f"duplicate_timestamps:{tf}:{duplicates}")
    if not monotonic:
        blockers.append(f"non_monotonic_timestamps:{tf}")
    for col in ("open", "high", "low", "close"):
        if col not in frame.columns:
            blockers.append(f"missing_column:{tf}:{col}")
    ohlc_ok = all(c in frame.columns
                  and frame[c].dtype.kind in "fiu"
                  for c in ("open", "high", "low", "close"))
    if ohlc_ok:
        o = frame["open"].to_numpy(dtype=float)
        h = frame["high"].to_numpy(dtype=float)
        lo = frame["low"].to_numpy(dtype=float)
        c = frame["close"].to_numpy(dtype=float)
        if not (np.isfinite(o).all() and np.isfinite(h).all()
                and np.isfinite(lo).all()
                and np.isfinite(c).all()):
            blockers.append(f"non_finite_ohlc:{tf}")
        elif (np.minimum(np.minimum(o, h), np.minimum(lo, c))
                < 0.01).any() or (h > 1e6).any():
            blockers.append(f"implausible_ohlc_magnitude:{tf}")
        elif (h < lo).any() or (o > h).any() or (o < lo).any() \
                or (c > h).any() or (c < lo).any():
            blockers.append(f"impossible_ohlc:{tf}")
    for col in ("volume", "tick_volume", "real_volume"):
        if col in frame.columns \
                and frame[col].dtype.kind in "fiu":
            vals = frame[col].to_numpy(dtype=float)
            if np.isinf(vals).any() or (vals < 0).any():
                blockers.append(f"corrupt_{col}:{tf}")
    spread = None
    if "spread" in frame.columns \
            and frame["spread"].dtype.kind in "fiu" and len(frame):
        vals = frame["spread"].to_numpy(dtype=float)
        known = np.isfinite(vals) & (vals >= 0)
        plausible = np.isfinite(vals) & (
            vals >= MIN_PLAUSIBLE_SPREAD)
        spread = {
            # Mirror carried ingest: coverage counts only
            # plausible friction; zero fraction is its own claim.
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
        if (vals < 0).any() or np.isinf(vals).any():
            blockers.append(f"corrupt_spread:{tf}")
    # Resolution-independent minutes (pandas 3 asi8 is us, not
    # ns: asi8/60e9 read a 60-minute cadence as 0.06 minutes).
    gaps = np.asarray((idx[1:] - idx[:-1])
                      / pd.Timedelta(minutes=1), dtype=float) \
        if len(idx) > 1 else np.array([])
    close_idx = idx + pd.Timedelta(minutes=minutes)
    fresh = idx >= FRESH_START
    fresh_gaps = gaps[idx[1:] >= FRESH_START] if len(gaps) \
        else np.array([])
    return {
        "rows": int(len(frame)),
        "start": str(idx.min()) if len(idx) else None,
        "end": str(idx.max()) if len(idx) else None,
        "end_close": str(close_idx.max()) if len(idx) else None,
        "duplicates": duplicates,
        "monotonic": monotonic,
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
        "fresh_start": str(idx[fresh].min()) if fresh.any()
        else None,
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
        if frame is not None and len(frame) \
                and "close" in frame.columns \
                and frame["close"].dtype.kind in "fiu" \
                and not frame.index.has_duplicates:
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
                # Mirror carried ingest: a pair sharing no close
                # instant is misalignment named, never omitted.
                pairs.append({"pair": f"{a}/{b}",
                              "common_close_instants": 0,
                              "mismatches": 0,
                              "max_abs_diff": None})
                continue
            diff = (stamped[a].loc[common]
                    - stamped[b].loc[common]).abs()
            finite = np.isfinite(diff.to_numpy(dtype=float))
            bad = int(((diff > 1e-6) & finite).sum()) \
                + int((~finite).sum())
            mismatches += bad
            if finite.any():
                worst = max(worst, float(diff[finite].max()))
            pairs.append({"pair": f"{a}/{b}",
                          "common_close_instants": int(len(common)),
                          "mismatches": bad,
                          "max_abs_diff": float(diff[finite].max())
                          if finite.any() else None})
    return {"pairs": pairs, "total_mismatches": mismatches,
            "max_abs_diff": worst,
            "pairs_without_common_closes": [
                pair["pair"] for pair in pairs
                if pair["common_close_instants"] == 0]}


def _close(claimed, actual, _depth=0) -> bool:
    """Claim-vs-recomputed equality that garbage cannot crash.

    Non-finite or huge claimed numbers are simply not close;
    lists compare element-wise (cross-TF pairs, feature span);
    pathological nesting is not close, never a RecursionError.
    """
    if _depth > 20:
        return False
    if isinstance(claimed, bool) or isinstance(actual, bool):
        return claimed is actual
    if isinstance(claimed, (int, float)) \
            and isinstance(actual, (int, float)):
        try:
            claimed_f, actual_f = float(claimed), float(actual)
        except (OverflowError, ValueError):
            return False
        if not (math.isfinite(claimed_f)
                and math.isfinite(actual_f)):
            return False
        return bool(np.isclose(claimed_f, actual_f,
                               rtol=1e-9, atol=1e-9,
                               equal_nan=False))
    if isinstance(actual, dict) and isinstance(claimed, dict):
        return set(claimed) == set(actual) and all(
            _close(claimed[k], actual[k], _depth + 1)
            for k in actual)
    if isinstance(actual, (list, tuple)) \
            and isinstance(claimed, (list, tuple)):
        return len(claimed) == len(actual) and all(
            _close(c, a, _depth + 1)
            for c, a in zip(claimed, actual))
    return claimed == actual


def _non_finite_claims(manifest) -> list[str]:
    """Named paths of NaN/Inf claims anywhere in the manifest."""
    found = []

    def walk(value, path, depth):
        if len(found) >= 20:
            return
        if depth > 20:
            found.append(f"manifest_claim_too_deep:{path}")
            return
        if isinstance(value, float) and not math.isfinite(value):
            found.append(f"manifest_non_finite_claim:{path}")
        elif isinstance(value, dict):
            for key in sorted(value, key=repr):
                walk(value[key], f"{path}.{key}", depth + 1)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]", depth + 1)

    walk(manifest, "manifest", 0)
    return found


def _claim_echo(value):
    """Report-safe echo of a claimed value (strict-JSON always)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value[:128]
    if isinstance(value, int) and abs(value) <= 10 ** 15:
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    return f"<{type(value).__name__}>"


def _manifest_blockers(manifest, bundle, stats, cross,
                       recomputed, ignored_tfs):
    """Every recomputable manifest claim, compared by name."""
    blockers = []
    blockers.extend(_non_finite_claims(manifest))
    for key in sorted(set(manifest) - MANIFEST_KEYS, key=repr):
        blockers.append(f"manifest_extra_key:{key}")
    for key in sorted(MANIFEST_KEYS - set(manifest)):
        blockers.append(f"manifest_missing_key:{key}")
    if manifest.get("artifact") != MANIFEST_SCHEMA:
        blockers.append("manifest_schema_mismatch")
    if manifest.get("evidence_level") != _EXPECTED_EVIDENCE_LEVEL:
        blockers.append("manifest_mismatch:evidence_level")
    if manifest.get("limits") != _EXPECTED_LIMITS:
        blockers.append("manifest_mismatch:limits")
    if type(manifest.get("sources_verified")) is not bool:
        blockers.append("manifest_mismatch:sources_verified")
    expected_source_text = _SOURCE_VERIFIED_TEXT \
        if manifest.get("sources_verified") is True \
        else _SOURCE_UNVERIFIED_TEXT
    if manifest.get("source_verification") != expected_source_text:
        blockers.append("manifest_mismatch:source_verification")
    claimed_hash = manifest.get("manifest_hash")
    body = {k: v for k, v in manifest.items()
            if k != "manifest_hash"}
    try:
        canonical = json.dumps(body, sort_keys=True, default=str,
                               allow_nan=False)
        actual_hash = hashlib.sha256(canonical.encode()).hexdigest()
    except (TypeError, ValueError, RecursionError, MemoryError):
        actual_hash = None
    hash_valid = bool(type(claimed_hash) is str
                      and _SHA256_RE.fullmatch(claimed_hash)
                      and claimed_hash == actual_hash)
    if not hash_valid:
        blockers.append("manifest_hash_mismatch")
    # Forgery checks hold even for a correctly re-hashed claim.
    if manifest.get("live_allowed") is not False:
        blockers.append("manifest_live_allowed_claim")
    if manifest.get("promotion_authorized", False) is not False:
        blockers.append("manifest_promotion_claim")
    constants = {
        "fresh_start": str(FRESH_START),
        "block_bars": BLOCK_BARS,
        "horizon": HORIZON,
        "warmup_bars_required": WARMUP_BARS,
        "min_train_rows": MIN_TRAIN_ROWS,
        "max_stack_age_days": MAX_STACK_AGE_DAYS,
        "min_plausible_spread": MIN_PLAUSIBLE_SPREAD,
    }
    for field, expected in constants.items():
        if not _close(manifest.get(field), expected):
            blockers.append(f"manifest_constant_mismatch:{field}")
    sources = manifest.get("sources")
    if type(sources) is not list:
        blockers.append("manifest_sources_not_a_list")
        sources = []
    seen = set()
    for entry in sources:
        if type(entry) is not dict or set(entry) != {
                "timeframe", "path", "sha256", "bytes"} \
                or type(entry.get("timeframe")) is not str \
                or type(entry.get("path")) is not str \
                or type(entry.get("sha256")) is not str \
                or type(entry.get("bytes")) is not int:
            blockers.append("manifest_source_shape_mismatch")
            continue
        tf = entry["timeframe"]
        if tf not in MTF_TFS or tf in seen:
            blockers.append(
                f"manifest_source_timeframe_mismatch:{tf}")
            continue
        seen.add(tf)
        actual = bundle.get(tf)
        if actual is None:
            blockers.append(f"manifest_source_without_file:{tf}")
            continue
        if entry["sha256"] != actual["sha256"]:
            blockers.append(f"source_hash_mismatch:{tf}")
        if entry["bytes"] != actual["bytes"]:
            blockers.append(f"source_bytes_mismatch:{tf}")
        if entry["path"] not in (actual["path"], f"export:{tf}"):
            blockers.append(f"source_path_mismatch:{tf}")
    for tf in MTF_TFS:
        if tf in bundle and tf not in seen:
            blockers.append(f"manifest_source_missing:{tf}")
    claimed_frames = manifest.get("frames")
    if type(claimed_frames) is not dict:
        blockers.append("manifest_frames_not_a_mapping")
        claimed_frames = {}
    for tf in sorted(set(claimed_frames) | set(stats), key=repr):
        if tf not in claimed_frames:
            blockers.append(f"manifest_frame_missing:{tf}")
            continue
        if tf not in stats:
            blockers.append(f"manifest_frame_without_file:{tf}")
            continue
        claimed = claimed_frames[tf]
        if type(claimed) is not dict:
            blockers.append(f"manifest_frame_mismatch:{tf}:shape")
            continue
        if set(claimed) != set(stats[tf]):
            blockers.append(f"manifest_frame_mismatch:{tf}:keys")
        for field, actual in stats[tf].items():
            # trailing_bar_forming included: stats are computed at
            # the manifest's own audited_at, so it is recomputable.
            if not _close(claimed.get(field), actual):
                blockers.append(
                    f"manifest_frame_mismatch:{tf}:{field}")
        for field in sorted(set(claimed) - set(stats[tf]),
                            key=repr):
            blockers.append(
                f"manifest_frame_mismatch:{tf}:extra:{field}")
    claimed_cross = manifest.get("cross_timeframe_closes")
    # The whole claim, every pair included -- not just the totals.
    if type(claimed_cross) is not dict \
            or not _close(claimed_cross, cross):
        blockers.append("manifest_cross_close_mismatch")
    if recomputed is not None:
        for field in ("fresh_h1_rows", "feature_rows",
                      "potential_complete_blocks",
                      "train_rows_before_first_block",
                      "frames_missing_from_full_stack",
                      "stack_age_days", "feature_span",
                      "sources_verified", "source_verification",
                      "export_identity", "identity_bound"):
            if not _close(manifest.get(field), recomputed[field]):
                blockers.append(f"manifest_mismatch:{field}")
        if manifest.get("audited_at") != recomputed["audited_at"]:
            blockers.append("manifest_mismatch:audited_at")
        if manifest.get("ready_for_remeasure") is not \
                recomputed["ready_for_remeasure"]:
            blockers.append("manifest_ready_mismatch")
        claimed_blockers = manifest.get("blockers")
        if type(claimed_blockers) is not list or not all(
                type(b) is str for b in claimed_blockers) \
                or sorted(claimed_blockers) != sorted(
                recomputed["blockers"]):
            blockers.append("manifest_blockers_mismatch")
    if manifest.get("ignored_timeframes") != sorted(ignored_tfs):
        blockers.append("manifest_mismatch:ignored_timeframes")
    return blockers, hash_valid


def verify_export_bundle(export, manifest, *, now=None,
                         identity=None, identity_key=None) -> dict:
    """Verify bundle bytes against an ingest manifest claim.

    ``export`` is the MT5 export directory, ``manifest`` the
    parsed ingest manifest dict. ``identity`` is the raw
    terminal/account/symbol/point claim and ``identity_key``
    the identity key (env GS_TERMINAL_IDENTITY_KEY when None):
    the manifest's bound identity block is re-derived from
    them, never trusted alone -- without them verification
    blocks as export_identity_unverified and never fits.
    Never raises for a defective bundle or forged manifest --
    defects are named blockers in the returned report. Raises
    only when the bundle directory itself cannot be listed.
    """
    if type(manifest) is not dict:
        raise ValueError("verify_export_bundle: manifest not a dict")
    export = Path(export)
    if export.is_symlink() or any(
            a.is_symlink() for a in export.absolute().parents) \
            or not export.is_dir():
        raise ValueError("export is not a directory")
    if now is None:
        now = pd.Timestamp.now(tz="UTC")
    else:
        if isinstance(now, (bool, int, float, str)):
            raise ValueError("verify_export_bundle: now invalid")
        now = pd.Timestamp(now)
        if pd.isna(now) or now.tz is None:
            raise ValueError(
                "verify_export_bundle: now must be timezone-aware")
        now = now.tz_convert("UTC")

    blockers = []
    bundle, frames, ignored_tfs = {}, {}, []
    matched_names = set()
    for tf in (*MTF_TFS, *EXTRA_TFS):
        matches = sorted(export.glob(f"mt5-{tf}-*.csv"))
        matched_names.update(p.name for p in matches)
        if tf in EXTRA_TFS:
            if matches:
                ignored_tfs.append(tf)
            continue
        if not matches:
            blockers.append(f"missing_export_file:{tf}")
            continue
        if len(matches) > 1:
            blockers.append(f"ambiguous_export_file:{tf}")
            continue
        path = matches[0]
        try:
            raw = _read_capped_no_follow(path, MAX_SOURCE_BYTES)
        except (OSError, ValueError) as exc:
            blockers.append(f"unreadable_export:{tf}:{exc}")
            continue
        bundle[tf] = {
            "timeframe": tf,
            "path": path.name,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
        }
        frame = _parse_export(tf, path.name, raw, blockers)
        if frame is not None:
            frames[tf] = frame
    unknown_files = sorted(
        p.name for p in export.glob("mt5-*.csv")
        if p.name not in matched_names)
    for name in unknown_files:
        blockers.append(f"unknown_export_file:{name}")

    audited_at = None
    raw_audited = manifest.get("audited_at")
    try:
        parsed = pd.Timestamp(raw_audited)
        if pd.isna(parsed) or parsed.tz is None:
            raise ValueError("naive")
        audited_at = parsed.tz_convert("UTC")
    except (TypeError, ValueError):
        blockers.append("manifest_audited_at_invalid")
    if audited_at is not None \
            and audited_at > now + pd.Timedelta(days=1):
        blockers.append("manifest_audited_in_future")
    audit_now = audited_at if audited_at is not None else now

    stats = {tf: _frame_stats(tf, frames[tf], audit_now, blockers)
             for tf in sorted(frames)}
    cross = _cross_tf_closes(frames)
    if cross["total_mismatches"]:
        blockers.append("cross_timeframe_close_mismatch")
    for pair in cross["pairs_without_common_closes"]:
        blockers.append(
            f"cross_timeframe_no_common_closes:{pair}")

    sources = [bundle[tf] for tf in MTF_TFS if tf in bundle]
    # Carried ingest readiness requires source re-derivation
    # from paths; the verifier independently read these exact
    # bundle files, so hand audit_frames their paths -- claimed
    # hashes alone never verify here either.
    source_paths = {tf: export / bundle[tf]["path"]
                    for tf in bundle}
    recomputed = current = None
    try:
        recomputed = audit_frames(
            frames, sources, now=audit_now,
            source_paths=source_paths, identity=identity,
            identity_key=identity_key,
            ignored_timeframes=ignored_tfs)
    except (ValueError, TypeError, KeyError) as exc:
        blockers.append(
            f"audit_recompute_failed:{type(exc).__name__}")
    if recomputed is not None and now != audit_now:
        try:
            current = audit_frames(
                frames, sources, now=now,
                source_paths=source_paths, identity=identity,
                identity_key=identity_key,
                ignored_timeframes=ignored_tfs)
        except (ValueError, TypeError, KeyError) as exc:
            blockers.append(
                f"audit_recompute_failed:{type(exc).__name__}")
    elif recomputed is not None:
        current = recomputed

    # Identity: the claimed sanitised block must re-derive
    # exactly from the raw identity + key supplied here. A
    # well-shaped block in a re-hashed manifest, or verification
    # without the raw identity/key, blocks by name.
    claimed_identity = manifest.get("export_identity")
    identity_blockers = verify_export_identity(
        claimed_identity, identity, identity_key)
    blockers.extend(identity_blockers)
    identity_bound = not identity_blockers \
        and export_identity_block_valid(claimed_identity) \
        and manifest.get("identity_bound") is True
    if not identity_bound and not identity_blockers:
        blockers.append("export_identity_not_bound")

    manifest_blockers, hash_valid = _manifest_blockers(
        manifest, bundle, stats, cross, recomputed, ignored_tfs)
    blockers.extend(manifest_blockers)

    readiness_blockers = list(current["blockers"]) \
        if current is not None else ["readiness_unrecomputable"]
    if current is not None and recomputed is not None \
            and recomputed["ready_for_remeasure"] \
            and not current["ready_for_remeasure"]:
        blockers.append("stale_at_verification")
    all_blockers = sorted(set(blockers) | set(readiness_blockers))
    fit = not all_blockers and current is not None \
        and current["ready_for_remeasure"] is True
    report = {
        "artifact": VERIFY_SCHEMA,
        "verified_at": str(now),
        "manifest_audited_at": str(audited_at)
        if audited_at is not None else None,
        "fresh_start": str(FRESH_START),
        "export_files": [bundle[tf] for tf in MTF_TFS
                         if tf in bundle],
        # Canonical hashes of the frames parsed from exactly
        # those hashed bytes; mint requires the evaluated
        # frames to match these per timeframe.
        "frame_sources": frame_sources(frames) or [],
        "ignored_timeframes": sorted(ignored_tfs),
        "unknown_export_files": unknown_files,
        "frames": stats,
        "cross_timeframe_closes": cross,
        "manifest_claims": {
            "artifact": _claim_echo(manifest.get("artifact")),
            "manifest_hash": _claim_echo(
                manifest.get("manifest_hash")),
            "manifest_hash_valid": hash_valid,
            "ready_for_remeasure_claimed": _claim_echo(
                manifest.get("ready_for_remeasure")),
            "potential_complete_blocks_claimed": _claim_echo(
                manifest.get("potential_complete_blocks")),
        },
        "recomputed": {
            "fresh_h1_rows": current["fresh_h1_rows"]
            if current else stats.get("H1", {}).get("fresh_rows", 0),
            "feature_rows": current["feature_rows"]
            if current else 0,
            "potential_complete_blocks":
                current["potential_complete_blocks"]
                if current else 0,
            "train_rows_before_first_block":
                current["train_rows_before_first_block"]
                if current else 0,
            "ready_at_audit": recomputed["ready_for_remeasure"]
            if recomputed else False,
            "ready_at_verification":
                current["ready_for_remeasure"] if current else False,
        },
        "export_identity": claimed_identity
        if export_identity_block_valid(claimed_identity)
        else empty_export_identity(),
        "identity_bound": bool(identity_bound),
        "verification_blockers": sorted(set(blockers)),
        "readiness_blockers": readiness_blockers,
        "blockers": all_blockers,
        "fit_for_remeasure": bool(fit and identity_bound),
        "live_allowed": False,
        "promotion_authorized": False,
        "gate": {
            "blocks_evaluated": 0,
            "metrics": None,
            "verdict": None,
        },
        "evidence_level": (
            "independent bundle-vs-manifest verification only; "
            "fit means fit to hand to remeasure, never a gate "
            "measurement and never a promotion"),
        "limits": [
            "Hashes bind the exact bytes parsed here; a file "
            "swapped after verification is a different bundle.",
            "Naive export timestamps block: broker-local time "
            "is never silently graded as UTC.",
            "Potential blocks are recomputed by the real MTF "
            "frame and plan_blocks rule; zero fresh rows means "
            "zero potential blocks and null gate metrics.",
            "A correctly re-hashed forgery still blocks when "
            "its claims diverge from the bundle bytes or claim "
            "live/promotion authority.",
            "Fit requires the bound export identity "
            "(terminal/account/symbol/point) to re-derive from "
            "the raw identity and identity key at verification; "
            "the manifest alone never verifies its identity, "
            "and identity binding is not capture proof.",
        ],
    }
    canonical = json.dumps(report, sort_keys=True, default=str,
                           allow_nan=False)
    report["verification_hash"] = hashlib.sha256(
        canonical.encode()).hexdigest()
    # Key-holder attestation + generation label: mint refuses
    # a report the identity key holder did not produce, and
    # refuses it under a rotated key.
    report["key_id"] = identity_key_id(identity_key)
    report["report_attestation_hmac"] = attest_export_report(
        report, identity_key)
    return report
