"""Placement-risk evidence: arithmetic a reviewer can recompute."""
import copy

from goldenswing.execution.placement_risk import (
    build_manifest, verify_manifest)


def _snapshot():
    return {
        "intent": {"side": "long", "kind": "limit", "entry": 3700.0,
                   "stop": 3690.0, "target": 3720.0, "volume": 0.02},
        "account": {"environment": "demo", "balance": 10000.0,
                    "equity": 10000.0, "margin_free": 9000.0},
        "symbol": {"name": "XAUUSD", "point": 0.01, "tick_size": 0.01,
                   "tick_value": 1.0, "volume_min": 0.01,
                   "volume_max": 50.0, "volume_step": 0.01,
                   "trade_stops_level": 0, "trade_freeze_level": 0,
                   "margin_per_lot": 1000.0},
        "tick": {"bid": 3710.0, "ask": 3710.3},
        "book": {"open_risk_money": 50.0, "pending_risk_money": 25.0,
                 "unstopped_count": 0, "slots_used": 1},
        "limits": {"max_risk_pct": 0.01, "max_open_risk_pct": 0.05,
                   "max_positions": 4, "max_spread_points": 100},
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
    snap["book"].update(open_risk_money=480.0, unstopped_count=1,
                        slots_used=4)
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
