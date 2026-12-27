"""Fresh export verifier: the manifest is a claim, not proof.

A genuine bundle + manifest verifies fit-for-remeasure (never
live, never promoted, no gate numbers). Tampered hashes, a
correctly re-hashed forgery claiming live authority, swapped
bytes, a ready manifest paired with a zero-fresh bundle,
duplicate/non-monotonic/corrupt/naive tapes, zero spread,
cross-timeframe disagreement, missing/ambiguous files and a
stale verification clock each block by name.
"""
import copy
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.forecast import export_verify, ingest
from goldenswing.forecast.fresh_pipeline import FRESH_START

NOW = FRESH_START + pd.Timedelta(days=9)
IDENTITY = {
    "terminal_build": 4755, "server": "FixtureServer-Demo",
    "login": 12345678, "environment": "demo",
    "currency": "USD", "symbol": "XAUUSDm",
    "digits": 3, "point": 0.001}
IDENTITY_KEY = "i" * 40

def _verify(export, manifest, **kw):
    kw.setdefault("identity", IDENTITY)
    kw.setdefault("identity_key", IDENTITY_KEY)
    return export_verify.verify_export_bundle(
        export, manifest, **kw)

HISTORY = pd.Timedelta(days=90)
ROOT = Path(__file__).resolve().parent.parent


def _price(close_times):
    hours = (close_times - FRESH_START).total_seconds() / 3600
    return 2000.0 + 10.0 * np.sin(hours / 24.0) + hours * 0.01


def _frame(minutes, bars, start=None, spread=240.0):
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
    # Carried ingest (#6): readiness requires sources re-derived
    # from real paths, not caller hashes alone.
    manifest = ingest.audit_frames(
        manifest_frames if manifest_frames is not None else frames,
        _sources(export, frames), now=NOW,
        source_paths={tf: export / f"mt5-{tf}-x.csv"
                      for tf in frames},
        identity=IDENTITY, identity_key=IDENTITY_KEY)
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
    assert manifest["sources_verified"] is True
    r = _verify(export, manifest, now=NOW)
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
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "manifest_hash_mismatch" in r["blockers"]
    assert "manifest_mismatch:potential_complete_blocks" \
        in r["blockers"]


def test_rehashed_live_forgery_still_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    manifest["live_allowed"] = True
    manifest["block_bars"] = 24
    _rehash(manifest)
    r = _verify(export, manifest, now=NOW)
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
    r = _verify(export, manifest, now=NOW)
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
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "source_hash_mismatch:H1" in r["blockers"]
    assert "source_bytes_mismatch:H1" in r["blockers"]


def test_duplicate_and_non_monotonic_named_not_crash(tmp_path):
    h1 = _stack()["H1"]
    dup = pd.concat([h1, h1.iloc[[100]]])
    export, manifest = _bundle(tmp_path, frames=_stack(H1=dup),
                               manifest_frames=_stack())
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert any(b.startswith("duplicate_timestamps:H1")
               for b in r["blockers"])
    shuffled = h1.iloc[::-1]
    sub = tmp_path / "second"
    sub.mkdir()
    export2, manifest2 = _bundle(sub, frames=_stack(H1=shuffled),
                                 manifest_frames=_stack())
    r2 = _verify(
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
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "impossible_ohlc:H1" in r["blockers"] or \
        "implausible_ohlc_magnitude:H1" in r["blockers"]
    assert "non_finite_ohlc:M15" in r["blockers"]


def test_zero_spread_blocks_readiness(tmp_path):
    frames = _stack(H1=_frame(60, 2360, spread=0.0))
    export, manifest = _bundle(tmp_path, frames=frames)
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "spread_zero:H1" in r["readiness_blockers"]
    assert r["verification_blockers"] == []


def test_naive_timestamps_block_by_name(tmp_path):
    export, manifest = _bundle(tmp_path, naive_tfs=("H1",))
    _refresh_source(export, manifest, "H1")
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "naive_timestamps_assumed_utc:H1" in r["blockers"]


def test_extra_tf_ignored_unknown_file_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    _write_csv(export / "mt5-M30-x.csv", _frame(30, 4720))
    _write_csv(export / "mt5-H2-x.csv", _frame(120, 1180))
    manifest["ignored_timeframes"] = ["H2", "M30"]
    _rehash(manifest)
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is True, r["blockers"]
    assert r["ignored_timeframes"] == ["H2", "M30"]
    _write_csv(export / "mt5-X9-x.csv", _frame(60, 10))
    r2 = _verify(export, manifest, now=NOW)
    assert r2["fit_for_remeasure"] is False
    assert "unknown_export_file:mt5-X9-x.csv" in r2["blockers"]


def test_missing_and_ambiguous_files_block(tmp_path):
    export, manifest = _bundle(tmp_path)
    (export / "mt5-D1-x.csv").unlink()
    _write_csv(export / "mt5-H1-y.csv", _stack()["H1"])
    r = _verify(export, manifest, now=NOW)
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
    r = _verify(export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "cross_timeframe_close_mismatch" in r["blockers"]
    assert r["cross_timeframe_closes"]["total_mismatches"] > 0


def test_stale_at_verification_blocks(tmp_path):
    export, manifest = _bundle(tmp_path)
    r = _verify(
        export, manifest, now=NOW + pd.Timedelta(days=30))
    assert r["fit_for_remeasure"] is False
    assert "stale_at_verification" in r["blockers"]
    # NOW+30d is also past the real clock: carried ingest names
    # the future audit clock in readiness blockers.
    assert "audit_clock_future" in r["readiness_blockers"]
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


def _cli():
    spec = importlib.util.spec_from_file_location(
        "forecast_export_verify_cli",
        ROOT / "scripts" / "forecast_export_verify.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_rehashed_unchecked_claims_and_extra_keys_block(tmp_path):
    # Breaker: correctly re-hashed forgeries in claims the verifier
    # never compared still verified fit=True.
    export, manifest = _bundle(tmp_path)
    cases = []

    def case(name, mutate, blocker):
        forged = copy.deepcopy(manifest)
        mutate(forged)
        _rehash(forged)
        cases.append((name, forged, blocker))

    case("stack_age", lambda m: m.update(stack_age_days=999.0),
         "manifest_mismatch:stack_age_days")
    case("feature_span",
         lambda m: m.update(feature_span=["2020-01-01", "2020-01-02"]),
         "manifest_mismatch:feature_span")
    case("evidence_level",
         lambda m: m.update(evidence_level="gate PASS"),
         "manifest_mismatch:evidence_level")
    case("limits", lambda m: m.update(limits=[]),
         "manifest_mismatch:limits")
    case("cross_pair_count",
         lambda m: m["cross_timeframe_closes"]["pairs"][0].update(
             common_close_instants=1),
         "manifest_cross_close_mismatch")
    case("cross_pair_diff",
         lambda m: m["cross_timeframe_closes"]["pairs"][0].update(
             max_abs_diff=9.0),
         "manifest_cross_close_mismatch")
    case("gate_verdict", lambda m: m.update(gate_verdict="PASS"),
         "manifest_extra_key:gate_verdict")
    case("promotion_extra",
         lambda m: m.update(promotion_authorized=False),
         "manifest_extra_key:promotion_authorized")
    case("audited_format",
         lambda m: m.update(
             audited_at=m["audited_at"].replace("+00:00", "Z")),
         "manifest_mismatch:audited_at")
    case("trailing_flip",
         lambda m: m["frames"]["H1"].update(
             trailing_bar_forming=not m["frames"]["H1"][
                 "trailing_bar_forming"]),
         "manifest_frame_mismatch:H1:trailing_bar_forming")
    # Carried-#6 claims are compared, not merely allowed.
    case("min_plausible_spread",
         lambda m: m.update(min_plausible_spread=0.0),
         "manifest_constant_mismatch:min_plausible_spread")
    case("sources_verified_flip",
         lambda m: m.update(sources_verified=False),
         "manifest_mismatch:sources_verified")
    case("source_verification_text",
         lambda m: m.update(source_verification="trust me"),
         "manifest_mismatch:source_verification")
    case("spread_zero_fraction",
         lambda m: m["frames"]["H1"]["spread"].update(
             zero_fraction=0.5),
         "manifest_frame_mismatch:H1:spread")
    case("cross_no_common_forge",
         lambda m: m["cross_timeframe_closes"].update(
             pairs_without_common_closes=["M5/H1"]),
         "manifest_cross_close_mismatch")
    forged = copy.deepcopy(manifest)
    del forged["limits"]
    _rehash(forged)
    cases.append(("missing_limits", forged,
                  "manifest_missing_key:limits"))
    for name, forged, blocker in cases:
        r = _verify(
            export, forged, now=NOW)
        assert r["manifest_claims"]["manifest_hash_valid"] is True, \
            name
        assert r["fit_for_remeasure"] is False, name
        assert blocker in r["blockers"], (name, r["blockers"])
        assert r["live_allowed"] is False
        assert r["gate"]["verdict"] is None


def test_non_finite_manifest_claims_block_not_crash(tmp_path):
    export, manifest = _bundle(tmp_path)
    for mutate in (
            lambda m: m.update(
                potential_complete_blocks=math.nan),
            lambda m: m.update(stack_age_days=math.inf),
            lambda m: m["frames"]["H1"].update(rows=math.nan),
            lambda m: m.update(feature_rows=-math.inf)):
        forged = copy.deepcopy(manifest)
        mutate(forged)
        r = _verify(
            export, forged, now=NOW)
        assert r["fit_for_remeasure"] is False
        assert any(b.startswith("manifest_non_finite_claim:")
                   for b in r["blockers"]), r["blockers"]
        json.dumps(r, allow_nan=False)  # report stays strict JSON
    # Through the CLI a NaN claim is a completed blocked
    # verification (exit 3), never cannot-verify (exit 2)/crash.
    forged = copy.deepcopy(manifest)
    forged["potential_complete_blocks"] = math.nan
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(forged))  # bare NaN token
    out = tmp_path / "report.json"
    assert _cli().main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(out)]) == 3
    report = json.loads(out.read_text())
    assert report["fit_for_remeasure"] is False
    assert any(b.startswith("manifest_non_finite_claim:")
               for b in report["blockers"])


def test_out_allowlist_refuses_existing_non_report(tmp_path):
    # Breaker: suffix blocklist let --out overwrite ci.yml, README,
    # evidence.json, run.sh, config.toml with exit 0.
    frames = {tf: f[f.index < FRESH_START]
              for tf, f in _stack().items()}
    export, manifest = _bundle(tmp_path, frames=frames)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    module = _cli()
    for name in ("ci.yml", "README", "evidence.json", "run.sh",
                 "config.toml", "notes.md"):
        victim = tmp_path / name
        victim.write_text("keep me\n")
        assert module.main(["--export", str(export),
                            "--manifest", str(manifest_path),
                            "--out", str(victim)]) == 2, name
        assert victim.read_text() == "keep me\n", name
    for name in ("report.yml", "report.md", "report"):
        target = tmp_path / name
        assert module.main(["--export", str(export),
                            "--manifest", str(manifest_path),
                            "--out", str(target)]) == 2, name
        assert not target.exists(), name
    # No writing inside the evidence bundle directory either.
    inside = export / "report.json"
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(inside)]) == 2
    assert not inside.exists()
    # A new .json report writes; re-running over the prior report
    # is the one allowed overwrite of an existing file.
    out = tmp_path / "report.json"
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(out)]) == 3
    assert json.loads(out.read_text())["artifact"] == \
        export_verify.VERIFY_SCHEMA
    assert module.main(["--export", str(export),
                        "--manifest", str(manifest_path),
                        "--out", str(out)]) == 3


def test_rehashed_identity_plaintext_edit_blocks(tmp_path):
    # demo->real with a correctly recomputed manifest_hash and
    # untouched login/server HMACs: identity re-derivation from
    # raw identity + key must still block by name.
    export, manifest = _bundle(tmp_path)
    forged = copy.deepcopy(manifest)
    forged["export_identity"]["account"]["environment"] = "real"
    _rehash(forged)
    r = _verify(export, forged, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "export_identity_mismatch" in r["blockers"]
    # No raw identity at verify: unverified, never fit.
    r = export_verify.verify_export_bundle(
        export, manifest, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "export_identity_unverified" in r["blockers"]
    # Old v1 manifest (no identity keys) blocks named.
    old = copy.deepcopy(manifest)
    old["artifact"] = "forecast-fresh-ingest-v1"
    del old["export_identity"], old["identity_bound"]
    _rehash(old)
    r = _verify(export, old, now=NOW)
    assert r["fit_for_remeasure"] is False
    assert "manifest_missing_key:export_identity" in r["blockers"]
