"""Book-risk aggregation evidence: whole-book arithmetic, recomputable."""
import copy
import json
import subprocess
import sys
from pathlib import Path

from goldenswing.execution.book_risk import build_manifest, verify_manifest


def _leg(**over):
    leg = {"id": "p1", "symbol": "XAUUSD", "side": "long",
           "playbook": "breakout", "entry": 3700.0, "stop": 3690.0,
           "volume": 0.02, "tick_size": 0.01, "tick_value": 1.0,
           "margin": 20.0, "contract_size": 100.0}
    leg.update(over)
    return leg


def _snapshot():
    return {
        "account": {"environment": "demo", "balance": 10000.0,
                    "equity": 10000.0, "margin_used": 50.0,
                    "margin_free": 9950.0},
        "positions": [
            _leg(),  # risk 10/0.01*1*0.02 = 20
            _leg(id="p2", symbol="EURUSD", side="short",
                 playbook="mean_reversion", entry=1.1000, stop=1.1050,
                 volume=0.10, tick_size=0.00001, tick_value=1.0,
                 margin=30.0, contract_size=100000.0),  # risk 50
        ],
        "pending": [
            _leg(id="o1", kind="limit", entry=3680.0, stop=3670.0,
                 volume=0.01, margin=10.0),  # risk 10
        ],
        "limits": {"max_committed_risk_pct": 0.05,
                   "max_symbol_risk_pct": 0.03,
                   "max_direction_risk_pct": 0.04,
                   "max_playbook_risk_pct": 0.03,
                   "max_concentration_share": 0.80,
                   "max_margin_usage_pct": 0.50,
                   "max_positions": 6},
    }


def test_ready_aggregation_never_places_or_promotes():
    manifest = build_manifest(_snapshot())
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["counts"] == {"open": 2, "pending": 1, "total": 3,
                                  "unstopped": 0, "symbols": 2,
                                  "playbooks": 2}
    assert manifest["open_risk_money"] == 70.0
    assert manifest["pending_risk_money"] == 10.0
    assert manifest["committed_risk_money"] == 80.0
    assert manifest["committed_risk_pct_balance"] == 0.008
    assert manifest["committed_risk_is_lower_bound"] is False
    assert manifest["placed"] is False
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    assert verify_manifest(manifest)["ok"]


def test_per_symbol_direction_playbook_exposure():
    manifest = build_manifest(_snapshot())
    xau = manifest["per_symbol"]["XAUUSD"]
    assert (xau["count"], xau["open_count"], xau["pending_count"]) \
        == (2, 1, 1)
    assert xau["gross_risk_money"] == 30.0
    assert xau["share_of_committed"] == 0.375
    assert manifest["per_direction"]["long"]["gross_risk_money"] == 30.0
    assert manifest["per_direction"]["short"]["gross_risk_money"] == 50.0
    assert manifest["per_direction"]["short"]["net_risk_money"] == -50.0
    assert manifest["directional_imbalance"] == 0.25
    assert manifest["per_playbook"]["breakout"]["gross_risk_money"] \
        == 30.0
    assert manifest["per_playbook"]["mean_reversion"][
        "gross_risk_money"] == 50.0


def test_concentration_hhi_and_margin_projection():
    manifest = build_manifest(_snapshot())
    conc = manifest["concentration"]
    assert conc["largest_symbol"] == "EURUSD"
    assert conc["largest_symbol_share"] == 0.625
    # 0.625^2 + 0.375^2 = 0.53125; effective symbols = 1/0.53125.
    assert conc["symbol_risk_hhi"] == 0.53125
    assert conc["effective_symbols"] == round(1 / 0.53125, 6)
    margin = manifest["margin"]
    assert margin["open_leg_margin_sum"] == 50.0
    assert margin["pending_margin_if_filled"] == 10.0
    assert margin["projected_margin_used"] == 60.0
    assert margin["margin_usage_pct_equity"] == 0.005
    assert margin["reconciliation_delta"] == 0.0
    assert manifest["notional_complete"] is True
    assert manifest["gross_notional_money"] == \
        3700 * 0.02 * 100 + 1.1 * 0.10 * 100000 + 3680 * 0.01 * 100


def test_worst_case_is_correlation_naive_no_netting_credit():
    snap = _snapshot()
    # Hedge leg on XAUUSD: gross must add, never net against the long.
    snap["positions"].append(_leg(
        id="p3", side="short", entry=3710.0, stop=3720.0,
        volume=0.02, margin=20.0))
    snap["account"].update(margin_used=70.0, margin_free=9930.0)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["per_symbol"]["XAUUSD"]["gross_risk_money"] == 50.0
    assert manifest["per_symbol"]["XAUUSD"]["net_risk_money"] == 10.0
    worst = manifest["worst_case"]
    assert worst["model"] == "correlation_naive_all_stops_hit"
    assert worst["correlation_model"] == "none"
    assert worst["diversification_credit_money"] == 0.0
    assert worst["netting_credit_money"] == 0.0
    assert "gaps_beyond_stops" in worst["excludes"]
    assert worst["all_stops_hit_money"] == \
        manifest["committed_risk_money"] == 100.0


def test_unstopped_leg_blocks_and_committed_is_lower_bound():
    snap = _snapshot()
    snap["positions"][0]["stop"] = None
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "unstopped_legs:1" in manifest["findings"]
    assert manifest["counts"]["unstopped"] == 1
    assert manifest["committed_risk_is_lower_bound"] is True
    assert manifest["worst_case"]["is_lower_bound"] is True
    # Quantified legs only: 50 open short + 10 pending, never a
    # fabricated zero presented as the unstopped leg's true risk.
    assert manifest["committed_risk_money"] == 60.0
    assert manifest["per_symbol"]["XAUUSD"]["unstopped_count"] == 1


def test_limits_block_committed_symbol_playbook_concentration():
    snap = _snapshot()
    snap["limits"]["max_committed_risk_pct"] = 0.005  # cap 50 < 80
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("committed_risk_above_limit")
               for f in findings)
    snap = _snapshot()
    snap["limits"].update(max_symbol_risk_pct=0.004,
                          max_playbook_risk_pct=0.004,
                          max_direction_risk_pct=0.004,
                          max_concentration_share=0.50)
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("symbol_risk_above_limit:EURUSD")
               for f in findings)
    assert any(f.startswith("playbook_risk_above_limit:mean_reversion")
               for f in findings)
    assert any(f.startswith("direction_risk_above_limit:short")
               for f in findings)
    assert any(f.startswith("concentration_above_limit:EURUSD")
               for f in findings)


def test_margin_slots_and_projected_fill_block():
    snap = _snapshot()
    snap["account"].update(margin_used=6000.0, margin_free=4000.0)
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("margin_usage_above_limit")
               for f in findings)
    snap = _snapshot()
    snap["pending"][0]["margin"] = 6000.0  # fills past the usage cap
    findings = build_manifest(snap)["findings"]
    assert any(f.startswith("projected_margin_usage_above_limit")
               for f in findings)
    snap = _snapshot()
    snap["limits"]["max_positions"] = 2
    assert "positions_above_limit:3/2" in \
        build_manifest(snap)["findings"]


def test_invalid_duplicate_wrong_side_and_missing_playbook_named():
    snap = _snapshot()
    snap["positions"][1].update(id="p1", stop=1.0900)  # short, below
    snap["pending"][0].pop("playbook")
    snap["pending"][0]["kind"] = "market"
    findings = build_manifest(snap)["findings"]
    assert "duplicate_leg_id:'p1'" in findings
    assert any("stop_wrong_side" in f for f in findings)
    assert any("playbook_missing" in f for f in findings)
    assert any("kind_unknown" in f for f in findings)


def test_empty_declared_book_ready_missing_book_blocked():
    snap = _snapshot()
    snap.update(positions=[], pending=[])
    snap["account"].update(margin_used=0.0, margin_free=10000.0)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["committed_risk_money"] == 0.0
    assert manifest["concentration"]["largest_symbol"] is None
    assert manifest["gross_notional_money"] is None
    assert manifest["notional_complete"] is False
    manifest = build_manifest({})
    assert manifest["verdict"] == "blocked"
    assert "positions_not_list" in manifest["findings"]
    assert "pending_not_list" in manifest["findings"]
    assert "account_not_object" in manifest["findings"]


def test_tamper_promotion_and_credit_forgery_named():
    manifest = build_manifest(_snapshot())
    forged = copy.deepcopy(manifest)
    forged["promotion_authorized"] = True
    result = verify_manifest(forged)
    assert not result["ok"]
    assert "promotion_claimed" in result["findings"]
    assert "manifest_hash_mismatch" in result["findings"]
    forged = copy.deepcopy(manifest)
    forged["worst_case"]["diversification_credit_money"] = 40.0
    forged["worst_case"]["all_stops_hit_money"] = 40.0
    findings = verify_manifest(forged)["findings"]
    assert "worst_case_credit_claimed" in findings
    assert "worst_case_not_committed_sum" in findings


def test_cli_without_snapshot_is_honest_blocked():
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "book_risk.py"
    run = subprocess.run([sys.executable, str(script),
                          "--require-ready"],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 3, run.stderr
    manifest = json.loads(run.stdout)
    assert manifest["verdict"] == "blocked"
    assert "positions_not_list" in manifest["findings"]
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
