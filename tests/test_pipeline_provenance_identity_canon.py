"""Pipeline --out provenance label + identity canonicalisation.

The pipeline artifact used to strip provenance/evidence_level
entirely: a fixture PASS wrote nested variant verdicts stating
live with nothing in the file saying the tape was unverified,
and a manifest-refused run was indistinguishable from a
verified one. Login/server respellings (int vs digit string,
leading zeros, stray server whitespace) bound clean on the
export side yet HMAC-mismatched the terminal snapshot forever.
Synthetic fixtures only; forecast BLOCKED, live_allowed=false.
"""
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from goldenswing.execution.terminal_evidence import build_manifest
from goldenswing.forecast.provenance import bind_export_identity
from goldenswing.identity_canon import (
    canonical_login, canonical_server)

ROOT = Path(__file__).resolve().parent.parent
KEY = "k" * 40
NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
IDENTITY = {
    "terminal_build": 4755, "server": "Broker-Live01",
    "login": 12345678, "environment": "demo",
    "currency": "USD", "symbol": "XAUUSDm",
    "digits": 3, "point": 0.001}


def _script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_canonical_login_one_account_one_spelling():
    assert canonical_login(123) == "123"
    assert canonical_login("123") == "123"
    assert canonical_login(" 0123 ") == "123"
    for refused in ("+123", "-123", "0", "00", 0, -1, True,
                    123.0, "123.0", "1_23", "12 3", "abc",
                    "１２３", "١٢٣", "", "  ", None, "1" * 20):
        assert canonical_login(refused) is None, refused


def test_canonical_server_whitespace_only_case_kept():
    assert canonical_server("Broker-Live01") == "Broker-Live01"
    assert canonical_server("  Broker-Live01 ") == "Broker-Live01"
    assert canonical_server("Broker  Live") == "Broker Live"
    assert canonical_server("Broker\tLive") == "Broker Live"
    # Case is a different claim, never folded.
    assert canonical_server("broker-live01") != \
        canonical_server("Broker-Live01")
    for refused in ("", "   ", "Bad\x00Name", "Zero\u200bWidth",
                    "Line\nBreak", "x" * 129, None, 123):
        assert canonical_server(refused) is None, refused


def test_respelled_identity_binds_to_canonical_block():
    canonical, blockers = bind_export_identity(IDENTITY, KEY)
    assert blockers == []
    respelled = dict(IDENTITY, login=" 012345678 ",
                     server="  Broker-Live01 ")
    block, blockers = bind_export_identity(respelled, KEY)
    assert blockers == []
    assert block == canonical
    # Non-numeric login refuses by name instead of binding an
    # identity that can never match a terminal snapshot.
    block, blockers = bind_export_identity(
        dict(IDENTITY, login="abc123"), KEY)
    assert "account_login_invalid" in blockers
    assert block["identity_bound"] is False


def test_terminal_and_export_hmacs_match_after_canon():
    block, blockers = bind_export_identity(IDENTITY, KEY)
    assert blockers == []
    snapshot = {
        "source": "fake_terminal",
        "captured_at": NOW.isoformat(),
        "terminal": {"connected": True, "build": 4755,
                     "server": " Broker-Live01  "},
        "account": {"environment": "demo", "currency": "USD",
                    "login": "012345678", "balance": 10000.0,
                    "equity": 10010.0, "margin_free": 9990.0},
        "symbol": {"name": "XAUUSDm", "digits": 3,
                   "point": 0.001, "volume_min": 0.01,
                   "volume_max": 50.0, "volume_step": 0.01,
                   "trade_mode": 4, "filling_mode": 3,
                   "trade_stops_level": 0,
                   "trade_freeze_level": 0},
        "tick": {"bid": 3733.76, "ask": 3734.00,
                 "time": NOW.isoformat()},
        "positions": [], "orders": [],
    }
    manifest = build_manifest(snapshot, now=NOW, identity_key=KEY)
    assert manifest["account"]["login_hmac"] == \
        block["account"]["login_hmac"]
    assert manifest["terminal"]["server_hmac"] == \
        block["terminal"]["server_hmac"]
    assert manifest["live_allowed"] is False


def _export(tmp_path):
    export = tmp_path / "export"
    export.mkdir()
    end = pd.Timestamp.now(tz="UTC").floor("h") \
        - pd.Timedelta(days=2)
    for tf, minutes in (("M5", 5), ("M15", 15), ("H1", 60),
                        ("H4", 240), ("D1", 1440)):
        idx = pd.date_range(
            end=end, periods=300, tz="UTC",
            freq=pd.Timedelta(minutes=minutes))
        pd.DataFrame({
            "time": idx.strftime("%Y-%m-%d %H:%M:%S+00:00"),
            "open": 4000.0, "high": 4001.0, "low": 3999.0,
            "close": 4000.5, "volume": 10.0, "spread": 20,
        }).to_csv(export / f"mt5-{tf}-XAUUSDm.csv", index=False)
    return export


def test_pipeline_out_labels_fixture_provenance(tmp_path):
    module = _script("forecast_fresh_pipeline")
    export = _export(tmp_path)
    out = tmp_path / "pipeline.json"
    assert module.main(
        ["--export", str(export), "--out", str(out)]) == 3
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["provenance"]["verified"] is False
    assert payload["provenance"]["kind"] == \
        "fixture_or_unverified"
    assert payload["provenance"]["capture_authenticity_proven"] \
        is False
    assert payload["evidence_level"].startswith(
        "fixture_or_unverified")
    assert payload["live_allowed"] is False
    assert payload["live_variant"] is None
    assert payload["status"] == "blocked"
    for entry in payload["variants"].values():
        assert entry["verdict"]["live_allowed"] is False


def test_crafted_result_provenance_never_reaches_artifact():
    module = _script("forecast_fresh_pipeline")
    crafted = {
        "live_allowed": True, "status": "live",
        "live_variant": "expanding_all",
        "provenance": {"verified": True,
                       "kind": "mt5_export_verified"},
        "evidence_level": "verified_provenance",
        "variants": {"expanding_all": {"verdict": {
            "live_allowed": True, "status": "live",
            "blockers": []}}}}
    safe = module._json_safe(crafted)
    assert "provenance" not in safe
    assert "evidence_level" not in safe
    # Label comes from the token, not a dict claim.
    label = module._provenance_label(
        {"verified": True, "kind": "mt5_live"})
    assert label["verified"] is False
    assert label["kind"] == "fixture_or_unverified"
    assert module._provenance_label(None) == label
