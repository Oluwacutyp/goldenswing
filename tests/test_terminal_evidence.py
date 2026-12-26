"""Terminal evidence manifest: rehearsal can never dress as live."""
from datetime import datetime, timedelta, timezone

from goldenswing.execution.terminal_evidence import (
    build_manifest, verify_manifest)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)


def _snapshot(**over):
    snap = {
        "source": "live_terminal",
        "captured_at": NOW.isoformat(),
        "terminal": {"connected": True, "build": 3815,
                     "server": "Broker-Live01"},
        "account": {"environment": "demo", "currency": "USD",
                    "login": 12345678, "balance": 10000.0,
                    "equity": 10010.0, "margin_free": 9990.0},
        "symbol": {"name": "XAUUSDm", "digits": 3, "point": 0.001,
                   "volume_min": 0.01, "volume_max": 50.0,
                   "volume_step": 0.01, "trade_mode": 4,
                   "filling_mode": 3, "trade_stops_level": 0,
                   "trade_freeze_level": 0},
        "tick": {"bid": 3733.76, "ask": 3734.00,
                 "time": NOW.isoformat()},
        "positions": [{"ticket": 1, "symbol": "XAUUSDm"}],
        "orders": [],
    }
    snap.update(over)
    return snap


def test_live_demo_is_terminal_evidence_never_promotion():
    manifest = build_manifest(_snapshot(), now=NOW)
    assert manifest["proof_level"] == "live_terminal"
    assert manifest["account"]["environment"] == "demo"
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    assert verify_manifest(manifest)["ok"]


def test_login_and_server_hashed_never_echoed():
    manifest = build_manifest(_snapshot(), now=NOW)
    text = str(manifest)
    assert "12345678" not in text and "Broker-Live01" not in text
    assert manifest["account"]["login_hash"]
    assert manifest["terminal"]["server_hash"]


def test_fake_terminal_complete_snapshot_stays_rehearsal():
    manifest = build_manifest(
        _snapshot(source="fake_terminal"), now=NOW)
    assert manifest["proof_level"] == "rehearsal"


def test_stale_disconnected_and_incomplete_block_named():
    stale = build_manifest(_snapshot(
        captured_at=(NOW - timedelta(hours=2)).isoformat()), now=NOW)
    assert stale["proof_level"] == "blocked"
    assert any(f.startswith("snapshot_stale")
               for f in stale["findings"])
    down = build_manifest(_snapshot(
        terminal={"connected": False, "build": 3815}), now=NOW)
    assert "terminal_not_connected" in down["findings"]
    bare = build_manifest({}, now=NOW)
    assert bare["proof_level"] == "blocked" and bare["findings"]


def test_tamper_and_promotion_claim_fail_named():
    manifest = build_manifest(_snapshot(), now=NOW)
    manifest["positions_count"] = 99
    assert "manifest_hash_mismatch" in \
        verify_manifest(manifest)["findings"]
    forged = build_manifest(_snapshot(), now=NOW)
    forged["promotion_authorized"] = True
    findings = verify_manifest(forged)["findings"]
    assert "promotion_claimed" in findings


def test_environment_never_blurred():
    manifest = build_manifest(_snapshot(account={
        "environment": "live-ish", "currency": "USD",
        "balance": 1.0, "equity": 1.0, "margin_free": 1.0}), now=NOW)
    assert manifest["proof_level"] == "blocked"
    assert any("account_environment_unknown" in f
               for f in manifest["findings"])
