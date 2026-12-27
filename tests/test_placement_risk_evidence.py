"""Placement-risk evidence: arithmetic a reviewer can recompute."""
import copy
from datetime import datetime, timedelta, timezone

from goldenswing.execution.placement_risk import (
    build_manifest, verify_manifest)


def _snapshot():
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "intent": {"side": "long", "kind": "limit", "entry": 3700.0,
                   "stop": 3690.0, "target": 3720.0, "volume": 0.02},
        "account": {"environment": "demo", "account_id": "demo-1",
                    "balance": 10000.0,
                    "equity": 10000.0, "margin_free": 9000.0},
        "symbol": {"name": "XAUUSD", "point": 0.01, "tick_size": 0.01,
                   "tick_value": 1.0, "volume_min": 0.01,
                   "volume_max": 50.0, "volume_step": 0.01,
                   "trade_stops_level": 0, "trade_freeze_level": 0,
                   "margin_per_lot": 1000.0},
        "tick": {"bid": 3710.0, "ask": 3710.3},
        "book": {"open_positions": [
                     {"id": 1, "risk_money": 50.0, "stopped": True}],
                 "pending_orders": [
                     {"id": 2, "risk_money": 25.0, "stopped": True}]},
        "limits": {"max_risk_pct": 0.01, "max_open_risk_pct": 0.05,
                   "max_positions": 4, "max_spread_points": 100,
                   "max_snapshot_age_seconds": 900},
    }


def test_ready_manifest_never_places_or_promotes():
    manifest = build_manifest(_snapshot())
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["r_multiple"] == 2.0
    # 10.00 distance / 0.01 tick * 1.0 * 0.02 lots = 20.00 risk.
    assert manifest["risk_money"] == 20.0
    assert manifest["committed_risk_money"] == 95.0
    assert manifest["placed"] is False
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    assert verify_manifest(manifest)["ok"]


def test_r_floor_and_wrong_side_block():
    snap = _snapshot()
    snap["intent"]["target"] = 3712.0  # 1.20R, below the 1.50 floor
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert any(f.startswith("r_below_floor") for f in manifest["findings"])
    snap = _snapshot()
    snap["intent"]["stop"] = 3705.0
    assert "stop_wrong_side" in build_manifest(snap)["findings"]


def test_short_geometry_mirrors():
    snap = _snapshot()
    snap["intent"].update(side="short", entry=3720.0, stop=3730.0,
                          target=3700.0)
    snap["tick"] = {"bid": 3709.7, "ask": 3710.0}
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["r_multiple"] == 2.0


def test_volume_grid_and_margin_block():
    snap = _snapshot()
    snap["intent"]["volume"] = 0.015
    assert "volume_off_step_grid" in build_manifest(snap)["findings"]
    snap = _snapshot()
    snap["account"]["margin_free"] = 10.0
    assert any(f.startswith("margin_above_free")
               for f in build_manifest(snap)["findings"])


def test_budget_committed_unstopped_slots_block():
    snap = _snapshot()
    snap["intent"]["volume"] = 0.20  # risk 200 > 1% of 10000
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("risk_above_budget") for f in findings)
    snap = _snapshot()
    snap["book"]["open_positions"] = [
        {"id": i, "risk_money": 170.0, "stopped": i != 1}
        for i in (1, 2, 3)]
    snap["book"]["pending_orders"] = [
        {"id": 4, "risk_money": 0.0, "stopped": True}]
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("committed_risk_above_limit")
               for f in findings)
    assert "unstopped_book:1" in findings
    assert "slots_full:4/4" in findings


def test_spread_and_broker_distance_block():
    snap = _snapshot()
    snap["tick"] = {"bid": 3710.0, "ask": 3712.0}  # 200 points
    assert any(f.startswith("spread_above_limit")
               for f in build_manifest(snap)["findings"])
    snap = _snapshot()
    snap["symbol"]["trade_stops_level"] = 2000
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("entry_inside_stops_level")
               for f in findings)


def test_missing_fields_named_never_defaulted():
    manifest = build_manifest({})
    assert manifest["verdict"] == "blocked"
    assert "intent_not_object" in manifest["findings"]
    assert manifest["risk_money"] is None
    assert manifest["r_multiple"] is None


def test_tamper_and_promotion_forgery_named():
    manifest = build_manifest(_snapshot())
    forged = copy.deepcopy(manifest)
    forged["promotion_authorized"] = True
    result = verify_manifest(forged)
    assert not result["ok"]
    assert "promotion_claimed" in result["findings"]
    assert "manifest_hash_mismatch" in result["findings"]
    forged = copy.deepcopy(manifest)
    forged["risk_money"] = 0.0
    assert "manifest_hash_mismatch" in verify_manifest(forged)["findings"]


# --- Striker BLOCK regressions (audited head fb86d544) ---

def _rehash(manifest):
    from goldenswing.execution.placement_risk import _hash
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    return manifest


def test_rehashed_forgery_fails_recomputation():
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged.update(r_multiple=0.1, risk_money=999999.0,
                  environment="real", findings=[])
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert any(f.startswith("recompute_mismatch")
               for f in result["findings"])


def test_minimal_and_live_now_manifests_refused():
    assert not verify_manifest({"schema": "goldenswing-placement-risk/1",
                                "verdict": "evidence_ready"})["ok"]
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["verdict"] = "live_now"
    result = verify_manifest(_rehash(forged))
    assert not result["ok"] and "verdict_unknown" in result["findings"]
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["surprise"] = 1
    assert not verify_manifest(_rehash(forged))["ok"]


def test_tick_size_never_defaulted():
    for bad in (None, 0, -0.01, "junk", "0.01"):
        snap = _snapshot()
        if bad is None:
            del snap["symbol"]["tick_size"]
        else:
            snap["symbol"]["tick_size"] = bad
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked", bad
        assert "symbol_tick_size_invalid" in manifest["findings"]


def test_zero_balance_or_equity_blocks():
    for field in ("balance", "equity"):
        snap = _snapshot()
        snap["account"][field] = 0
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked"
        assert f"account_{field}_invalid" in manifest["findings"]


def test_quote_binding_market_and_pending():
    snap = _snapshot()
    snap["intent"].update(kind="market", entry=3000.0, stop=2990.0,
                          target=3020.0)
    assert "market_entry_not_at_quote" in \
        build_manifest(snap)["findings"]
    snap = _snapshot()  # buy limit above ask: marketable, wrong side
    snap["intent"].update(entry=3720.0, stop=3710.0, target=3740.0)
    assert "pending_wrong_side_of_quote" in \
        build_manifest(snap)["findings"]
    snap = _snapshot()  # buy stop below ask
    snap["intent"].update(kind="stop", entry=3700.0)
    assert "pending_wrong_side_of_quote" in \
        build_manifest(snap)["findings"]
    snap = _snapshot()  # sell stop above bid
    snap["intent"].update(side="short", kind="stop", entry=3720.0,
                          stop=3730.0, target=3700.0)
    assert "pending_wrong_side_of_quote" in \
        build_manifest(snap)["findings"]


def test_freeze_and_off_tick_block():
    snap = _snapshot()
    snap["symbol"]["trade_freeze_level"] = 5000
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("stop_inside_freeze_level")
               for f in findings)
    assert any(f.startswith("target_inside_freeze_level")
               for f in findings)
    snap = _snapshot()
    snap["intent"]["entry"] = 3700.005
    assert "entry_off_tick_grid" in build_manifest(snap)["findings"]


def test_non_finite_unhashable_huge_named_not_crash():
    snap = _snapshot()
    snap["intent"]["side"] = []
    snap["account"]["environment"] = {}
    manifest = build_manifest(snap)  # must not raise
    assert manifest["verdict"] == "blocked"
    assert "side_unknown" in manifest["findings"]
    for field, bad in (("volume", 1e308 * 10), ("target", float("inf")),
                       ("entry", float("nan"))):
        snap = _snapshot()
        snap["intent"][field] = bad
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked", field
        assert verify_manifest(manifest)["ok"]


def test_r_floor_exact_not_rounded_up():
    snap = _snapshot()
    # reward/risk = 1.4999999... must not round up to the 1.50 floor.
    snap["intent"].update(entry=3700.0, stop=3690.0, target=3714.99)
    snap["symbol"]["tick_size"] = 0.01
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("r_below_floor") for f in findings)


def test_type_laxity_and_book_binding():
    snap = _snapshot()
    snap["intent"]["entry"] = "3700.0"  # string number refused
    assert "intent_entry_invalid" in build_manifest(snap)["findings"]
    snap = _snapshot()
    snap["symbol"]["name"] = 123
    assert "symbol_name_invalid" in build_manifest(snap)["findings"]
    snap = _snapshot()
    snap["symbol"]["margin_per_lot"] = 0
    assert "symbol_margin_per_lot_invalid" in \
        build_manifest(snap)["findings"]
    snap = _snapshot()  # duplicate id: double-count named
    snap["book"]["open_positions"].append(
        {"id": 1, "risk_money": 50.0, "stopped": True})
    assert any(f.startswith("book_duplicate_id")
               for f in build_manifest(snap)["findings"])
    snap = _snapshot()  # aggregates recomputed from rows
    manifest = build_manifest(snap)
    assert manifest["open_risk_money"] == 50.0
    assert manifest["pending_risk_money"] == 25.0
    assert manifest["slots_used"] == 2


def test_script_verify_require_ready_and_malformed(tmp_path):
    import json
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "placement_risk.py"
    forged = _rehash({**build_manifest(_snapshot()),
                      "risk_money": 0.0, "findings": []})
    path = tmp_path / "forged.json"
    path.write_text(json.dumps(forged))
    run = subprocess.run([sys.executable, str(script), str(path),
                          "--verify", "--require-ready"],
                         capture_output=True, text=True)
    assert run.returncode == 3, run.stdout
    blocked = build_manifest({})
    path.write_text(json.dumps(blocked))
    run = subprocess.run([sys.executable, str(script), str(path),
                          "--verify", "--require-ready"],
                         capture_output=True, text=True)
    assert run.returncode == 3, run.stdout
    path.write_text("{not json")
    run = subprocess.run([sys.executable, str(script), str(path),
                          "--require-ready"],
                         capture_output=True, text=True)
    assert run.returncode == 3, run.stdout
    assert json.loads(run.stdout)["verdict"] == "blocked"


# --- verdict7-10 #10 residual regressions ---

def test_freshness_identity_and_limits_provenance_bound():
    import json
    manifest = build_manifest(_snapshot())
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["captured_at"] and manifest["built_at"]
    assert manifest["max_snapshot_age_seconds"] == 900
    assert 0 <= manifest["snapshot_age_seconds"] <= 900
    assert manifest["account_identity_hash"]
    assert len(manifest["account_identity_hash"]) == 64
    # Raw identity is consumed, never embedded or echoed.
    assert "demo-1" not in json.dumps(manifest)
    assert manifest["limits_source"] == "declared_snapshot"
    assert manifest["verdict_scope"] == \
        "ready_vs_embedded_limits_only"
    assert verify_manifest(manifest)["ok"]


def test_stale_future_and_invalid_capture_block():
    snap = _snapshot()
    snap["captured_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert any(f.startswith("snapshot_stale:")
               for f in manifest["findings"])
    snap = _snapshot()
    snap["captured_at"] = (
        datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "snapshot_captured_in_future" in manifest["findings"]
    for bad in (None, "junk", "2026-12-26T00:00:00", 12345, []):
        snap = _snapshot()
        if bad is None:
            del snap["captured_at"]
        else:
            snap["captured_at"] = bad
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked", bad
        assert "snapshot_captured_at_invalid" in manifest["findings"]
        assert verify_manifest(manifest)["ok"], bad


def test_max_age_limit_validated_never_defaulted():
    for bad in (None, 0, -1, 86401, True, "900", 900.5):
        snap = _snapshot()
        if bad is None:
            del snap["limits"]["max_snapshot_age_seconds"]
        else:
            snap["limits"]["max_snapshot_age_seconds"] = bad
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked", bad
        assert "limit_max_snapshot_age_seconds_invalid" in \
            manifest["findings"]
        assert manifest["max_snapshot_age_seconds"] is None


def test_missing_identity_blocks_login_server_binds():
    import json
    snap = _snapshot()
    del snap["account"]["account_id"]
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "account_identity_missing" in manifest["findings"]
    assert manifest["account_identity_hash"] is None
    assert verify_manifest(manifest)["ok"]
    snap = _snapshot()
    snap["account"].pop("account_id")
    snap["account"].update(login=123456, server="Demo-Server")
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["account_identity_hash"]
    assert "123456" not in json.dumps(manifest)
    assert "Demo-Server" not in json.dumps(manifest)
    assert verify_manifest(manifest)["ok"]
    # A supplied well-formed identity_hash is the binding verify
    # recomputes from; a malformed one does not bind.
    snap = _snapshot()
    snap["account"].pop("account_id")
    snap["account"]["identity_hash"] = "a" * 64
    manifest = build_manifest(snap)
    assert manifest["account_identity_hash"] == "a" * 64
    assert verify_manifest(manifest)["ok"]
    snap["account"]["identity_hash"] = "not-a-hash"
    assert "account_identity_missing" in \
        build_manifest(snap)["findings"]


def test_verify_expires_and_future_named_at_verify():
    ready = build_manifest(_snapshot())
    assert verify_manifest(ready)["ok"]
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    result = verify_manifest(ready, now=later)
    assert not result["ok"]
    assert "snapshot_expired_at_verify" in result["findings"]
    earlier = datetime.now(timezone.utc) - timedelta(hours=2)
    result = verify_manifest(ready, now=earlier)
    assert not result["ok"]
    assert "snapshot_captured_in_future_at_verify" in result["findings"]
    assert "verify_time_invalid" in \
        verify_manifest(ready, now="junk")["findings"]


def test_rehashed_freshness_identity_tamper_fails_recomputation():
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["captured_at"] = (
        datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert "recompute_mismatch:captured_at" in result["findings"]
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["account_identity_hash"] = "b" * 64
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert "recompute_mismatch:account_identity_hash" in \
        result["findings"]


def test_duplicate_id_across_whole_book_blocks():
    snap = _snapshot()  # id 1 open and pending: one order, two slots
    snap["book"]["pending_orders"][0]["id"] = 1
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "book_duplicate_id:pending_orders" in manifest["findings"]
    snap = _snapshot()  # 1 and "1" are the same id
    snap["book"]["pending_orders"][0]["id"] = "1"
    assert "book_duplicate_id:pending_orders" in \
        build_manifest(snap)["findings"]


def test_volume_grid_anchored_at_zero_min_on_grid():
    snap = _snapshot()  # audited case: min/volume off zero grid
    snap["symbol"].update(volume_min=0.015, volume_step=0.01)
    snap["intent"]["volume"] = 0.015
    findings = build_manifest(snap)["findings"]
    assert "volume_min_off_step_grid" in findings
    assert "volume_off_step_grid" in findings
    snap = _snapshot()  # on-grid volume, off-grid min still named
    snap["symbol"].update(volume_min=0.015, volume_step=0.01)
    findings = build_manifest(snap)["findings"]
    assert "volume_min_off_step_grid" in findings
    assert "volume_off_step_grid" not in findings
    snap = _snapshot()  # on-grid min above the old origin still ready
    snap["symbol"].update(volume_min=0.02, volume_step=0.01)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]


def test_verify_mixed_type_extra_keys_named_not_crash():
    manifest = build_manifest(_snapshot())
    manifest[1] = "x"
    manifest["zzz"] = "y"
    result = verify_manifest(manifest)  # must not raise
    assert not result["ok"]
    assert "manifest_field_extra:1" in result["findings"]
    assert "manifest_field_extra:zzz" in result["findings"]
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["verdict"] = []  # unhashable verdict named, not crash
    result = verify_manifest(forged)
    assert not result["ok"] and "verdict_unknown" in result["findings"]
    forged = copy.deepcopy(build_manifest(_snapshot()))
    forged["inputs"] = {1: "x", "zzz": "y"}
    result = verify_manifest(forged)  # must not raise
    assert not result["ok"]


def test_script_now_stale_verify_exits_3(tmp_path):
    import json
    import subprocess
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "placement_risk.py"
    ready = build_manifest(_snapshot())
    path = tmp_path / "ready.json"
    path.write_text(json.dumps(ready))
    later = (datetime.now(timezone.utc)
             + timedelta(hours=2)).isoformat()
    run = subprocess.run([sys.executable, str(script), str(path),
                          "--verify", "--require-ready",
                          "--now", later],
                         capture_output=True, text=True)
    assert run.returncode == 3, run.stdout
    assert "snapshot_expired_at_verify" in \
        json.loads(run.stdout)["findings"]
