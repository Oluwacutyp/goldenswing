"""Manual run of the post-Dec-11 fresh-data pipeline.

The live runner evaluates automatically as fresh blocks
accumulate (mt5_runner._forecast_fresh_gate_cycle); this is
the same evaluation by hand against an MT5 export directory,
for the day new data lands. Design is predeclared in
goldenswing/forecast/fresh_pipeline.py — this script only
loads frames and prints the verdict. It promotes nothing:
live_allowed in the output is the verdict, and the runner's
persisted state is what the evidence vote reads.

Usage: python scripts/forecast_fresh_pipeline.py \
    --export DIR [--manifest PATH --identity IDENTITY.json] \
    [--out PATH]
   or: python scripts/forecast_fresh_pipeline.py \
    --check-provenance ARTIFACT.json

--export is required: there is no default export directory
(a stale hardcoded path silently measured an old export).
The required stack is M5/M15/H1/H4/D1; M30/H2 files are
ignored extras when present (never required, never
parsed), matching the fit-bundle runbook and export
verification. --out must be a new .json path outside the
export directory; it is written even when zero fresh blocks
evaluate (exit 3), so the inconclusive verdict is evidence,
not a missing file. The --out artifact carries the producer's full 33-key
provenance block verbatim only when the original payload
passes the exact key-set, payload-clean, verified-state
and attestation checks and binds to the minted token;
otherwise it carries the canonical zeroed
fixture_or_unverified block, so a fixture measurement can
never be read back as a verified one. The label is
consistency naming, not capture authenticity.
--check-provenance validates one persisted artifact
standalone (no export, no evaluation, no minting): current
33-key provenance verifies only with state + payload-clean
+ attestation under the signing key generation; legacy
17-key/partial labels refuse by name (re-run, never
relabel, no dual-accept -- a recomputing legacy attestation
does not upgrade the shape); honest fixture states
measurement-only. Exit codes: evaluation 0 = blocks
evaluated, 3 = zero fresh blocks (inconclusive), 2 =
cannot evaluate or a refused flag/path; check 0 =
verified current, 3 = not verified, 2 = unreadable/
unparseable. Promotes nothing.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.fresh_pipeline import (
    evaluate_frames,
    fresh_gate_live,
)



def _check_frame(df, name):
    """Corrupt/shuffled/future OHLCV is not a forecast sample:
    sorting hid shuffles, NaN/high<low flowed into features.
    Bool/string columns coerced under to_numeric (True->1.0,
    "4000"->4000) and duplicate columns hid a second claim
    on the same bar field (intel6c)."""
    import math as _math
    from datetime import datetime, timedelta, timezone
    # Exact export vocabulary only (intel7c): a respelled
    # duplicate ("Close", " close", zero-width) is a second
    # claim on a bar field, and an arbitrary extra column
    # is not an MT5 export field.
    _allowed = {"open", "high", "low", "close", "volume",
                "tick_volume", "real_volume", "spread"}
    import re as _re_name
    if type(name) is not str or not _re_name.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
        name = "frame"
    if type(df) is not pd.DataFrame or len(df) == 0 \
            or df.columns.duplicated().any() \
            or any(type(c) is not str or c not in _allowed
                   for c in df.columns) \
            or not isinstance(df.index, pd.DatetimeIndex) \
            or df.index.tz is None \
            or df.index.hasnans or df.index.has_duplicates:
        raise ValueError(f"{name}: corrupt/respelled frame shape")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{name}: timestamps not increasing")
    # Never mutate the caller's frame: df[col]=vals on a
    # slice is a silent no-op for the parent under
    # Copy-on-Write and a dtype rewrite without it (8a).
    df = df.copy()
    if len(df) and df.index[-1].to_pydatetime() > \
            datetime.now(timezone.utc) + timedelta(days=1):
        raise ValueError(f"{name}: future-stamped bars")
    for col in ("open", "high", "low", "close", "volume"):
        if col not in df.columns:
            raise ValueError(f"{name}: missing {col}")
        if df[col].dtype.kind not in "fiu":
            raise ValueError(f"{name}: corrupt {col}")
        vals = df[col].astype(float)
        if vals.isna().any() or not vals.map(_math.isfinite).all():
            raise ValueError(f"{name}: corrupt {col}")
        df[col] = vals
    for _extra in ("spread", "tick_volume", "real_volume"):
        if _extra not in df.columns:
            continue
        if df[_extra].dtype.kind not in "fiu":
            raise ValueError(f"{name}: corrupt {_extra}")
        _vals = df[_extra].astype(float)
        # Negative/infinite spread is fabricated friction;
        # NaN spread stays unknown (refused downstream).
        if (_vals < 0).any() or (_vals > 1e7).any() or _vals.map(
                lambda v: v == float("inf")).any():
            raise ValueError(f"{name}: corrupt {_extra}")
    # Foreign-scale / epsilon prices are not gold bars:
    # 1e11 or 1e-9 "close" graded a different instrument.
    if (df[["open", "high", "low", "close"]] < 0.01).any().any() \
            or (df[["open", "high", "low", "close"]]
                > 1e6).any().any() \
            or (df[["open", "high", "low", "close"]]
                <= 0).any().any() \
            or (df["volume"] < 0).any() \
            or (df["volume"] > 1e12).any() \
            or (df["high"] < df["low"]).any() \
            or (df["open"] > df["high"]).any() \
            or (df["open"] < df["low"]).any() \
            or (df["close"] > df["high"]).any() \
            or (df["close"] < df["low"]).any():
        raise ValueError(f"{name}: impossible OHLCV")
    return df

_TF_MINUTES = {"M5": 5, "M15": 15, "M30": 30, "H1": 60,
               "H2": 120, "H4": 240, "D1": 1440}


def _check_cadence(df, tf, name):
    """The export's median bar spacing must be its named
    timeframe (round8): a minute tape in the H1 file (or
    an H2 tape wearing H1) grades a different clock than
    the gate design states.  Median, so weekend/holiday
    gaps on an honest tape do not trip it."""
    if len(df) > 2 and tf in _TF_MINUTES:
        # Resolution-independent minutes: index.asi8 units
        # follow the index resolution (ns vs us in newer
        # pandas), so asi8/60e9 read M5 cadence as 0.005min.
        gaps = np.asarray(
            (df.index[1:] - df.index[:-1])
            / pd.Timedelta(minutes=1), dtype=float)
        median = float(np.median(gaps))
        expected = _TF_MINUTES[tf]
        # Dense-copy dressing (round9): a 31-minute H1 tape
        # and an alternating tape whose median dresses as
        # the named TF both grade a different clock.
        # 55-65min per H1 bar (round10): a 54/66-minute
        # tape dressed as H1 inside the old 10% tolerance.
        if not expected * 55 / 60 <= median \
                <= expected * 65 / 60 \
                or float(np.mean(
                    gaps < expected * 55 / 60)) > 0.02:
            raise ValueError(
                f"{name}: bar cadence {median:g}min is "
                f"not {tf}")
    return df


def _open_no_follow(path):
    """Descriptor-relative open refusing every symlink
    component (round11 ancestor-swap race)."""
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

MAX_EXPORT_BYTES = 512 * 1024 * 1024


def load_frames(export: Path) -> dict:
    frames, _sources = load_frames_with_sources(export)
    return frames


def load_frames_with_sources(export: Path):
    """Frames plus provenance hashed from the parsed bytes.

    Each export file is read once, streamed from the no-follow
    descriptor under a byte cap; the SHA-256 in the returned
    manifest is over exactly the bytes ``pd.read_csv`` parsed,
    so a file swapped or still being written by MT5 after the
    load cannot pair measured frames with another file's hash.
    """
    if type(export) is str:
        export = Path(export)
    if not (isinstance(export, Path)
            and type(export).__module__ == "pathlib") \
            or export.is_symlink() or any(
                a.is_symlink()
                for a in export.absolute().parents) \
            or not export.is_dir():
        raise ValueError("export is not a directory")
    frames = {}
    sources = []
    # Required stack M5/M15/H1/H4/D1 (MTF_TFS); M30/H2 are
    # ignored extras, exactly as verification treats them:
    # never required, never parsed. Requiring them broke the
    # runbook walkthrough (export the five) at ingest/
    # remeasure/pipeline, and parsing them let a corrupt
    # extra kill ingest while verify fit the same bundle.
    symbols = set()
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        matches = sorted(export.glob(f"mt5-{tf}-*.csv"))
        if not matches:
            raise ValueError(f"no mt5-{tf} export file")
        # Filename symbol is part of the claim: a currency-
        # pair segment that is not the gold pair, or mixed
        # gold symbols across timeframes, is not this stack
        # (EURUSD files measured as gold, identity erased).
        segment = matches[0].name[len(f"mt5-{tf}-"):-4]
        if re.fullmatch(r"[A-Z]{6}m?", segment):
            if segment not in ("XAUUSD", "XAUUSDm"):
                raise ValueError(
                    f"{matches[0].name}: filename symbol "
                    f"{segment} is not the gold pair")
            symbols.add(segment)
            if len(symbols) > 1:
                raise ValueError(
                    "mixed filename symbols across timeframes: "
                    + ",".join(sorted(symbols)))
        if len(matches) > 1:
            # Lexicographic-last silently measured whichever
            # export/backup sorted last — a stale window read
            # as the fresh one.
            raise ValueError(f"ambiguous {tf} export")
        import stat as _stat
        if matches[0].is_symlink() or any(
                a.is_symlink()
                for a in matches[0].absolute().parents) \
                or not _stat.S_ISREG(matches[0].lstat().st_mode) \
                or matches[0].lstat().st_nlink > 1:
            raise ValueError(f"{matches[0].name}: not a regular file")
        # Read the opened descriptor (TOCTOU, intel7c):
        # a path swapped after the link check cannot
        # redirect the measurement to another export.
        _fd = _open_no_follow(matches[0])
        try:
            import stat as _st2
            _fst = os.fstat(_fd)
            if not _st2.S_ISREG(_fst.st_mode) \
                    or _fst.st_nlink > 1:
                raise ValueError(
                    f"{matches[0].name}: not a regular file")
            _digest = hashlib.sha256()
            _raw = bytearray()
            with os.fdopen(os.dup(_fd), "rb") as _fh:
                while True:
                    _chunk = _fh.read(1024 * 1024)
                    if not _chunk:
                        break
                    _raw.extend(_chunk)
                    if len(_raw) > MAX_EXPORT_BYTES:
                        raise ValueError(
                            f"{matches[0].name}: export exceeds "
                            f"{MAX_EXPORT_BYTES} bytes")
                    _digest.update(_chunk)
            df = pd.read_csv(io.BytesIO(bytes(_raw)))
        finally:
            os.close(_fd)
        _norm = ["".join(c for c in col if c.isalnum()).casefold()
                 if type(col) is str else ""
                 for col in df.columns]
        if len(set(_norm)) != len(_norm) or any(
                type(col) is str and col.strip() != col
                for col in df.columns):
            raise ValueError(
                f"{matches[0].name}: respelled/corrupt columns")
        if "time" not in df.columns \
                or df.columns.duplicated().any() \
                or any(type(c) is not str or "." in c
                       for c in df.columns) \
                or df["time"].dtype.kind in "fiu" \
                or df["time"].astype(str).str.fullmatch(
                    r"[+-]?\d+(\.\d+)?").all():
            raise ValueError(
                f"{matches[0].name}: no timestamp column")
        if not df["time"].astype(str).str.contains(
                r"(?:Z|[+-]\d{2}:?\d{2})$").all():
            # Naive broker-local stamps were silently assumed
            # UTC: ingest readied a tape verify then blocked.
            raise ValueError(
                f"{matches[0].name}: naive timestamps "
                "(timezone offset required)")
        df["time"] = pd.to_datetime(df["time"], utc=True,
                                    errors="coerce")
        if df.empty or df["time"].isna().any():
            raise ValueError(f"{matches[0].name}: empty/NaT bars")
        if df["time"].duplicated().any():
            raise ValueError(
                f"{matches[0].name}: duplicate timestamps")
        df = df.set_index("time")
        df.index = pd.DatetimeIndex(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames[tf] = _check_cadence(
            _check_frame(df, matches[0].name), tf, matches[0].name)
        sources.append({
            "timeframe": tf,
            "path": f"export:{tf}",
            "sha256": _digest.hexdigest(),
            "bytes": len(_raw),
        })
    return frames, sources


_JSON_STR_VOCAB = {
    "status": {"live", "blocked"},
    "live_variant": {"expanding_all", "trend_matched",
                     "vol_matched", "trend_vol_matched"},
    "verdict": {"PASS", "FAIL"},
    "label": {"A_gate_window", "B_fresh", "B_expanding"},
    "blockers": {"out_of_sample", "calibration", "friction",
                 "stability"},
}


_JSON_RATE_KEYS = {
    "auc_up", "auc_dn", "auc", "pooled_auc", "ece", "ece_up",
    "ece_dn", "hit_rate", "base_up", "base_dn", "refused_ratio"}
_JSON_COUNT_KEYS = {
    "n", "n_scored", "abstained", "fit_failures", "fired",
    "fired_up", "fired_dn", "refused", "n_signals", "n_refused",
    "n_holdout", "blocks_evaluated", "block_bars",
    "fresh_rows_graded", "horizon"}


def _fresh_gate_live_safe(obj) -> bool:
    try:
        return fresh_gate_live(obj)
    except Exception:  # noqa: BLE001 - crafted counts
        return False


def _json_safe(obj, _seen=None, _depth=0, _key=None):
    """JSON-safe copy: non-finite floats become None, numpy
    scalars become plain, cycles/depth bombs become None
    instead of a RecursionError at write time."""
    if _depth == 0:
        out = _json_safe(obj, _seen, 1, _key)
        # A fresh PASS manifest must be a payload the deep
        # gate itself trusts (round11).
        if type(out) is dict \
                and out.get("live_allowed") is True \
                and ("variants" in out
                     or "live_variant" in out) \
                and not _fresh_gate_live_safe(obj):
            out["live_allowed"] = False
            if "status" in out:
                out["status"] = "blocked"
        return _downgrade_contradictions(out)
    if _depth > 50:
        return None
    if type(obj) is bool:
        # live_allowed is the only bool claim; a bool under a
        # count key is dressing, not a count (scripts9a).
        return obj if _key in (None, "live_allowed") else None
    if type(obj) is int or (isinstance(obj, np.integer)
                            and type(obj).__module__ == "numpy"):
        v = int(obj)
        if abs(v) > 10 ** 15 or _key == "live_allowed":
            return None
        # 1 under live_allowed / -5 under n / 999 under
        # hit_rate read as verdicts they never were.
        if _key in _JSON_RATE_KEYS:
            return float(v) if 0 <= v <= 1 else None
        if _key in _JSON_COUNT_KEYS:
            return v if v >= 0 else None
        return v
    if type(obj) is float or (isinstance(obj, np.floating)
                              and type(obj).__module__ == "numpy"):
        v = float(obj)
        if not math.isfinite(v) or _key == "live_allowed":
            return None
        if _key in _JSON_RATE_KEYS:
            return v if 0.0 <= v <= 1.0 else None
        if _key in _JSON_COUNT_KEYS:
            # A float count (168.5 rows) was typed, not
            # counted (round9).
            return None
        return v
    if type(obj) is dict:
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        # Known report keys only (intel6c): an arbitrary
        # key string (a token) never reaches the file.
        _KEYS = {
            "fresh_start", "block_bars", "blocks_evaluated",
            "fresh_rows_graded", "variants", "live_variant",
            "live_allowed", "status", "expanding_all",
            "trend_matched", "vol_matched", "trend_vol_matched",
            "n_scored", "abstained", "fit_failures", "auc_up",
            "auc_dn", "ece_up", "ece_dn", "fired", "hit_rate",
            "base_up", "base_dn", "verdict", "blockers", "gates",
            "gate_set_version", "system", "detail", "measured",
            "out_of_sample", "calibration", "friction",
            "stability", "n_holdout", "horizon", "n", "ece",
            "n_signals", "n_refused", "refused_ratio", "chunks",
            "pooled_auc", "auc", "label", "fired_up", "fired_dn",
            "refused", "A_gate_window", "B_fresh", "B_expanding"}
        out = {k: _json_safe(v, _seen, _depth + 1, k)
               for k, v in obj.items()
               if type(k) is str and k in _KEYS}
        _seen.discard(id(obj))
        return out
    if type(obj) in (list, tuple):
        # Type-dress (round9): [True] under live_allowed /
        # ["live"] under status is not the stated scalar.
        if _key is not None and _key not in (
                "blockers", "chunks", "variants", "gates"):
            return None
        _seen = set() if _seen is None else _seen
        if id(obj) in _seen:
            return None
        _seen.add(id(obj))
        out = [_json_safe(v, _seen, _depth + 1, _key)
               for v in obj]
        _seen.discard(id(obj))
        return out
    if type(obj) is str:
        # Closed vocabulary per key (intel7c): a secret
        # under a known key ("detail", "status", ...) is
        # not a verdict string and never reaches the file.
        if _key in _JSON_STR_VOCAB:
            return obj if obj in _JSON_STR_VOCAB[_key] else None
        # Closed vocabularies (round8): a lowercase token
        # shaped like a system/version/fresh_start string
        # is still a token — only the producer's exact
        # identity strings reach the file.
        if _key == "fresh_start":
            return obj if obj in (
                "2026-12-12", "2026-12-12 00:00:00",
                "2026-12-12 00:00:00+00:00",
                "2026-12-12T00:00:00+00:00") else None
        if _key == "system":
            return obj if obj in (
                "forecast-A_gate_window", "forecast-B_fresh",
                "forecast-B_expanding",
                "forecast-fresh-expanding_all",
                "forecast-fresh-trend_matched",
                "forecast-fresh-vol_matched",
                "forecast-fresh-trend_vol_matched") else None
        if _key == "gate_set_version":
            return obj if obj == "p5-gates-v1" else None
        return None
    return None


_PROVENANCE_KINDS = {"mt5_live", "mt5_export_verified"}
_ROOT_KEYS = {
    "fresh_start", "block_bars", "blocks_evaluated",
    "fresh_rows_graded", "variants", "live_variant",
    "live_allowed", "status", "provenance",
    "evidence_level", "friction_spread_source"}
_PROVENANCE_KEYS = {
    "verified", "kind", "label", "source_count",
    "sources_sha256", "frame_sources_sha256",
    "cap_timestamp", "evaluated_frame_sources_sha256",
    "evaluated_rows", "evaluated_last_bar_close",
    "evaluated_first_bar_open", "key_id",
    "manifest_hash", "verification_hash", "bundle_hash",
    "captured_at", "demo_scope", "demo_bundle_hash",
    "demo_captured_at", "demo_key_id", "demo_gap_seconds",
    "demo_max_gap_seconds",
    "demo_identity_change_declared",
    "account_environment",
    "symbol_name", "symbol_digits", "symbol_point",
    "terminal_build", "identity_binding_version",
    "demo_identity_binding_version",
    "capture_authenticity_proven", "claim_scope",
    "attestation_hmac"}


def _unverified_provenance():
    """Canonical zeroed 33-key fixture/unverified block."""
    return {
        "verified": False,
        "kind": "fixture_or_unverified",
        "label": "fixture_or_unverified",
        "source_count": 0,
        "sources_sha256": [],
        "frame_sources_sha256": [],
        "cap_timestamp": None,
        "evaluated_frame_sources_sha256": [],
        "evaluated_rows": [],
        "evaluated_last_bar_close": [],
        "evaluated_first_bar_open": [],
        "key_id": None,
        "manifest_hash": None,
        "verification_hash": None,
        "bundle_hash": None,
        "captured_at": None,
        "demo_scope": None,
        "demo_bundle_hash": None,
        "demo_captured_at": None,
        "demo_key_id": None,
        "demo_gap_seconds": None,
        "demo_max_gap_seconds": None,
        "demo_identity_change_declared": [],
        "account_environment": None,
        "symbol_name": None, "symbol_digits": None,
        "symbol_point": None, "terminal_build": None,
        "identity_binding_version": None,
        "demo_identity_binding_version": None,
        "capture_authenticity_proven": False,
        "claim_scope":
            "consistency_only_not_capture_authenticity",
        "attestation_hmac": None,
    }


def _provenance_label(provenance=None):
    """A label alone never verifies: without the signed
    payload there is nothing to attest, so this is always
    the canonical zeroed block. Verified provenance reaches
    the artifact only through _artifact_payload."""
    return _unverified_provenance()


def _token_binds(provenance, prov) -> bool:
    """The payload's provenance is the minted token's, not a
    transplanted block beside a different (or no) token."""
    from goldenswing.forecast.provenance import ProvenanceToken
    if type(provenance) is not ProvenanceToken \
            or provenance.kind not in _PROVENANCE_KINDS:
        return False
    state = provenance.state()
    return all(prov.get(key) == state.get(key) for key in (
        "verified", "kind", "label", "source_count",
        "sources_sha256", "frame_sources_sha256", "key_id",
        "manifest_hash", "verification_hash", "bundle_hash",
        "captured_at", "demo_scope", "demo_bundle_hash",
        "demo_captured_at", "demo_key_id",
        "demo_gap_seconds", "demo_max_gap_seconds",
        "demo_identity_change_declared",
        "account_environment",
        "symbol_name", "symbol_digits", "symbol_point",
        "terminal_build", "identity_binding_version",
        "demo_identity_binding_version",
        "capture_authenticity_proven", "claim_scope"))


_VARIANT_NAMES = ("expanding_all", "trend_matched",
                  "vol_matched", "trend_vol_matched")
_ENTRY_REQUIRED = {
    "n_scored", "abstained", "fit_failures", "auc_up",
    "auc_dn", "ece_up", "fired", "hit_rate", "verdict"}
_ENTRY_OPTIONAL = {"ece_dn", "base_up", "base_dn"}
_VERDICT_KEYS = {"live_allowed", "status", "blockers",
                 "gates", "gate_set_version", "system"}
_GATE_NAMES = ("out_of_sample", "calibration", "friction",
               "stability")
_MEASURED = {
    "out_of_sample": ({"n_holdout", "auc_up", "auc_dn",
                       "horizon"}, {"auc"}),
    "calibration": ({"n", "ece"}, {"ece_dn"}),
    "friction": ({"n_signals", "n_refused",
                  "refused_ratio", "hit_rate",
                  "spread_source", "n_tick_median",
                  "n_bar_spread"}, set()),
    "stability": ({"chunks", "pooled_auc"},
                  {"pooled_auc_up", "pooled_auc_dn"}),
}


def _producer_consistent(result, evaluated) -> bool:
    """Exact producer shape at every level + cross-field
    consistency apart from freshness. _payload_clean admits
    honest-scalar extras (note/session) nested, value
    unchecked: a re-signed secret there rode verbatim.
    Exact key-sets everywhere, impossible counts/metrics
    zero instead of being re-signed into attested form.
    A key holder can still fabricate a consistent payload:
    that is signer trust, named, not capture proof."""
    from goldenswing.forecast.fresh_pipeline import (
        BLOCK_BARS, FRESH_START, HORIZON, _entry_possible,
        _spread_source_consistent)
    if not _spread_source_consistent(
            result.get("friction_spread_source"),
            result.get("provenance")):
        return False
    if result.get("fresh_start") != str(FRESH_START) \
            or type(result.get("block_bars")) is not int \
            or result["block_bars"] != BLOCK_BARS:
        return False
    blocks = result.get("blocks_evaluated")
    graded = result.get("fresh_rows_graded")
    if type(blocks) is not int or type(graded) is not int \
            or blocks < 0 or graded != blocks * BLOCK_BARS:
        return False
    max_blocks = int(
        (pd.Timestamp.now(tz="UTC") - FRESH_START)
        / pd.Timedelta(hours=BLOCK_BARS)) + 1
    if blocks > max(1, max_blocks):
        return False
    live = result.get("live_allowed")
    variant = result.get("live_variant")
    if type(live) is not bool:
        return False
    if live:
        if result.get("status") != "live" \
                or variant not in _VARIANT_NAMES:
            return False
    elif result.get("status") != "blocked" \
            or variant is not None:
        return False
    prov = result["provenance"]
    # Cap binds to this run: a same-token signed payload
    # replayed later is not this measurement.
    cap_raw = prov.get("cap_timestamp")
    if type(cap_raw) is not str:
        return False
    cap = pd.Timestamp(cap_raw)
    now = pd.Timestamp.now(tz="UTC")
    if cap > now + pd.Timedelta(seconds=60) \
            or cap < now - pd.Timedelta(hours=2):
        return False
    if evaluated is not None:
        if type(evaluated) is not dict or any(
                prov.get(key) != evaluated.get(key)
                for key in (
                    "cap_timestamp",
                    "evaluated_frame_sources_sha256",
                    "evaluated_rows",
                    "evaluated_last_bar_close",
                    "evaluated_first_bar_open")):
            return False
    variants = result.get("variants")
    if type(variants) is not dict \
            or set(variants) != set(_VARIANT_NAMES):
        return False
    first_live = None
    for name in _VARIANT_NAMES:
        entry = variants[name]
        if type(entry) is not dict \
                or not _ENTRY_REQUIRED <= set(entry) \
                or set(entry) - _ENTRY_REQUIRED \
                - _ENTRY_OPTIONAL \
                or not _entry_possible(entry, graded):
            return False
        verdict = entry["verdict"]
        if type(verdict) is not dict \
                or set(verdict) != _VERDICT_KEYS \
                or type(verdict.get("live_allowed")) is not bool \
                or verdict.get("gate_set_version") != \
                "p5-gates-v1" \
                or verdict.get("system") != \
                f"forecast-fresh-{name}":
            return False
        gates = verdict.get("gates")
        if type(gates) is not dict \
                or set(gates) != set(_GATE_NAMES):
            return False
        blockers = []
        for gate_name in _GATE_NAMES:
            gate = gates[gate_name]
            if type(gate) is not dict or set(gate) != {
                    "verdict", "detail", "measured"} \
                    or gate.get("verdict") not in (
                        "PASS", "FAIL"):
                return False
            measured = gate.get("measured")
            required, optional = _MEASURED[gate_name]
            if type(measured) is not dict \
                    or not required <= set(measured) \
                    or set(measured) - required - optional:
                return False
            if gate["verdict"] != "PASS":
                blockers.append(gate_name)
        if verdict.get("blockers") != blockers:
            return False
        nested_live = verdict["live_allowed"]
        if nested_live != (not blockers) or verdict.get(
                "status") != ("live" if nested_live
                              else "blocked"):
            return False
        if nested_live and first_live is None:
            first_live = name
        # Measured counts/metrics are the entry's own.
        oos = gates["out_of_sample"]["measured"]
        cal = gates["calibration"]["measured"]
        fric = gates["friction"]["measured"]
        stab = gates["stability"]["measured"]
        chunks = stab.get("chunks")
        if oos.get("n_holdout") != entry["n_scored"] \
                or oos.get("horizon") != HORIZON \
                or oos.get("auc_up") != entry["auc_up"] \
                or oos.get("auc_dn") != entry["auc_dn"] \
                or cal.get("n") != entry["n_scored"] \
                or cal.get("ece") != entry["ece_up"] \
                or ("ece_dn" in cal and cal["ece_dn"] !=
                    entry.get("ece_dn")) \
                or fric.get("n_signals") != entry["fired"] \
                or fric.get("hit_rate") != entry["hit_rate"] \
                or type(fric.get("n_refused")) is not int \
                or not 0 <= fric["n_refused"] \
                <= entry["fired"] \
                or type(chunks) is not list \
                or len(chunks) not in (0, 3) \
                or any(type(c) is not dict
                       or set(c) != {"n", "auc"}
                       or type(c.get("n")) is not int
                       or c["n"] < 0 for c in chunks) \
                or sum(c["n"] for c in chunks) not in (
                    0, entry["n_scored"]):
            return False
    if live and first_live != variant:
        return False
    return True



def _verified_payload(result, provenance,
                      evaluated=None):
    """Verbatim copy of the signed producer payload, or None.

    Full 33-key provenance is emitted only when the original
    payload passes every check the consumer gate applies:
    exact root/provenance key-sets, _payload_clean,
    _provenance_verified_state and verify_payload_attestation
    (absent/rotated identity key therefore zeroes), and the
    block binds to the token minted in main. The copy is
    never sanitised: _json_safe alters signed fields and
    would orphan the attestation it sits beside.
    """
    if type(result) is not dict \
            or set(result) != _ROOT_KEYS \
            or result.get("evidence_level") != \
            "verified_provenance":
        return None
    prov = result.get("provenance")
    if type(prov) is not dict \
            or set(prov) != _PROVENANCE_KEYS \
            or not _token_binds(provenance, prov):
        return None
    from goldenswing.forecast.fresh_pipeline import (
        _payload_clean, _provenance_verified_state)
    from goldenswing.forecast.provenance import (
        verify_payload_attestation)
    try:
        # Bounded before cleaning: a 10**400 count crashed
        # _payload_clean instead of zeroing.
        if len(json.dumps(result, default=str)) > 1_000_000 \
                or not _producer_consistent(
                    result, evaluated) \
                or not _provenance_verified_state(prov) \
                or not _payload_clean(result) \
                or not verify_payload_attestation(result):
            return None
    except Exception:  # noqa: BLE001 - fail closed
        return None
    try:
        payload = json.loads(json.dumps(
            result, allow_nan=False))
    except (TypeError, ValueError):
        return None
    # The written copy itself must still attest: a value the
    # JSON round-trip respelled is not the signed payload.
    if payload != result \
            or not verify_payload_attestation(payload):
        return None
    return payload


def _artifact_payload(result, provenance,
                      evaluated=None):
    """The --out payload: signed producer payload verbatim
    on the verified path, sanitised + zeroed otherwise.

    The live triple stands only when the original payload
    is verified AND fresh_gate_live(original); a verified
    payload claiming live that the deep gate refuses is
    downgraded and re-signed under the same identity key
    (the attestation then covers the downgraded artifact,
    never a live claim the gate rejected). A verified
    blocked payload (zero blocks included) is copied
    untouched. Unverified artifacts state live_allowed
    false at every level, variant verdicts included.
    """
    payload = _verified_payload(
        result, provenance, evaluated)
    if payload is not None:
        nested_live = any(
            entry["verdict"]["live_allowed"]
            for entry in payload["variants"].values())
        if not _fresh_gate_live_safe(result) and (
                payload.get("live_allowed") is True
                or payload.get("status") == "live"
                or payload.get("live_variant") is not None
                or nested_live):
            payload["live_allowed"] = False
            payload["live_variant"] = None
            payload["status"] = "blocked"
            # Nested verdicts too: root-blocked/nested-live
            # is the honest stale-tape shape, and a consumer
            # reading variants.*.verdict got a live PASS.
            for entry in payload["variants"].values():
                verdict = entry["verdict"]
                if verdict["live_allowed"]:
                    verdict["live_allowed"] = False
                    verdict["status"] = "blocked"
            from goldenswing.forecast.provenance import (
                sign_payload)
            attestation = sign_payload(payload)
            if attestation is None:
                # Cannot attest the downgrade: zero rather
                # than ship a verified block whose
                # attestation no longer covers the payload.
                payload = None
            else:
                payload["provenance"] = {
                    **payload["provenance"],
                    "attestation_hmac": attestation}
        if payload is not None:
            return payload
    payload = _json_safe(result)
    if type(payload) is not dict:
        payload = {}
    # Canonical blocked skeleton: shallow/crafted input
    # still writes every root key, stated blocked.
    payload.setdefault("fresh_start",
                       "2026-12-12 00:00:00+00:00")
    payload.setdefault("block_bars", 168)
    payload.setdefault("blocks_evaluated", 0)
    payload.setdefault("fresh_rows_graded", 0)
    if type(payload.get("variants")) is not dict:
        payload["variants"] = {}
    payload["provenance"] = _unverified_provenance()
    # Zeroed provenance cannot keep a bound-point source
    # claim: pricing basis downgrades with the label.
    if payload.get("friction_spread_source") not in (
            "h1_bar_spread_points_x_fixture_default_point",
            "h1_bar_spread_absent_refused_at_friction_gate",
            "caller_supplied_price_spread_unverified"):
        payload["friction_spread_source"] = \
            "caller_supplied_price_spread_unverified"
    payload["evidence_level"] = (
        "fixture_or_unverified: measurement only, "
        "live blocked")
    payload["live_allowed"] = False
    payload["live_variant"] = None
    payload["status"] = "blocked"
    variants = payload.get("variants")
    if type(variants) is dict:
        for entry in variants.values():
            verdict = entry.get("verdict") \
                if type(entry) is dict else None
            if type(verdict) is dict:
                verdict["live_allowed"] = False
                if "status" in verdict:
                    verdict["status"] = "blocked"
    return payload


def _out_refused(out: Path, export: Path, extra=()) -> bool:
    """True when --out would overwrite an input CSV (or a
    manifest/identity input) — directly, via symlink, or via
    a hardlink alias whose resolved path looks innocent."""
    if out.is_dir() or out.is_symlink() \
            or any(a.is_symlink() for a in out.absolute().parents) \
            or (out.exists() and not out.is_file()):
        return True
    inputs = (list(export.glob("mt5-*.csv"))
              if export.is_dir() else []) \
        + [Path(e) for e in extra if e is not None]
    if out.resolve() in {p.resolve() for p in inputs}:
        return True
    if out.exists():
        if out.stat().st_nlink > 1:
            return True
        return any(p.exists() and os.path.samefile(out, p)
                   for p in inputs)
    return False





def _downgrade_contradictions(obj):
    """A manifest never states a live PASS its own fields
    contradict (round11): live_allowed beside status=blocked,
    blockers, a non-PASS gate, or entry metrics below the
    gate floors is downgraded in the written file."""
    if type(obj) is dict:
        for value in obj.values():
            _downgrade_contradictions(value)
        if obj.get("live_allowed") is True:
            blockers = obj.get("blockers")
            gates = obj.get("gates")
            bad = (
                ("status" in obj and obj.get("status") != "live")
                or (type(blockers) is list and bool(blockers))
                or (type(gates) is dict and bool(gates) and any(
                    type(g) is not dict
                    or g.get("verdict") != "PASS"
                    for g in gates.values())))
            if bad:
                obj["live_allowed"] = False
                if "status" in obj:
                    obj["status"] = "blocked"
        verdict = obj.get("verdict")
        if type(verdict) is dict \
                and verdict.get("live_allowed") is True:
            auc_up, auc_dn = obj.get("auc_up"), obj.get("auc_dn")
            ece_up, hit = obj.get("ece_up"), obj.get("hit_rate")
            if (type(auc_up) in (int, float) and auc_up < 0.55) \
                    or (type(auc_dn) in (int, float)
                        and auc_dn < 0.55) \
                    or (type(ece_up) in (int, float)
                        and ece_up > 0.10) \
                    or (type(hit) in (int, float)
                        and hit <= 0.50):
                verdict["live_allowed"] = False
                if "status" in verdict:
                    verdict["status"] = "blocked"
        variants = obj.get("variants")
        live_variant = obj.get("live_variant")
        if obj.get("live_allowed") is True \
                and type(variants) is dict \
                and type(live_variant) is str:
            entry = variants.get(live_variant)
            entry_verdict = entry.get("verdict") \
                if type(entry) is dict else None
            if type(entry_verdict) is not dict \
                    or entry_verdict.get("live_allowed") is not True:
                obj["live_allowed"] = False
                if "status" in obj:
                    obj["status"] = "blocked"
    elif type(obj) is list:
        for value in obj:
            _downgrade_contradictions(value)
    return obj

class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate flag in an EXPLICIT argv (forecast6c/b46b):
    ``main([...])`` returns 2, the validate/train contract,
    instead of argparse raising out of a library call.
    ``argv=None`` is the CLI path: it falls through to
    ``_OnceAction``, whose parser.error SystemExit(2) is the
    pinned CLI refusal (scripts7a)."""
    if argv is None:
        return False
    argv = list(argv)
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        if not isinstance(tok, str):
            continue
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _parse_args(parser, argv):
    """(args, exit_code): refusals raise the pinned
    SystemExit(2) without echoing the offending token
    (round9 — argparse printed an encoded/secret flag to
    stderr verbatim)."""
    # CLI path too (round10): argv=None let argparse echo
    # a secret-shaped flag to stderr verbatim.
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        # --help swallowed junk exit 0 (hostile4, mirrors
        # fresh ingest/remeasure): help is a sole door.
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(
                None if argv is None else list(argv)), None
    except SystemExit as exc:
        if exc.code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        raise SystemExit(int(exc.code or 0)) from None


def _check_provenance_file(path: Path) -> int:
    """Standalone legacy/current provenance validator door.

    Reads one persisted artifact JSON and prints the closed
    check_provenance_artifact verdict; evaluates nothing,
    mints nothing, writes nothing. Duplicate JSON keys and
    NaN/Infinity constants refuse as unparseable-as-stated
    (a second stated value beside the judged one is the
    respelled-twin forgery in file form), as do symlinked,
    oversize (>1MB, the producer bound) or non-UTF-8 files.
    Exit 0 = current 33-key provenance verified under the
    signing key generation; 3 = not verified (legacy
    17-key/partial, fixture, attestation absent/rotated/
    mismatched, live claim the gate refuses); 2 = usage /
    unreadable / unparseable. The verdict JSON carries no
    artifact strings beyond closed vocabularies.
    """
    if str(path).strip() in ("", "-", ".") \
            or "-" in path.parts \
            or path.suffix.lower() != ".json" \
            or path.is_symlink() \
            or any(a.is_symlink()
                   for a in path.absolute().parents) \
            or not path.is_file():
        print("--check-provenance is not a readable "
              ".json file", file=sys.stderr)
        return 2
    try:
        if path.stat().st_size > 1_000_000:
            print("--check-provenance file exceeds the "
                  "1MB producer bound", file=sys.stderr)
            return 2
        raw = path.read_bytes()
    except OSError:
        print("--check-provenance is not readable",
              file=sys.stderr)
        return 2
    if len(raw) > 1_000_000:
        print("--check-provenance file exceeds the "
              "1MB producer bound", file=sys.stderr)
        return 2

    def _no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("duplicate key")
            obj[k] = v
        return obj

    def _no_constant(name):
        raise ValueError("non-finite constant")

    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer too large")
        return int(token)

    try:
        payload = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_dupes,
            parse_constant=_no_constant,
            parse_float=_bounded_float,
            parse_int=_bounded_int)
    except (UnicodeDecodeError, ValueError,
            RecursionError, MemoryError):
        print("--check-provenance file is not strict "
              "JSON (duplicate keys and non-finite "
              "constants refuse)", file=sys.stderr)
        return 2
    # Lone surrogates (\\ud800 escapes) parse in Python but
    # are not JSON text any other consumer reads the same;
    # refuse rather than judge a respelled twin.
    stack = [payload]
    seen = 0
    while stack:
        seen += 1
        if seen > 100_000:
            print("--check-provenance file is not strict "
                  "JSON (node bound)", file=sys.stderr)
            return 2
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(c) <= 0xDFFF
                   for c in node):
                print("--check-provenance file is not "
                      "strict JSON (lone surrogate)",
                      file=sys.stderr)
                return 2
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    from goldenswing.forecast.fresh_pipeline import (
        check_provenance_artifact)
    verdict = check_provenance_artifact(payload)
    # Bind the verdict to the exact bytes judged.
    verdict = {**verdict, "artifact_sha256":
               hashlib.sha256(raw).hexdigest()}
    print(json.dumps(verdict, sort_keys=True))
    return 0 if verdict["verified"] else 3


def main(argv: list[str] | None = None) -> int:
    # Exact argv snapshot (round11): a lying list subclass
    # answered the duplicate check with one argv and the
    # parser with another; bytes/str argv crashed/char-split.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    if _duplicate_flag(argv, ('--export', '--out', '--manifest',
                              '--identity',
                              '--check-provenance')):
        print('duplicate flag — refusing', file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check-provenance", action=_OnceAction,
                    type=Path, default=None,
                    help="validate one persisted artifact "
                         "JSON standalone (legacy 17-key "
                         "refuses, never relabels); "
                         "mutually exclusive with "
                         "--export/--manifest/--identity/"
                         "--out; exit 0 verified current, "
                         "3 not verified, 2 unreadable")
    ap.add_argument("--export", action=_OnceAction, type=Path,
                    default=None,
                    help="MT5 export dir (required; no default)")
    ap.add_argument("--out", action=_OnceAction, type=Path, default=None)
    ap.add_argument("--manifest", action=_OnceAction, type=Path,
                    default=None,
                    help="ingest manifest; only a fit "
                         "export_verify bundle mints provenance")
    ap.add_argument("--identity", action=_OnceAction, type=Path,
                    default=None,
                    help="private JSON raw export identity; "
                         "required with --manifest for fit")
    args, _code = _parse_args(ap, argv)
    if args is None:
        return _code if _code else 2
    if args.check_provenance is not None:
        if args.export is not None or args.out is not None \
                or args.manifest is not None \
                or args.identity is not None:
            print("--check-provenance is standalone; "
                  "do not combine it with --export/"
                  "--manifest/--identity/--out",
                  file=sys.stderr)
            return 2
        return _check_provenance_file(args.check_provenance)
    if args.export is None:
        print("--export is required (no default export "
              "directory)", file=sys.stderr)
        return 2
    if str(args.export).strip() in ("", "-", ".") \
            or "-" in args.export.parts or (
            args.out is not None and (
                str(args.out).strip() in ("", "-", ".")
                or "-" in args.out.parts)):
        # --export '' spelled Path('.'): the cwd silently
        # became the export dir (scripts8a).
        print("--export/--out must not be blank or '-'",
              file=sys.stderr)
        return 2
    if args.export.is_symlink() or any(
            a.is_symlink() for a in args.export.absolute().parents) \
            or not args.export.is_dir():
        print("--export is not a directory",
              file=sys.stderr)
        return 2
    if args.out is not None and (
            args.out.suffix.lower() != ".json"
            or not args.out.stem
            or ".git" in args.out.parts
            or os.path.lexists(args.out)):
        # Allowlist like ingest/remeasure: the old suffix
        # denylist let --out overwrite README.md/ci.yml and
        # existing evidence. A fresh report names a new path.
        print("--out must be a new .json path that does not "
              "already exist", file=sys.stderr)
        return 2
    for _label, _path in (("--identity", args.identity),
                          ("--manifest", args.manifest),
                          ("--out", args.out)):
        if _path is not None and (
                _path.resolve() == args.export.resolve()
                or args.export.resolve()
                in _path.resolve().parents):
            print(f"{_label} must not be inside the export "
                  "directory", file=sys.stderr)
            return 2
    if args.identity is not None and args.manifest is None:
        print("--identity requires --manifest", file=sys.stderr)
        return 2
    if args.out is not None and _out_refused(
            args.out, args.export,
            extra=(args.manifest, args.identity)):
        print("--out must not overwrite an input CSV "
              "(or be a symlink/hardlink alias)",
              file=sys.stderr)
        return 2
    try:
        # Cap at bars closed by now: future-dated export bars
        # must not mint fresh labels (intel6c).
        frames, loaded = load_frames_with_sources(args.export)
        provenance = None
        if args.manifest is not None:
            from goldenswing.forecast.export_verify import (
                load_manifest, verify_export_bundle)
            from goldenswing.forecast.ingest import (
                load_export_identity)
            from goldenswing.forecast.provenance import (
                mint_export_provenance)
            identity = load_export_identity(args.identity) \
                if args.identity is not None else None
            report = verify_export_bundle(
                args.export, load_manifest(args.manifest),
                identity=identity)
            provenance = mint_export_provenance(report, frames)
            if provenance is not None:
                mtf = ("M5", "M15", "H1", "H4", "D1")
                loaded_by_tf = {
                    e["timeframe"]: e["sha256"] for e in loaded
                    if e["timeframe"] in mtf}
                token_by_tf = {
                    s["timeframe"]: s["sha256"]
                    for s in provenance.sources}
                if loaded_by_tf != token_by_tf:
                    provenance = None
                    print("loaded export hashes do not match "
                          "verified bundle; provenance refused",
                          file=sys.stderr)
            else:
                print("export not fit_for_remeasure: "
                      + ",".join(report["blockers"]),
                      file=sys.stderr)
        result = evaluate_frames(
            frames, now=pd.Timestamp.now(tz="UTC"),
            provenance=provenance)
    except (OSError, ValueError, KeyError,
            RecursionError, MemoryError) as exc:
        # Named like ingest/remeasure: a bare refusal left the
        # operator unable to tell which file/timeframe failed.
        print(f"cannot evaluate export: {str(exc)[:300]}",
              file=sys.stderr)
        return 2
    evaluated = None
    if provenance is not None:
        # Bind cap/evaluated record to the frames this run
        # actually loaded, recomputed at the stated cap.
        try:
            from goldenswing.forecast.fresh_pipeline import (
                _evaluated_record, cap_frames)
            _cap = result["provenance"]["cap_timestamp"]
            _capped, _cap_ts = cap_frames(frames, _cap)
            evaluated = _evaluated_record(_capped, _cap_ts)
        except Exception:  # noqa: BLE001 - mismatch zeroes
            evaluated = {}
    artifact = _artifact_payload(
        result, provenance, evaluated)
    label = artifact["provenance"]
    for name, v in result["variants"].items():
        # Variant verdicts are gate arithmetic only; beside
        # an unverified provenance they are not a live claim
        # (Breaker: fixture PASS printed live=True bare).
        print(f"[{name}] n={v['n_scored']} abstained="
              f"{v['abstained']} AUC up {v['auc_up']} dn "
              f"{v['auc_dn']} hit {v['hit_rate']} "
              f"gate_live={artifact['variants'].get(name, {}).get('verdict', {}).get('live_allowed', False)} "
              f"provenance={label['kind']} "
              f"blockers={v['verdict']['blockers']}")
    print(f"blocks={result['blocks_evaluated']} "
          f"live_allowed={artifact['live_allowed']} "
          f"live_variant={artifact['live_variant']} "
          f"provenance={label['kind']} "
          f"verified={label['verified']} "
          f"demo_scope={label.get('demo_scope')} "
          f"demo_gap_seconds={label.get('demo_gap_seconds')} "
          f"demo_identity_change_declared="
          f"{label.get('demo_identity_change_declared')} "
          f"demo_bundle_hash={label.get('demo_bundle_hash')} "
          f"demo_captured_at={label.get('demo_captured_at')} "
          f"demo_key_id={label.get('demo_key_id')} "
          f"demo_max_gap_seconds="
          f"{label.get('demo_max_gap_seconds')} "
          f"captured_at={label.get('captured_at')} "
          f"account_environment="
          f"{label.get('account_environment')} "
          f"symbol={label.get('symbol_name')} "
          f"symbol_digits={label.get('symbol_digits')} "
          f"symbol_point={label.get('symbol_point')} "
          f"terminal_build={label.get('terminal_build')} "
          f"identity_binding_version="
          f"{label.get('identity_binding_version')} "
          f"demo_identity_binding_version="
          f"{label.get('demo_identity_binding_version')} "
          f"friction_spread_source="
          f"{artifact.get('friction_spread_source')} "
          f"tape_first_bar_open="
          f"{label.get('evaluated_first_bar_open')} "
          f"tape_last_bar_close="
          f"{label.get('evaluated_last_bar_close')}")
    if args.out:
        if os.path.lexists(args.out) or _out_refused(
                args.out, args.export,
                extra=(args.manifest, args.identity)):
            print("--out appeared or aliases an input — "
                  "refusing", file=sys.stderr)
            return 2
        if any(a.is_symlink() for a in
               args.out.absolute().parents):
            print("--out under a symlinked directory — "
                  "refusing", file=sys.stderr)
            return 2
        try:
            args.out.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            print("cannot create report directory",
                  file=sys.stderr)
            return 2
        from goldenswing.forecast._guard import atomic_write_text
        payload = artifact
        if type(payload) is not dict:
            print("cannot write report", file=sys.stderr)
            return 2
        try:
            atomic_write_text(
                args.out,
                json.dumps(payload, indent=2,
                           allow_nan=False),
                refuse_parent_symlink=True)
        except (OSError, ValueError):
            print("cannot write report", file=sys.stderr)
            return 2
        print("wrote report")
    if not result.get("blocks_evaluated"):
        print("INCONCLUSIVE: zero fresh blocks evaluated — "
              "nothing was measured.")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
