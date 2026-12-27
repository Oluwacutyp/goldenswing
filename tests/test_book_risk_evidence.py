"""Book-risk aggregation evidence: whole-book arithmetic, recomputable."""
import copy
from datetime import datetime, timedelta, timezone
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
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "account": {"environment": "demo", "account_id": "demo-1",
                    "balance": 10000.0, "equity": 10000.0,
                    "margin_used": 50.0, "margin_free": 9950.0},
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
                   "max_positions": 6,
                   "max_snapshot_age_seconds": 900},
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
    assert any(f.startswith("duplicate_leg_id:")
               for f in findings)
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


def _rehash(manifest):
    from goldenswing.execution.book_risk import _hash
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    return manifest


def test_forged_rehash_and_banana_verdict_fail_verify():
    forged = build_manifest(_snapshot())
    forged.update(verdict="banana", findings=[],
                  committed_risk_money=0.0, open_risk_money=0.0,
                  snapshot_hash="0" * 64, inputs_hash="0" * 64)
    forged["worst_case"]["all_stops_hit_money"] = 0.0
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert "verdict_unknown" in result["findings"]
    assert "inputs_hash_mismatch" in result["findings"]
    assert any(f.startswith("field_mismatch:")
               for f in result["findings"])


def test_verify_require_ready_blocked_exits_3(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "book_risk.py"
    blocked = tmp_path / "blocked.json"
    blocked.write_text(json.dumps(build_manifest({})))
    run = subprocess.run(
        [sys.executable, str(script), "--verify", "--require-ready",
         str(blocked)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 3, run.stdout + run.stderr
    malformed = tmp_path / "bad.json"
    malformed.write_text("{nope")
    run = subprocess.run(
        [sys.executable, str(script), "--verify", str(malformed)],
        capture_output=True, text=True, timeout=60)
    assert run.returncode == 3
    assert "Traceback" not in run.stderr


def test_margin_used_zero_cannot_evade_cap():
    snap = _snapshot()
    snap["positions"][0]["margin"] = 18000.0
    snap["positions"][1]["margin"] = 0.0
    snap["account"].update(margin_used=0.0, margin_free=10000.0)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert manifest["margin"]["effective_margin_used"] == 18000.0
    assert any("margin_reconciliation" in f
               for f in manifest["findings"])
    assert any("margin_usage_above_limit" in f
               for f in manifest["findings"])


def test_case_whitespace_and_suffix_variants_bucket_together():
    snap = _snapshot()
    snap["positions"][0].update(volume=0.03)  # risk 30
    snap["positions"][1].update(
        symbol="xauusd.m ", side="long", playbook="Breakout",
        entry=3700.0, stop=3690.0, volume=0.03, tick_size=0.01,
        margin=30.0)
    snap["pending"] = []
    snap["account"].update(margin_used=50.0, margin_free=9950.0)
    snap["limits"].update(max_symbol_risk_pct=0.004,
                          max_playbook_risk_pct=0.004,
                          max_committed_risk_pct=0.05)
    manifest = build_manifest(snap)
    assert list(manifest["per_symbol"]) == ["XAUUSD"]
    assert manifest["per_symbol"]["XAUUSD"]["gross_risk_money"] == 60.0
    assert any("symbol_risk_above_limit:XAUUSD" in f
               for f in manifest["findings"])
    assert any("playbook_risk_above_limit:breakout" in f
               for f in manifest["findings"])


def test_limits_embedded_and_policy_authoritative():
    snap = _snapshot()
    snap["limits"].update(max_committed_risk_pct=1.0,
                          max_positions=9999)
    manifest = build_manifest(snap)
    assert manifest["limits"]["max_committed_risk_pct"] == 1.0
    assert manifest["limits"]["max_positions"] == 9999
    assert manifest["limits_source"] == "declared_snapshot"
    assert manifest["verdict_scope"] == \
        "ready_vs_embedded_limits_only"
    policy = dict(_snapshot()["limits"], max_committed_risk_pct=0.005)
    manifest = build_manifest(snap, policy=policy)
    assert manifest["verdict"] == "blocked"
    assert manifest["limits_source"] == "external_policy"
    assert manifest["policy_hash"]
    # Provenance is not taken from embedded inputs: the policy must
    # be supplied again to verify an external-policy manifest.
    assert verify_manifest(manifest, policy=policy)["ok"]
    assert not verify_manifest(manifest)["ok"]


def test_stale_snapshot_and_missing_identity_block_and_expire():
    snap = _snapshot()
    snap["captured_at"] = (
        datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    snap["account"]["account_id"] = "foreign-9"
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert any(f.startswith("snapshot_stale:")
               for f in manifest["findings"])
    assert manifest["account_identity_hash"]
    assert "foreign-9" not in json.dumps(manifest)
    snap = _snapshot()
    snap["account"].pop("account_id")
    assert "account_identity_missing" in \
        build_manifest(snap)["findings"]
    ready = build_manifest(_snapshot())
    later = datetime.now(timezone.utc) + timedelta(hours=2)
    result = verify_manifest(ready, now=later)
    assert not result["ok"]
    assert "snapshot_expired_at_verify" in result["findings"]


def test_account_inconsistency_and_string_inf_block():
    snap = _snapshot()
    snap["account"].update(equity=200.0, margin_used=50.0,
                           margin_free=999999.0)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert manifest["committed_risk_pct_equity"] == 0.4
    assert any("margin_free_inconsistent" in f
               for f in manifest["findings"])
    assert any("committed_risk_above_limit" in f
               for f in manifest["findings"])
    snap = _snapshot()
    snap["account"]["balance"] = "1e999"
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert manifest["balance"] is None
    json.dumps(manifest, allow_nan=False)


def test_unhashable_and_malformed_fields_named_not_crash():
    snap = _snapshot()
    snap["positions"][0].update(id=[], side=[], symbol={})
    snap["pending"][0].update(kind=[], playbook=[])
    snap["account"]["environment"] = []
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert verify_manifest(manifest)["ok"]
    result = verify_manifest({"worst_case": ["x"], "inputs": []})
    assert not result["ok"]
    assert verify_manifest([])["ok"] is False


def test_snapshot_external_policy_claim_ignored_and_named(tmp_path):
    snap = _snapshot()
    snap["limits_source"] = "external_policy"
    snap["policy_hash"] = "deadbeef"
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert manifest["limits_source"] == "declared_snapshot"
    assert manifest["policy_hash"] is None
    assert "snapshot_limits_source_ignored" in manifest["findings"]
    assert "snapshot_policy_hash_ignored" in manifest["findings"]
    assert "deadbeef" not in json.dumps(manifest)
    assert verify_manifest(manifest)["ok"]
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    # A policy_hash alone, or a nonsense source, is likewise named.
    snap = _snapshot()
    snap["policy_hash"] = "deadbeef"
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "snapshot_policy_hash_ignored" in manifest["findings"]
    snap = _snapshot()
    snap["limits_source"] = "banana"
    manifest = build_manifest(snap)
    assert manifest["limits_source"] == "declared_snapshot"
    assert "snapshot_limits_source_ignored" in manifest["findings"]
    # CLI: the forged claim cannot pass --require-ready, and a real
    # external-policy manifest verifies only with --policy supplied.
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "book_risk.py"
    claimed = tmp_path / "claimed.json"
    snap = _snapshot()
    snap.update(limits_source="external_policy",
                policy_hash="deadbeef")
    claimed.write_text(json.dumps(snap))
    run = subprocess.run(
        [sys.executable, str(script), "--require-ready",
         str(claimed)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 3, run.stdout + run.stderr
    assert json.loads(run.stdout)["limits_source"] == \
        "declared_snapshot"
    policy = _snapshot()["limits"]
    policy_file = tmp_path / "policy.json"
    policy_file.write_text(json.dumps(policy))
    plain = tmp_path / "plain.json"
    plain.write_text(json.dumps(_snapshot()))
    run = subprocess.run(
        [sys.executable, str(script), "--policy", str(policy_file),
         str(plain)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    external = tmp_path / "external.json"
    external.write_text(run.stdout)
    assert json.loads(run.stdout)["limits_source"] == \
        "external_policy"
    run = subprocess.run(
        [sys.executable, str(script), "--verify", "--require-ready",
         str(external)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 3, run.stdout + run.stderr
    run = subprocess.run(
        [sys.executable, str(script), "--verify", "--require-ready",
         "--policy", str(policy_file), str(external)],
        capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr


def test_future_dated_snapshot_fails_verify_both_directions():
    base = datetime.now(timezone.utc)
    snap = _snapshot()
    snap["captured_at"] = base.isoformat()
    manifest = build_manifest(snap, now=base)
    assert manifest["verdict"] == "evidence_ready"
    # Verifying two hours "before" capture: captured and built are
    # both in the future beyond the small clock skew.
    result = verify_manifest(manifest, now=base - timedelta(hours=2))
    assert not result["ok"]
    assert "snapshot_captured_in_future_at_verify" in \
        result["findings"]
    assert "manifest_built_in_future_at_verify" in result["findings"]
    # Within the skew allowance verify still passes.
    assert verify_manifest(
        manifest, now=base - timedelta(seconds=30))["ok"]
    # Built-in-future alone: captured 60s before build, verify 120s
    # before build -- capture is inside skew, build is beyond it.
    snap = _snapshot()
    snap["captured_at"] = (base - timedelta(seconds=60)).isoformat()
    manifest = build_manifest(snap, now=base)
    result = verify_manifest(
        manifest, now=base - timedelta(seconds=120))
    assert not result["ok"]
    assert result["findings"] == [
        "manifest_built_in_future_at_verify"]


def test_symbol_canonicalisation_closed_no_split_no_overmerge():
    for symbol in ("XAU.USD", "XAU-USD", "XAU-EUR", "XAU/USD",
                   "XAU USD", "XAUUSDc", "XAUUSDx", "XAUUSDZZZ",
                   "XAUUSDc.m"):
        snap = _snapshot()
        snap["positions"][0]["symbol"] = symbol
        manifest = build_manifest(snap)
        assert manifest["verdict"] == "blocked", symbol
        assert "open[0]_symbol_noncanonical" in manifest["findings"]
        assert "XAU" not in manifest["per_symbol"]
        assert verify_manifest(manifest)["ok"]
    # XAU-USD and XAU-EUR must not over-merge into one ready bucket.
    snap = _snapshot()
    snap["positions"][0]["symbol"] = "XAU-USD"
    snap["positions"][1].update(
        symbol="XAU-EUR", side="long", entry=3700.0, stop=3690.0,
        volume=0.02, tick_size=0.01, margin=30.0)
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    # Explicit broker variants bucket with the canonical symbol, so
    # the per-symbol cap cannot be evaded by splitting the book.
    snap = _snapshot()
    snap["positions"][0].update(volume=0.03)  # XAUUSD risk 30
    snap["positions"][1].update(
        symbol="XAUUSDpro", side="long", entry=3700.0, stop=3690.0,
        volume=0.03, tick_size=0.01, margin=30.0)  # risk 30
    snap["pending"][0].update(symbol="XAUUSDm")  # risk 10
    snap["limits"].update(max_symbol_risk_pct=0.004,  # cap 40 < 70
                          max_playbook_risk_pct=0.05,
                          max_direction_risk_pct=0.05,
                          max_concentration_share=1.0)
    manifest = build_manifest(snap)
    assert list(manifest["per_symbol"]) == ["XAUUSD"]
    assert manifest["per_symbol"]["XAUUSD"]["gross_risk_money"] \
        == 70.0
    assert any("symbol_risk_above_limit:XAUUSD" in f
               for f in manifest["findings"])
    assert manifest["verdict"] == "blocked"
    for variant in ("xauusd.m", "XAUUSD_raw", "XAUUSD-pro",
                    "XAUUSD(m)", "xauusdm"):
        snap = _snapshot()
        snap["positions"][0]["symbol"] = variant
        manifest = build_manifest(snap)
        assert "XAUUSD" in manifest["per_symbol"], variant
        assert not any("symbol_noncanonical" in f
                       for f in manifest["findings"]), variant


def test_deep_nesting_named_not_crash(tmp_path):
    deep = {}
    cursor = deep
    for _ in range(3000):
        cursor["a"] = {}
        cursor = cursor["a"]
    snap = _snapshot()
    snap["note"] = deep
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "snapshot_too_deeply_nested" in manifest["findings"]
    assert verify_manifest(manifest)["ok"]
    result = verify_manifest({"inputs": deep, "verdict": "blocked"})
    assert not result["ok"]
    assert result["findings"] == ["manifest_too_deeply_nested"]
    script = Path(__file__).resolve().parents[1] / "scripts" / \
        "book_risk.py"
    deep_file = tmp_path / "deep.json"
    deep_file.write_text('{"a":' * 3000 + "1" + "}" * 3000)
    for argv in (["--require-ready", str(deep_file)],
                 ["--verify", str(deep_file)],
                 ["--require-ready", "--policy", str(deep_file),
                  str(deep_file)]):
        run = subprocess.run(
            [sys.executable, str(script)] + argv,
            capture_output=True, text=True, timeout=60)
        assert run.returncode == 3, run.stdout + run.stderr
        assert "Traceback" not in run.stderr
        assert "too_deeply_nested" in run.stdout
    # Beyond the JSON parser's own recursion limit the CLI still
    # fails closed with a named finding, not a traceback.
    parser_deep = tmp_path / "parser_deep.json"
    parser_deep.write_text('{"a":' * 20000 + "1" + "}" * 20000)
    run = subprocess.run(
        [sys.executable, str(script), "--verify", str(parser_deep)],
        capture_output=True, text=True, timeout=60)
    assert run.returncode == 3, run.stdout + run.stderr
    assert "Traceback" not in run.stderr
    assert "too_deeply_nested" in run.stdout


def test_raw_values_sanitised_and_long_duplicate_id_consistent():
    secret = "CRED-SECRET-12345"
    snap = _snapshot()
    snap["positions"][0]["note"] = secret
    snap["positions"][0]["side"] = secret
    snap["positions"][1][secret] = secret
    snap["account"]["note"] = secret
    snap["account"]["balance"] = secret
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert secret not in json.dumps(manifest)
    assert "open[0]_unknown_field" in manifest["findings"]
    assert "open[0]_side_unknown" in manifest["findings"]
    assert verify_manifest(manifest)["ok"]
    # A >10000-char duplicate leg id: named, bounded, and the
    # manifest verifies against itself instead of self-mismatching.
    snap = _snapshot()
    long_id = "x" * 10001
    snap["positions"][0]["id"] = long_id
    snap["positions"][1]["id"] = long_id
    manifest = build_manifest(snap)
    assert manifest["verdict"] == "blocked"
    assert "open[0]_id_too_long" in manifest["findings"]
    assert any(f.startswith("duplicate_leg_id:")
               for f in manifest["findings"])
    assert long_id not in json.dumps(manifest)
    assert verify_manifest(manifest)["ok"]
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
