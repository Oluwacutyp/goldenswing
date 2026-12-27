"""Fit-bundle runbook operator walkthrough: the documented
steps must be reachable exactly as written. Synthetic fixture
CSVs only -- no MT5 data, nothing here is a measurement, and
the forecast gate stays BLOCKED / live_allowed=false."""
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
STACK = (("M5", 5), ("M15", 15), ("H1", 60), ("H4", 240),
         ("D1", 1440))
EXTRAS = (("M30", 30), ("H2", 120))


def _script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _export(tmp_path, extras=()):
    export = tmp_path / "export"
    export.mkdir()
    end = pd.Timestamp.now(tz="UTC").floor("h") \
        - pd.Timedelta(days=2)
    for tf, minutes in STACK + tuple(extras):
        idx = pd.date_range(
            end=end, periods=300, tz="UTC",
            freq=pd.Timedelta(minutes=minutes))
        pd.DataFrame({
            "time": idx.strftime("%Y-%m-%d %H:%M:%S+00:00"),
            "open": 4000.0, "high": 4001.0, "low": 3999.0,
            "close": 4000.5, "volume": 10.0, "spread": 20,
        }).to_csv(export / f"mt5-{tf}-XAUUSDm.csv", index=False)
    return export


def test_runbook_five_timeframe_export_loads(tmp_path):
    # Runbook: export M5/M15/H1/H4/D1, M30/H2 ignored extras.
    # The loader used to require all seven, so following the
    # runbook literally failed ingest/remeasure/pipeline.
    export = _export(tmp_path)
    module = _script("forecast_fresh_pipeline")
    frames, sources = module.load_frames_with_sources(export)
    assert sorted(frames) == ["D1", "H1", "H4", "M15", "M5"]
    assert {s["timeframe"] for s in sources} == set(frames)


def test_extras_ignored_even_corrupt_or_duplicated(tmp_path):
    # Ignored means ignored everywhere: a corrupt extra used
    # to kill ingest while verification fit the same bundle.
    export = _export(tmp_path, extras=EXTRAS)
    (export / "mt5-M30-XAUUSDm.csv").write_text(
        "garbage\n", encoding="utf-8")
    (export / "mt5-M30-backup.csv").write_text(
        "time,close\n", encoding="utf-8")
    module = _script("forecast_fresh_pipeline")
    frames, _sources = module.load_frames_with_sources(export)
    assert sorted(frames) == ["D1", "H1", "H4", "M15", "M5"]
    # Ingest still records their presence as ignored, matching
    # what verification recomputes from the bundle directory.
    manifest = tmp_path / "manifest.json"
    ingest = _script("forecast_fresh_ingest")
    assert ingest.main(["--export", str(export),
                        "--out", str(manifest)]) == 0
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["ignored_timeframes"] == ["H2", "M30"]


def test_filename_symbol_must_be_the_gold_pair(tmp_path):
    export = _export(tmp_path)
    for path in export.glob("mt5-*.csv"):
        path.rename(path.with_name(
            path.name.replace("XAUUSDm", "EURUSD")))
    module = _script("forecast_fresh_pipeline")
    with pytest.raises(ValueError, match="not the gold pair"):
        module.load_frames_with_sources(export)


def test_pipeline_requires_export_and_writes_zero_block_out(
        tmp_path):
    module = _script("forecast_fresh_pipeline")
    # No stale hardcoded default export directory.
    assert module.main([]) == 2
    export = _export(tmp_path)
    out = tmp_path / "pipeline.json"
    # Zero fresh blocks is inconclusive (3) but the report
    # the operator asked for is still written evidence.
    assert module.main(
        ["--export", str(export), "--out", str(out)]) == 3
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["blocks_evaluated"] == 0
    assert payload["live_allowed"] is False


def test_pipeline_out_allowlist_refuses_existing_and_non_json(
        tmp_path):
    module = _script("forecast_fresh_pipeline")
    export = _export(tmp_path)
    readme = tmp_path / "README.md"
    readme.write_text("keep\n", encoding="utf-8")
    assert module.main(["--export", str(export),
                        "--out", str(readme)]) == 2
    assert readme.read_text(encoding="utf-8") == "keep\n"
    existing = tmp_path / "evidence.json"
    existing.write_text("{}\n", encoding="utf-8")
    assert module.main(["--export", str(export),
                        "--out", str(existing)]) == 2
    assert existing.read_text(encoding="utf-8") == "{}\n"
    inside = export / "report.json"
    assert module.main(["--export", str(export),
                        "--out", str(inside)]) == 2
    assert not inside.exists()


def test_identity_and_manifest_placement_and_pairing(tmp_path):
    export = _export(tmp_path)
    identity = export / "identity.json"
    identity.write_text("{}", encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    ingest = _script("forecast_fresh_ingest")
    # Identity binds an export, never the committed repo data,
    # and never lives inside the bundle it identifies.
    assert ingest.main(["--identity", str(identity)]) == 2
    assert ingest.main(["--export", str(export),
                        "--identity", str(identity)]) == 2
    assert ingest.main(
        ["--export", str(export),
         "--out", str(export / "manifest.json")]) == 2
    remeasure = _script("forecast_fresh_remeasure")
    # --identity without --manifest was silently ignored and
    # measured as fixture under a bound-provenance belief.
    assert remeasure.main(
        ["--export", str(export),
         "--identity", str(tmp_path / "id.json")]) == 2
    assert remeasure.main(
        ["--export", str(export), "--manifest", str(manifest),
         "--identity", str(identity)]) == 2
    verify = _script("forecast_export_verify")
    assert verify.main(
        ["--export", str(export), "--manifest", str(manifest),
         "--identity", str(identity)]) == 2


def test_duplicate_and_abbreviated_flags_refused(tmp_path):
    export = _export(tmp_path)
    ingest = _script("forecast_fresh_ingest")
    with pytest.raises(SystemExit) as dup:
        ingest.main(["--export", str(export),
                     "--export", str(export)])
    assert dup.value.code == 2
    with pytest.raises(SystemExit) as abbrev:
        ingest.main(["--exp", str(export)])
    assert abbrev.value.code == 2
    verify = _script("forecast_export_verify")
    with pytest.raises(SystemExit) as dup2:
        verify.main(["--export", str(export),
                     "--manifest", "a.json",
                     "--manifest", "b.json"])
    assert dup2.value.code == 2


def test_runbook_walkthrough_traverses_blocked(tmp_path):
    # Steps 2-4 exactly as documented (minus identity: an
    # anonymous bundle blocks by name, never ready/fit).
    export = _export(tmp_path)
    manifest = tmp_path / "manifest.json"
    ingest = _script("forecast_fresh_ingest")
    assert ingest.main(
        ["--export", str(export), "--out", str(manifest),
         "--require-ready"]) == 3
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["ready_for_remeasure"] is False
    assert payload["live_allowed"] is False
    assert "export_identity_absent" in payload["blockers"]
    verify = _script("forecast_export_verify")
    report = tmp_path / "verify.json"
    assert verify.main(
        ["--export", str(export), "--manifest", str(manifest),
         "--out", str(report)]) == 3
    verdict = json.loads(report.read_text(encoding="utf-8"))
    assert verdict["fit_for_remeasure"] is False
    assert verdict["live_allowed"] is False


def test_naive_timestamps_refuse_at_load(tmp_path):
    export = _export(tmp_path)
    for path in export.glob("mt5-*.csv"):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("+00:00", ""),
                        encoding="utf-8")
    module = _script("forecast_fresh_pipeline")
    with pytest.raises(ValueError, match="naive timestamps"):
        module.load_frames_with_sources(export)


def test_identity_mode_and_duplicate_keys_refuse(tmp_path):
    from goldenswing.forecast import ingest
    path = tmp_path / "identity.json"
    path.write_text('{"login": 1, "login": 2}',
                    encoding="utf-8")
    path.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        ingest.load_export_identity(path)
    path.chmod(0o600)
    with pytest.raises(ValueError, match="duplicate"):
        ingest.load_export_identity(path)
