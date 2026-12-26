"""Fresh export verifier: the manifest is a claim, not proof.

A genuine bundle + manifest verifies fit-for-remeasure (never
live, never promoted, no gate numbers). Tampered hashes, a
correctly re-hashed forgery claiming live authority, swapped
bytes, a ready manifest paired with a zero-fresh bundle,
duplicate/non-monotonic/corrupt/naive tapes, zero spread,
cross-timeframe disagreement, missing/ambiguous files and a
stale verification clock each block by name.
"""
import hashlib
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast import export_verify, ingest
from goldenswing.forecast.fresh_pipeline import FRESH_START

NOW = FRESH_START + pd.Timedelta(days=9)
HISTORY = pd.Timedelta(days=90)
ROOT = Path(__file__).resolve().parent.parent


def _price(close_times):
    hours = (close_times - FRESH_START).total_seconds() / 3600
    return 2000.0 + 10.0 * np.sin(hours / 24.0) + hours * 0.01


def _frame(minutes, bars, start=None, spread=0.3):
    if start is None:
        start = FRESH_START - HISTORY
    idx = pd.date_range(start, periods=bars,
                        freq=pd.Timedelta(minutes=minutes))
    close = _price(idx + pd.Timedelta(minutes=minutes))
    frame = pd.DataFrame(
        {"open": close, "high": close, "low": close,
         "close": close, "volume": 1.0}, index=idx)
    if spread is not None:
        frame["spread"] = spread
    return frame


def _stack(**overrides):
    frames = {
        "M5": _frame(5, 28320),
        "M15": _frame(15, 9440),
        "H1": _frame(60, 2360),
        "H4": _frame(240, 590),
        "D1": _frame(1440, 99),
    }
    frames.update(overrides)
    return frames


def _write_csv(path, frame, naive=False):
    out = frame.reset_index().rename(columns={"index": "time"})
    fmt = "%Y-%m-%d %H:%M:%S" if naive else None
    out["time"] = [t.strftime(fmt) if naive else t.isoformat()
                   for t in frame.index]
    out.to_csv(path, index=False, float_format="%.10f")


def _sources(export, frames):
    sources = []
    for tf in sorted(frames):
        raw = (export / f"mt5-{tf}-x.csv").read_bytes()
        sources.append({
            "timeframe": tf, "path": f"export:{tf}",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw)})
    return sources


def _bundle(tmp_path, frames=None, manifest_frames=None,
            naive_tfs=()):
    frames = _stack() if frames is None else frames
    export = tmp_path / "export"
    export.mkdir()
    for tf, frame in frames.items():
        _write_csv(export / f"mt5-{tf}-x.csv", frame,
                   naive=tf in naive_tfs)
    manifest = ingest.audit_frames(
        manifest_frames if manifest_frames is not None else frames,
        _sources(export, frames), now=NOW)
    return export, manifest


def _rehash(manifest):
    body = {k: v for k, v in manifest.items()
            if k != "manifest_hash"}
    manifest["manifest_hash"] = hashlib.sha256(json.dumps(
        body, sort_keys=True, default=str,
        allow_nan=False).encode()).hexdigest()
    return manifest


def _refresh_source(export, manifest, tf):
    raw = (export / f"mt5-{tf}-x.csv").read_bytes()
    for entry in manifest["sources"]:
        if entry["timeframe"] == tf:
            entry["sha256"] = hashlib.sha256(raw).hexdigest()
            entry["bytes"] = len(raw)
    return _rehash(manifest)


def test_genuine_bundle_verifies_fit_never_live(tmp_path):
    export, manifest = _bundle(tmp_path)
    assert manifest["ready_for_remeasure"] is True
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is True, r["blockers"]
    assert r["blockers"] == []
    assert r["live_allowed"] is False
    assert r["promotion_authorized"] is False
    assert r["gate"] == {"blocks_evaluated": 0, "metrics": None,
                         "verdict": None}
    assert r["manifest_claims"]["manifest_hash_valid"] is True
    assert r["recomputed"]["potential_complete_blocks"] == 1
    assert r["recomputed"]["train_rows_before_first_block"] >= 300
    assert r["frames"]["H1"]["fresh_rows"] == 200
    assert len(r["verification_hash"]) == 64


def test_tampered_manifest_hash_and_claim_block(tmp_path):
    export, manifest = _bundle(tmp_path)
    manifest["potential_complete_blocks"] = 99
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "manifest_hash_mismatch" in r["blockers"]
    assert "manifest_mismatch:potential_complete_blocks" \
        in r["blockers"]


def test_rehashed_live_forgery_still_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    manifest["live_allowed"] = True
    manifest["block_bars"] = 24
    _rehash(manifest)
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["manifest_claims"]["manifest_hash_valid"] is True
    assert r["fit_for_remeasure"] is False
    assert "manifest_live_allowed_claim" in r["blockers"]
    assert "manifest_constant_mismatch:block_bars" in r["blockers"]
    assert r["live_allowed"] is False
    assert r["promotion_authorized"] is False


def test_ready_manifest_on_zero_fresh_bundle_blocks(tmp_path):
    frames = {tf: f[f.index < FRESH_START]
              for tf, f in _stack().items()}
    genuine = tmp_path / "genuine"
    genuine.mkdir()
    _export, manifest = _bundle(genuine)
    export, _manifest = _bundle(tmp_path, frames=frames)
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert r["recomputed"]["fresh_h1_rows"] == 0
    assert r["recomputed"]["potential_complete_blocks"] == 0
    assert r["gate"]["metrics"] is None
    assert "source_hash_mismatch:H1" in r["blockers"]
    assert "manifest_frame_mismatch:H1:fresh_rows" in r["blockers"]
    assert "zero_fresh_h1_rows" in r["blockers"]


def test_swapped_bytes_after_manifest_block(tmp_path):
    export, manifest = _bundle(tmp_path)
    with open(export / "mt5-H1-x.csv", "ab") as handle:
        handle.write(b"\n")
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "source_hash_mismatch:H1" in r["blockers"]
    assert "source_bytes_mismatch:H1" in r["blockers"]


def test_duplicate_and_non_monotonic_named_not_crash(tmp_path):
    h1 = _stack()["H1"]
    dup = pd.concat([h1, h1.iloc[[100]]])
    export, manifest = _bundle(tmp_path, frames=_stack(H1=dup),
                               manifest_frames=_stack())
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert any(b.startswith("duplicate_timestamps:H1")
               for b in r["blockers"])
    shuffled = h1.iloc[::-1]
    sub = tmp_path / "second"
    sub.mkdir()
    export2, manifest2 = _bundle(sub, frames=_stack(H1=shuffled),
                                 manifest_frames=_stack())
    r2 = export_verify.verify_export_bundle(
        export2, manifest2, now=NOW)
    assert r2["fit_for_remeasure"] is False
    assert "non_monotonic_timestamps:H1" in r2["blockers"]


def test_corrupt_ohlc_and_nan_close_block(tmp_path):
    frames = _stack()
    frames["H1"].iloc[10, frames["H1"].columns.get_loc("high")] = 1.0
    frames["M15"].iloc[5, frames["M15"].columns.get_loc("close")] \
        = np.nan
    export, manifest = _bundle(tmp_path, frames=frames,
                               manifest_frames=_stack())
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "impossible_ohlc:H1" in r["blockers"] or \
        "implausible_ohlc_magnitude:H1" in r["blockers"]
    assert "non_finite_ohlc:M15" in r["blockers"]


def test_zero_spread_blocks_readiness(tmp_path):
    frames = _stack(H1=_frame(60, 2360, spread=0.0))
    export, manifest = _bundle(tmp_path, frames=frames)
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "spread_zero:H1" in r["readiness_blockers"]
    assert r["verification_blockers"] == []


def test_naive_timestamps_block_by_name(tmp_path):
    export, manifest = _bundle(tmp_path, naive_tfs=("H1",))
    _refresh_source(export, manifest, "H1")
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "naive_timestamps_assumed_utc:H1" in r["blockers"]


def test_extra_tf_ignored_unknown_file_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    _write_csv(export / "mt5-M30-x.csv", _frame(30, 4720))
    _write_csv(export / "mt5-H2-x.csv", _frame(120, 1180))
    manifest["ignored_timeframes"] = ["H2", "M30"]
    _rehash(manifest)
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is True, r["blockers"]
    assert r["ignored_timeframes"] == ["H2", "M30"]
    _write_csv(export / "mt5-X9-x.csv", _frame(60, 10))
    r2 = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r2["fit_for_remeasure"] is False
    assert "unknown_export_file:mt5-X9-x.csv" in r2["blockers"]


def test_missing_and_ambiguous_files_block(tmp_path):
    export, manifest = _bundle(tmp_path)
    (export / "mt5-D1-x.csv").unlink()
    _write_csv(export / "mt5-H1-y.csv", _stack()["H1"])
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "missing_export_file:D1" in r["blockers"]
    assert "ambiguous_export_file:H1" in r["blockers"]


def test_cross_timeframe_close_mismatch_blocks(tmp_path):
    frames = _stack()
    h4 = frames["H4"].copy()
    for col in ("open", "high", "low", "close"):
        h4[col] = h4[col] + 5.0
    export, manifest = _bundle(
        tmp_path, frames=_stack(H4=h4), manifest_frames=frames)
    _refresh_source(export, manifest, "H4")
    r = export_verify.verify_export_bundle(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "cross_timeframe_close_mismatch" in r["blockers"]
    assert r["cross_timeframe_closes"]["total_mismatches"] > 0


def test_stale_at_verification_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    r = export_verify.verify_export_bundle(
        export, manifest, now=NOW + pd.Timedelta(days=30))
    assert r["fit_for_remeasure"] is False
    assert "stale_at_verification" in r["blockers"]
    assert r["recomputed"]["ready_at_audit"] is True
    assert r["recomputed"]["ready_at_verification"] is False


def test_cli_exit_codes_and_out_guard(tmp_path):
    frames = {tf: f[f.index < FRESH_START]
              for tf, f in _stack().items()}
    export, manifest = _bundle(tmp_path, frames=frames)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    spec = importlib.util.spec_from_file_location(
        "forecast_export_verify",
        ROOT / "scripts" / "forecast_export_verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Blocked bundle: verification completes, exit 3.
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path)]) == 3
    # Unreadable manifest: cannot verify, exit 2.
    assert module.main(["--export", str(export), "--manifest",
                        str(tmp_path / "nope.json")]) == 2
    # --out aliasing the manifest or a bundle file: refused.
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(manifest_path)]) == 2
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(export / "mt5-H1-x.csv")]) == 2
    link = tmp_path / "link.json"
    link.symlink_to(tmp_path / "target.json")
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(link)]) == 2
    # Honest --out writes the blocked report atomically.
    out = tmp_path / "report.json"
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(out)]) == 3
    report = json.loads(out.read_text())
    assert report["fit_for_remeasure"] is False
    assert report["live_allowed"] is False
    assert report["gate"]["metrics"] is None
