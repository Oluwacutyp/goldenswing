"""Retention planner proof: protections/index gate, never deletes.

A forged archive of live-shaped bundles can plan complete --
the stated honesty bound, tested here so nobody upgrades the
claim.  Live proof remains the host run, demo first, kept.
"""
import copy
import hashlib
import hmac
import json
import os
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.terminal_evidence import build_manifest
from goldenswing.execution.terminal_snapshot import (
    capture_snapshot, produce_manifest)
from goldenswing.execution.terminal_snapshot_archive import (
    build_archive_index)
from goldenswing.execution.terminal_snapshot_retention import (
    normalize_policy, plan_retention, verify_retention_plan)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
KEY = "test-identity-key-0123456789abcdef"  # >= 32 bytes
ROOT = Path(__file__).resolve().parents[1]
POLICY = {"max_age_seconds": 7 * 86400}

Terminal = namedtuple("Terminal", "connected build")
Account = namedtuple(
    "Account",
    "login server balance equity margin_free currency trade_mode")
Symbol = namedtuple(
    "Symbol",
    "name digits point volume_min volume_max volume_step "
    "trade_mode filling_mode trade_stops_level trade_freeze_level")
Tick = namedtuple("Tick", "bid ask time")
Position = namedtuple(
    "Position", "ticket symbol type volume price_open sl tp magic")


class FakeMT5:
    __name__ = "MetaTrader5"  # spoof attempt: still fake

    def __init__(self, at, **over):
        self.terminal = over.get("terminal", Terminal(True, 4755))
        self.account = over.get("account", Account(
            123456, "Broker-Demo", 10000.0, 10010.0, 9990.0,
            "USD", 0))
        self.symbol = over.get(
            "symbol", Symbol("XAUUSD", 2, 0.01, 0.01, 50.0, 0.01,
                             4, 2, 0, 0))
        self.tick = over.get(
            "tick", Tick(2650.10, 2650.40, at.timestamp() - 30))
        self.positions = over.get("positions", (
            Position(11, "XAUUSD", 0, 0.01, 2640.0, 0.0, 0.0, 7),))
        self.orders = over.get("orders", ())

    def initialize(self, **kw):
        return True

    def shutdown(self):
        return None

    def terminal_info(self):
        return self.terminal

    def account_info(self):
        return self.account

    def symbol_info(self, symbol):
        return self.symbol

    def symbol_select(self, symbol, enable):
        return True

    def symbol_info_tick(self, symbol):
        return self.tick

    def positions_get(self):
        return self.positions

    def orders_get(self):
        return self.orders

    def last_error(self):
        return (1, "ok")


def bundle(at=NOW, fake=None, with_snapshot=False,
           symbol_name="XAUUSD", **kw):
    result = produce_manifest(fake or FakeMT5(at),
                              symbol=symbol_name,
                              identity_key=KEY, now=at, **kw)
    kept = {"manifest": result["manifest"],
            "receipt": result["receipt"]}
    if with_snapshot:
        kept["snapshot"] = result["snapshot"]
    return kept


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


# Receipt binding fields are excluded from receipt_hash
# (predecessor #15 bound pair); the manifest binds back via
# producer_receipt_hash and the receipt carries manifest_hash /
# manifest_binding_hash / receipt_binding_hmac.
_RECEIPT_BINDING_KEYS = {"manifest_hash", "manifest_binding_hash",
                         "receipt_binding_hmac", "key_id",
                         "receipt_binding_version"}


def _receipt_hash(receipt):
    return _hash({k: v for k, v in receipt.items()
                  if k != "receipt_hash"
                  and k not in _RECEIPT_BINDING_KEYS})


def forged_live(at, trade_mode=0, login=123456, server="Broker"):
    """Live-shaped bound pair built through predecessor APIs.

    Capture through the producer, declare the live source the
    fake cannot earn, then rebuild the manifest with
    ``build_manifest(producer_receipt_hash=...)`` and bind the
    receipt to it exactly as ``produce_manifest`` does.  Still
    a forgery -- fixture != live -- but in the current bound
    schema, so retention is tested against the real shapes.
    Demo and real share login/server and sit hours apart, so
    the demo is bound and within expiry for the first real.
    """
    fake = FakeMT5(at, account=Account(
        login, server, 10000.0, 10010.0, 9990.0, "USD",
        trade_mode))
    snapshot, receipt = capture_snapshot(fake, symbol="XAUUSD", now=at)
    snapshot["source"] = "live_terminal"
    receipt["source"] = "live_terminal"
    receipt["snapshot_hash"] = _hash(snapshot)
    receipt["receipt_hash"] = _receipt_hash(receipt)
    manifest = build_manifest(
        snapshot, now=at, identity_key=KEY,
        producer_receipt_hash=receipt["receipt_hash"])
    assert manifest["proof_level"] == "live_terminal", manifest
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    receipt["key_id"] = manifest.get("key_id")
    receipt["receipt_binding_version"] = \
        2 if receipt["key_id"] is not None else 1
    receipt["receipt_binding_hmac"] = hmac.new(
        KEY.encode(),
        f"goldenswing-terminal-receipt-binding-v2:{receipt['key_id']}:{receipt['receipt_hash']}"
        f":{manifest['manifest_hash']}".encode(),
        hashlib.sha256).hexdigest()
    return {"manifest": manifest, "receipt": receipt,
            "snapshot": snapshot}


def paths_for(bundles):
    """Index labels parallel to bundles, as the archive binds."""
    return [f"bundle-{i}.json" for i in range(len(bundles))]


def indexed(bundles, last_capture, plan_now, policy=None):
    index = build_archive_index(
        bundles, created_at=last_capture + timedelta(hours=1),
        identity_key=KEY, bundle_paths=paths_for(bundles))
    return plan_retention(bundles, index=index, now=plan_now,
                          policy=policy or POLICY,
                          identity_key=KEY,
                          bundle_paths=paths_for(bundles)), index


def demo_real_middle():
    """First demo, prunable middle demo, latest demo, first real."""
    return [forged_live(NOW, 0),
            forged_live(NOW + timedelta(hours=1), 0),
            forged_live(NOW + timedelta(hours=2), 0),
            forged_live(NOW + timedelta(hours=3), 2)]


def test_protections_and_actionable_candidate_never_deleted():
    bundles = demo_real_middle()
    plan, _ = indexed(bundles, NOW + timedelta(hours=3),
                      NOW + 30 * DAY)
    assert plan["status"] == "complete" and plan["ok"] is True
    assert plan["deleted"] is False
    assert plan["execution"]["refusal"] == \
        "retention_planner_never_deletes"
    first, middle, latest_demo, real = plan["entries"]
    assert first["classification"] == "protected"
    assert "first_complete_live_demo" in first["reasons"]
    assert real["classification"] == "protected"
    assert "first_real_live_bundle" in real["reasons"]
    assert "latest_per_environment" in real["reasons"]
    assert latest_demo["classification"] == "protected"
    assert "latest_per_environment" in latest_demo["reasons"]
    assert middle["classification"] == "prune_candidate"
    assert middle["bundle_path"] == "bundle-1.json"
    assert middle["actionable"] is True
    assert middle["deleted"] is False
    assert plan["counts"] == {
        "protected": 3, "keep": 0, "prune_candidate": 1,
        "actionable_prune_candidate": 1}
    assert len(bundles) == 4  # planner deleted nothing
    assert "Broker" not in repr(plan)
    assert plan["live_allowed"] is False
    assert plan["promotion_authorized"] is False
    assert plan["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert plan["capture_authenticity_proven"] is False
    assert "capture_authenticity_owed" in plan["owed"]


def test_after_prune_simulation_chronology_and_anchors():
    bundles = demo_real_middle()
    plan, _ = indexed(bundles, NOW + timedelta(hours=3),
                      NOW + 30 * DAY)
    after = plan["after_prune"]
    assert after["simulated"] is True
    assert after["remaining_count"] == 3
    assert after["demo_first_chronology_preserved"] is True
    assert after["simulated_audit"]["status"] == "complete"
    assert after["simulated_audit"]["demo_first"]["satisfied"] \
        is True
    assert after["first_complete_live_demo_hash"] in \
        after["remaining_bundle_hashes"]
    assert after["first_real_live_bundle_hash"] in \
        after["remaining_bundle_hashes"]
    assert after["continuity_anchors"]["demo"]["remaining"] == 2
    assert after["continuity_anchors"]["real"]["remaining"] == 1
    assert after["index_rebuild_owed"] is True
    assert "rebuild_archive_index_after_prune" in \
        after["owner_actions"]
    assert "index_rebuild_owed_after_prune" in plan["owed"]
    assert "owner_execution_owed" in plan["owed"]


def test_index_missing_or_mismatch_candidates_not_actionable():
    bundles = demo_real_middle()
    plan = plan_retention(bundles, now=NOW + 30 * DAY,
                          policy=POLICY, identity_key=KEY)
    assert plan["status"] == "blocked"
    assert "index_missing_candidates_not_actionable" in \
        plan["blocked_findings"]
    candidate = plan["entries"][1]
    assert candidate["classification"] == "prune_candidate"
    assert candidate["actionable"] is False
    # Tampered index: same candidate named, never actionable.
    _, index = indexed(bundles, NOW + timedelta(hours=3),
                       NOW + 30 * DAY)
    edited = copy.deepcopy(index)
    edited["entries"][1]["environment"] = "real"
    plan = plan_retention(bundles, index=edited,
                          now=NOW + 30 * DAY, policy=POLICY,
                          identity_key=KEY,
                          bundle_paths=paths_for(bundles))
    assert plan["status"] == "inconsistent"
    assert "index_mismatch_candidates_not_actionable" in \
        plan["blocked_findings"]
    assert plan["entries"][1]["actionable"] is False
    assert plan["counts"]["actionable_prune_candidate"] == 0


def test_inconsistent_bundle_protected_evidence_retained():
    bundles = demo_real_middle()
    bundles[1]["manifest"]["account"]["balance"] = 1.0
    plan = plan_retention(bundles, now=NOW + 30 * DAY,
                          policy=POLICY, identity_key=KEY)
    middle = plan["entries"][1]
    assert middle["status_at_capture"] == "inconsistent"
    assert middle["classification"] == "protected"
    assert "inconsistent_evidence_retained" in middle["reasons"]
    assert plan["status"] == "inconsistent"
    assert plan["counts"]["actionable_prune_candidate"] == 0


def test_legal_hold_and_unknown_hold_named():
    bundles = demo_real_middle()
    plan, index = indexed(bundles, NOW + timedelta(hours=3),
                          NOW + 30 * DAY)
    middle_hash = plan["entries"][1]["bundle_hash"]
    held = plan_retention(
        bundles, index=index, now=NOW + 30 * DAY,
        policy=dict(POLICY,
                    legal_hold_bundle_hashes=[middle_hash]),
        identity_key=KEY, bundle_paths=paths_for(bundles))
    assert held["status"] == "complete"
    assert held["entries"][1]["classification"] == "protected"
    assert "legal_hold" in held["entries"][1]["reasons"]
    assert held["counts"]["prune_candidate"] == 0
    assert held["after_prune"]["index_rebuild_owed"] is False
    unknown = plan_retention(
        bundles, index=index, now=NOW + 30 * DAY,
        policy=dict(POLICY,
                    legal_hold_bundle_hashes=["0" * 64]),
        identity_key=KEY, bundle_paths=paths_for(bundles))
    assert unknown["status"] == "blocked"
    assert any(f.startswith("legal_hold_hash_not_in_archive")
               for f in unknown["blocked_findings"])
    assert unknown["entries"][1]["actionable"] is False


def test_keep_minimum_and_latest_per_environment():
    bundles = [bundle(NOW + timedelta(hours=h)) for h in range(4)]
    plan, _ = indexed(
        bundles, NOW + timedelta(hours=3), NOW + 30 * DAY,
        policy=dict(POLICY, keep_minimum_per_environment=2,
                    keep_minimum_per_proof_level=2))
    classes = [e["classification"] for e in plan["entries"]]
    assert classes == ["prune_candidate", "prune_candidate",
                       "protected", "protected"]
    assert "keep_minimum_per_environment" in \
        plan["entries"][2]["reasons"]
    assert "latest_per_environment" in plan["entries"][3]["reasons"]
    assert plan["status"] == "complete"
    assert plan["after_prune"]["simulated_audit"]["status"] == \
        "complete"


def test_within_max_age_boundary_protected():
    plan_now = NOW + 30 * DAY
    bundles = [bundle(plan_now - 7 * DAY - timedelta(seconds=1)),
               bundle(plan_now - 7 * DAY),
               bundle(plan_now - timedelta(hours=1))]
    plan, _ = indexed(bundles, plan_now - timedelta(hours=1),
                      plan_now)
    assert plan["entries"][0]["classification"] == \
        "prune_candidate"
    assert plan["entries"][1]["classification"] == "protected"
    assert "within_max_age" in plan["entries"][1]["reasons"]
    assert plan["entries"][2]["classification"] == "protected"


def test_blocked_at_capture_is_keep_not_candidate():
    # Real live bundles with no preceding demo block at capture;
    # the middle one is neither first-real nor latest, and old
    # blocked evidence goes to owner review, not the prune list.
    bundles = [forged_live(NOW, 2),
               forged_live(NOW + timedelta(hours=1), 2),
               forged_live(NOW + timedelta(hours=2), 2)]
    plan = plan_retention(bundles, now=NOW + 30 * DAY,
                          policy=POLICY, identity_key=KEY)
    assert plan["entries"][0]["classification"] == "protected"
    assert "first_real_live_bundle" in plan["entries"][0]["reasons"]
    assert plan["entries"][1]["classification"] == "keep"
    assert any("owner_review" in r
               for r in plan["entries"][1]["reasons"])
    assert plan["entries"][2]["classification"] == "protected"


def test_duplicate_copy_candidate_named_not_actionable():
    kept = bundle(NOW)
    bundles = [kept, copy.deepcopy(kept),
               bundle(NOW + timedelta(hours=1))]
    plan = plan_retention(bundles, now=NOW + 30 * DAY,
                          policy=POLICY, identity_key=KEY)
    duplicates = [e for e in plan["entries"]
                  if "duplicate_bundle_copy" in e["reasons"]]
    assert len(duplicates) == 1
    assert duplicates[0]["classification"] == "prune_candidate"
    assert duplicates[0]["actionable"] is False
    assert plan["status"] in ("blocked", "inconsistent")


def test_policy_strict_validation():
    assert normalize_policy(POLICY) == {
        "max_age_seconds": 7 * 86400,
        "keep_minimum_per_environment": 1,
        "keep_minimum_per_proof_level": 1,
        "legal_hold_bundle_hashes": []}
    for bad in (None, [], {}, {"max_age_seconds": True},
                {"max_age_seconds": 0},
                {"max_age_seconds": -5},
                {"max_age_seconds": 1.5},
                {"max_age_seconds": "7d"},
                dict(POLICY, surprise=1),
                dict(POLICY, keep_minimum_per_environment=0),
                dict(POLICY, keep_minimum_per_proof_level=False),
                dict(POLICY, legal_hold_bundle_hashes="x"),
                dict(POLICY, legal_hold_bundle_hashes=["nope"]),
                dict(POLICY, legal_hold_bundle_hashes=[
                    "a" * 64, "a" * 64])):
        try:
            normalize_policy(bad)
            raise AssertionError(f"policy accepted: {bad!r}")
        except ValueError:
            pass
    try:
        plan_retention([], now=NOW, policy={"surprise": 1},
                       identity_key=KEY)
        raise AssertionError("bad policy planned")
    except ValueError as exc:
        assert "policy_unknown_keys" in str(exc)


def test_verify_roundtrip_and_blocked_plan_authentic():
    bundles = demo_real_middle()
    plan, index = indexed(bundles, NOW + timedelta(hours=3),
                          NOW + 30 * DAY)
    verdict = verify_retention_plan(
        plan, bundles, index=index, now=NOW + 31 * DAY,
        identity_key=KEY, bundle_paths=paths_for(bundles))
    assert verdict["status"] == "complete"
    assert verdict["ok"] is True
    assert verdict["recomputed_plan_hash"] == plan["plan_hash"]
    assert verdict["deleted"] is False
    # A plan made without an index is authentic but blocked.
    blocked_plan = plan_retention(bundles, now=NOW + 30 * DAY,
                                  policy=POLICY,
                                  identity_key=KEY)
    verdict = verify_retention_plan(
        blocked_plan, bundles, now=NOW + 31 * DAY,
        identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert any(f.startswith("plan_authentic_but_")
               for f in verdict["blocked_findings"])


def _rehashed_plan(plan):
    plan = copy.deepcopy(plan)
    plan["plan_hash"] = _hash(
        {k: v for k, v in plan.items() if k != "plan_hash"})
    return plan


def test_verify_tamper_and_forged_claims_named():
    bundles = demo_real_middle()
    plan, index = indexed(bundles, NOW + timedelta(hours=3),
                          NOW + 30 * DAY)
    # Reclassify the protected first demo, re-hash: still caught.
    forged = copy.deepcopy(plan)
    forged["entries"][0]["classification"] = "prune_candidate"
    forged["entries"][0]["actionable"] = True
    verdict = verify_retention_plan(
        _rehashed_plan(forged), bundles, index=index,
        now=NOW + 31 * DAY, identity_key=KEY,
        bundle_paths=paths_for(bundles))
    assert verdict["status"] == "inconsistent"
    assert "protected_entry_reclassified:entry_0" in \
        verdict["inconsistent_findings"]
    assert "prune_candidate_promoted_to_actionable:entry_0" in \
        verdict["inconsistent_findings"]
    # Forged deletion / live / promotion claims, re-hashed.
    for field, finding in (
            ("deleted", "plan_deleted_claimed"),
            ("live_allowed", "plan_live_allowed_claimed"),
            ("promotion_authorized", "plan_promotion_claimed")):
        forged = copy.deepcopy(plan)
        forged[field] = True
        verdict = verify_retention_plan(
            _rehashed_plan(forged), bundles, index=index,
            now=NOW + 31 * DAY, identity_key=KEY,
            bundle_paths=paths_for(bundles))
        assert verdict["status"] == "inconsistent"
        assert finding in verdict["inconsistent_findings"]
        assert verdict["live_allowed"] is False
        assert verdict["promotion_authorized"] is False
    # Promoting a candidate from a no-index plan is caught too.
    blocked_plan = plan_retention(bundles, now=NOW + 30 * DAY,
                                  policy=POLICY,
                                  identity_key=KEY)
    forged = copy.deepcopy(blocked_plan)
    forged["entries"][1]["actionable"] = True
    verdict = verify_retention_plan(
        _rehashed_plan(forged), bundles, now=NOW + 31 * DAY,
        identity_key=KEY)
    assert "prune_candidate_promoted_to_actionable:entry_1" in \
        verdict["inconsistent_findings"]
    # A different supplied policy does not verify this plan.
    verdict = verify_retention_plan(
        plan, bundles, index=index, now=NOW + 31 * DAY,
        policy={"max_age_seconds": 86400}, identity_key=KEY,
        bundle_paths=paths_for(bundles))
    assert verdict["status"] == "inconsistent"
    assert "plan_policy_mismatch" in \
        verdict["inconsistent_findings"]


def test_forged_archive_consistency_only_honesty_bound():
    # The bound, stated as a test: unkeyed hashes + self-declared
    # source cannot prove any bundle touched a terminal, and an
    # actionable plan over forged bundles authorizes no live use.
    bundles = demo_real_middle()
    plan, _ = indexed(bundles, NOW + timedelta(hours=3),
                      NOW + 30 * DAY)
    assert plan["status"] == "complete"
    assert "authenticity" in plan["honesty_bound"]
    assert plan["live_allowed"] is False
    assert plan["promotion_authorized"] is False


def test_empty_archive_blocked_no_candidates():
    plan = plan_retention([], now=NOW, policy=POLICY,
                          identity_key=KEY)
    assert plan["status"] == "blocked"
    assert "archive_empty" in plan["blocked_findings"]
    assert plan["counts"]["prune_candidate"] == 0
    assert plan["deleted"] is False
    json.dumps(plan)


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_retention.py"),
         *argv], capture_output=True, text=True, env=env)


def test_cli_plan_verify_exit_codes_and_no_delete(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    archive = tmp / "archive"
    archive.mkdir()
    past = NOW - 30 * DAY
    names = []
    for name, kept in (
            ("a-demo.json", forged_live(past, 0)),
            ("b-demo.json", forged_live(
                past + timedelta(hours=1), 0)),
            ("c-demo.json", forged_live(
                past + timedelta(hours=2), 0)),
            ("d-real.json", forged_live(
                past + timedelta(hours=3), 2))):
        (archive / name).write_text(json.dumps(kept))
        names.append(name)
    # Build the index through the archive CLI, as the owner would.
    index_path = archive / "index.json"
    run = subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_snapshot_archive.py"),
         "--archive-dir", str(archive), "--build-index",
         "--out", str(index_path)],
        capture_output=True, text=True,
        env=dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY))
    assert run.returncode == 0, run.stderr
    plan_path = archive / "retention-plan.json"
    run = _cli("plan", "--archive-dir", str(archive),
               "--index", str(index_path),
               "--max-age-seconds", str(7 * 86400),
               "--out", str(plan_path))
    assert run.returncode == 0, run.stderr
    plan = json.loads(plan_path.read_text())
    assert plan["status"] == "complete"
    assert plan["counts"]["actionable_prune_candidate"] == 1
    assert plan["deleted"] is False
    assert plan["entries"][1]["bundle_path"] == "b-demo.json"
    # Re-running over our own prior report inside the archive
    # dir is allowed; bundles/index there stay refused inputs.
    run = _cli("plan", "--archive-dir", str(archive),
               "--index", str(index_path),
               "--max-age-seconds", str(7 * 86400),
               "--out", str(plan_path))
    assert run.returncode == 0, run.stderr
    # Planning deleted nothing on disk.
    for name in names:
        assert (archive / name).exists()
    # The plan file inside the archive dir is not read as a bundle.
    run = _cli("verify", "--archive-dir", str(archive),
               "--index", str(index_path),
               "--plan", str(plan_path))
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["status"] == "complete"
    # No index: plan blocked exit 3, candidate not actionable.
    run = _cli("plan", "--archive-dir", str(archive),
               "--max-age-seconds", str(7 * 86400))
    assert run.returncode == 3
    assert json.loads(run.stdout)["counts"][
        "actionable_prune_candidate"] == 0
    # Tamper the plan: verify refuses named, exit 3.
    forged = json.loads(plan_path.read_text())
    forged["deleted"] = True
    forged_path = tmp / "forged-plan.json"
    forged_path.write_text(json.dumps(_rehashed_plan(forged)))
    run = _cli("verify", "--archive-dir", str(archive),
               "--index", str(index_path),
               "--plan", str(forged_path))
    assert run.returncode == 3
    assert "plan_deleted_claimed" in run.stdout
    # Usage errors exit 2: missing policy bound, bad bound,
    # duplicate JSON keys, NaN, symlink bundle, --delete flag.
    run = _cli("plan", "--archive-dir", str(archive))
    assert run.returncode == 2
    run = _cli("plan", "--archive-dir", str(archive),
               "--max-age-seconds", "0")
    assert run.returncode == 2
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("plan", "--bundle", str(bad),
               "--max-age-seconds", "60")
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    nan = tmp / "nan.json"
    nan.write_text('{"manifest": NaN}')
    run = _cli("plan", "--bundle", str(nan),
               "--max-age-seconds", "60")
    assert run.returncode == 2
    assert "nonfinite_json_constant" in run.stderr
    link = tmp / "link.json"
    try:
        link.symlink_to(archive / "a-demo.json")
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("plan", "--bundle", str(link),
                   "--max-age-seconds", "60")
        assert run.returncode == 2
    run = _cli("plan", "--archive-dir", str(archive),
               "--max-age-seconds", "60", "--delete")
    assert run.returncode == 2
    for name in names:
        assert (archive / name).exists()


def test_garbage_plan_and_archive_never_crash():
    for bundles, index in (
            ("not-a-list", None),
            ([None, 42, "x", {"manifest": []}], None),
            ([bundle(NOW)], "not-an-index"),
            ([bundle(NOW)], {"entries": "nope"}),
            ([{"manifest": {"captured_at": {"x": 1},
                            "account": [], "symbol": "x"},
              "receipt": []}], None)):
        plan = plan_retention(bundles, index=index,
                              now=NOW + 30 * DAY, policy=POLICY,
                              identity_key=KEY)
        assert plan["status"] in ("blocked", "inconsistent")
        assert plan["ok"] is False
        assert plan["deleted"] is False
        assert plan["counts"]["actionable_prune_candidate"] == 0
        json.dumps(plan, default=str)
    for garbage in (None, 42, "plan", [], {"entries": "nope"},
                    {"deleted": True, "live_allowed": True}):
        verdict = verify_retention_plan(
            garbage, [bundle(NOW)], now=NOW, identity_key=KEY)
        assert verdict["status"] == "inconsistent"
        assert verdict["ok"] is False
        json.dumps(verdict, default=str)
    # Mutation fuzz over a real archive + index + plan.
    import random
    rng = random.Random(20261226)
    base_bundles = demo_real_middle()
    base_plan, base_index = indexed(
        base_bundles, NOW + timedelta(hours=3), NOW + 30 * DAY)
    for _ in range(150):
        bundles = copy.deepcopy(base_bundles)
        index = copy.deepcopy(base_index)
        plan = copy.deepcopy(base_plan)
        target = rng.choice([bundles[0]["manifest"],
                             bundles[1]["receipt"],
                             index, index["entries"][0],
                             plan, plan["entries"][0]])
        key = rng.choice(list(target))
        target[key] = rng.choice(
            [None, 0, "x", [], {}, float("nan"), True])
        planned = plan_retention(
            bundles, index=index, now=NOW + 30 * DAY,
            policy=POLICY, identity_key=KEY,
            bundle_paths=paths_for(bundles))
        assert planned["status"] in (
            "complete", "blocked", "inconsistent")
        assert planned["deleted"] is False
        assert planned["live_allowed"] is False
        json.dumps(planned, default=str)
        assert "123456" not in repr(planned["findings"])
        verdict = verify_retention_plan(
            plan, base_bundles, index=base_index,
            now=NOW + 31 * DAY, identity_key=KEY,
            bundle_paths=paths_for(base_bundles))
        assert verdict["status"] in (
            "complete", "blocked", "inconsistent")
        assert verdict["deleted"] is False
        json.dumps(verdict, default=str)


def test_cli_garbage_json_named_exit2_never_traceback(
        tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    for name, text in (
            ("deep.json", "[" * 100_000 + "]" * 100_000),
            ("bigint.json", '{"manifest": ' + "9" * 100_000 + "}"),
            ("dup.json",
             '{"secret-shaped-key": 1, "secret-shaped-key": 2}')):
        bad = tmp / name
        bad.write_text(text)
        run = _cli("plan", "--bundle", str(bad),
                   "--max-age-seconds", "60")
        assert run.returncode == 2, (name, run.stderr)
        assert "Traceback" not in run.stderr
        assert ("malformed_json" in run.stderr
                or "duplicate_json_key" in run.stderr)
        assert "secret-shaped-key" not in run.stderr


def test_cli_out_never_destroys_evidence(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    bundle_path = tmp / "bundle.json"
    bundle_path.write_text(json.dumps(
        forged_live(datetime.now(timezone.utc), 0)))
    original = bundle_path.read_bytes()
    # --out equal to an explicit bundle: refused, untouched.
    run = _cli("plan", "--bundle", str(bundle_path),
               "--max-age-seconds", "60",
               "--out", str(bundle_path))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_input" in run.stderr
    assert bundle_path.read_bytes() == original
    # --out over an existing non-report: refused, untouched.
    victim = tmp / "victim.json"
    victim.write_text('{"schema": "not-a-report"}')
    run = _cli("plan", "--bundle", str(bundle_path),
               "--max-age-seconds", "60", "--out", str(victim))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_existing_non_report" in run.stderr
    assert victim.read_text() == '{"schema": "not-a-report"}'
    # Planted predictable <out>.tmp symlink is never followed.
    out = tmp / "plan.json"
    planted_victim = tmp / "planted-victim.json"
    planted_victim.write_text("evidence")
    try:
        (tmp / "plan.json.tmp").symlink_to(planted_victim)
        link = tmp / "link-out.json"
        link.symlink_to(victim)
    except (OSError, NotImplementedError):
        link = None
    run = _cli("plan", "--bundle", str(bundle_path),
               "--max-age-seconds", "60", "--out", str(out))
    assert run.returncode in (0, 3), run.stderr
    assert json.loads(out.read_text())["deleted"] is False
    assert planted_victim.read_text() == "evidence"
    # Re-running over our own prior report is allowed.
    run = _cli("plan", "--bundle", str(bundle_path),
               "--max-age-seconds", "60", "--out", str(out))
    assert run.returncode in (0, 3), run.stderr
    if link is not None:
        run = _cli("plan", "--bundle", str(bundle_path),
                   "--max-age-seconds", "60",
                   "--out", str(link))
        assert run.returncode == 2, run.stderr
        assert "out_is_symlink" in run.stderr
        assert victim.read_text() == '{"schema": "not-a-report"}'
