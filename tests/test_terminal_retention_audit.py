"""Retention audit proof: prune matches plan exactly, read-only.

A forged archive of live-shaped bundles can plan complete --
the stated honesty bound, tested here so nobody upgrades the
claim.  Live proof remains the host run, demo first, kept.
"""
import copy
import hashlib
import json
import os
import subprocess
import sys
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_retention_audit import (
    audit_retention, verify_retention_audit)
from goldenswing.execution.terminal_snapshot_archive import (
    build_archive_index)
from goldenswing.execution.terminal_snapshot_retention import (
    normalize_policy, plan_retention, verify_retention_plan)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
KEY = "test-identity-key"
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


def rehash(kept):
    kept = copy.deepcopy(kept)
    if "snapshot" in kept:
        kept["receipt"]["snapshot_hash"] = _hash(kept["snapshot"])
    manifest = kept["manifest"]
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    receipt = kept["receipt"]
    receipt["receipt_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "receipt_hash"})
    return kept


def forged_live(at, trade_mode=0, login=123456, server="Broker"):
    fake = FakeMT5(at, account=Account(
        login, server, 10000.0, 10010.0, 9990.0, "USD",
        trade_mode))
    kept = bundle(at, fake, with_snapshot=True)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    return rehash(kept)


def indexed(bundles, last_capture, plan_now, policy=None):
    index = build_archive_index(
        bundles, created_at=last_capture + timedelta(hours=1),
        identity_key=KEY)
    return plan_retention(bundles, index=index, now=plan_now,
                          policy=policy or POLICY,
                          identity_key=KEY), index


def demo_real_middle():
    """First demo, prunable middle demo, latest demo, first real."""
    return [forged_live(NOW, 0),
            forged_live(NOW + timedelta(hours=1), 0),
            forged_live(NOW + timedelta(hours=2), 0),
            forged_live(NOW + timedelta(hours=3), 2)]


PLAN_NOW = NOW + 30 * DAY
AUDIT_NOW = NOW + 31 * DAY


def scenario():
    """Plan over demo/middle/latest/real; middle is the candidate."""
    bundles = demo_real_middle()
    plan, before_index = indexed(
        bundles, NOW + timedelta(hours=3), PLAN_NOW)
    assert plan["status"] == "complete"
    remaining = [bundles[0], bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        remaining, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    return bundles, plan, before_index, remaining, rebuilt


def audit(plan, before, current, before_index, current_index,
          **kw):
    return audit_retention(
        plan, before, current, before_index=before_index,
        current_index=current_index, now=AUDIT_NOW,
        identity_key=KEY, **kw)


def _rehash_receipt(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["audit_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "audit_hash"})
    return receipt


def _rehash_plan(plan):
    plan = copy.deepcopy(plan)
    plan["plan_hash"] = _hash(
        {k: v for k, v in plan.items() if k != "plan_hash"})
    return plan


def test_executed_exact_complete_rebuild_and_chronology():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    receipt = audit(plan, bundles, remaining, before_index, rebuilt)
    assert receipt["status"] == "complete" and receipt["ok"] is True
    assert receipt["phase"] == "executed_exact"
    candidate = plan["entries"][1]["bundle_hash"]
    assert receipt["expected_prune_bundle_hashes"] == [candidate]
    assert receipt["observed_pruned_bundle_hashes"] == [candidate]
    assert receipt["added_bundle_hashes"] == []
    assert receipt["counts"]["candidates_remaining"] == 0
    assert receipt["index"]["rebuild_verified"] is True
    assert receipt["index"]["rebuild_created_after_plan"] is True
    assert receipt["chronology"]["preserved_post_prune"] is True
    assert receipt["chronology"]["demo_first_satisfied"] is True
    assert receipt["chronology"]["remaining_matches_simulation"] \
        is True
    anchors = receipt["protected_anchors"]
    assert anchors["first_complete_live_demo_present"] is True
    assert anchors["first_real_live_bundle_present"] is True
    assert anchors["protected_all_present"] is True
    assert receipt["plan_verify"]["status"] == "complete"
    assert receipt["current_archive"]["status"] == "complete"
    assert receipt["deleted"] is False
    assert receipt["execution"]["refusal"] == \
        "retention_audit_never_deletes"
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False
    assert "Broker" not in repr(receipt)
    assert len(bundles) == 4 and len(remaining) == 3
    verdict = verify_retention_audit(
        receipt, plan, bundles, remaining,
        before_index=before_index, current_index=rebuilt,
        now=AUDIT_NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "complete" and verdict["ok"] is True
    assert verdict["recomputed_audit_hash"] == receipt["audit_hash"]


def test_not_yet_pruned_blocked_never_complete():
    bundles, plan, before_index, _, _ = scenario()
    receipt = audit(plan, bundles, bundles, before_index,
                    before_index)
    assert receipt["status"] == "blocked" and receipt["ok"] is False
    assert receipt["phase"] == "not_executed"
    assert "prune_not_yet_executed" in receipt["blocked_findings"]
    assert "owner_execution_owed" in receipt["owed"]
    assert "index_rebuild_owed_after_prune" in receipt["owed"]
    assert receipt["observed_pruned_bundle_hashes"] == []
    assert receipt["counts"]["candidates_remaining"] == 1
    # Authentic blocked receipt verifies blocked, never upgraded.
    verdict = verify_retention_audit(
        receipt, plan, bundles, bundles,
        before_index=before_index, current_index=before_index,
        now=AUDIT_NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["receipt_status"] == "blocked"
    assert any(f.startswith("receipt_authentic_but_blocked")
               for f in verdict["blocked_findings"])


def test_partial_prune_blocked_with_fraction():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(hours=1), 0),
               forged_live(NOW + timedelta(hours=2), 0),
               forged_live(NOW + timedelta(hours=3), 0),
               forged_live(NOW + timedelta(hours=4), 2)]
    plan, before_index = indexed(
        bundles, NOW + timedelta(hours=4), PLAN_NOW)
    assert plan["counts"]["actionable_prune_candidate"] == 2
    current = [bundles[0], bundles[2], bundles[3], bundles[4]]
    rebuilt = build_archive_index(
        current, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    receipt = audit(plan, bundles, current, before_index, rebuilt)
    assert receipt["status"] == "blocked"
    assert receipt["phase"] == "partially_executed"
    assert "prune_partially_executed:1/2" in \
        receipt["blocked_findings"]
    assert receipt["counts"]["candidates_remaining"] == 1
    assert receipt["index"]["rebuild_verified"] is False


def test_protected_anchor_pruned_inconsistent_chronology_named():
    bundles, plan, before_index, _, _ = scenario()
    # Owner pruned the candidate AND the first complete live demo.
    current = [bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        current, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    receipt = audit(plan, bundles, current, before_index, rebuilt)
    assert receipt["status"] == "inconsistent"
    assert receipt["phase"] == "pruned_beyond_plan"
    demo_hash = plan["entries"][0]["bundle_hash"]
    assert f"protected_bundle_missing:{demo_hash}" in \
        receipt["inconsistent_findings"]
    assert f"first_complete_live_demo_missing:{demo_hash}" in \
        receipt["inconsistent_findings"]
    assert "demo_first_chronology_broken_post_prune" in \
        receipt["inconsistent_findings"]
    assert receipt["chronology"]["preserved_post_prune"] is False
    assert receipt["counts"]["protected_missing"] == 1


def test_legal_hold_missing_inconsistent():
    bundles, plan, before_index, _, _ = scenario()
    middle_hash = plan["entries"][1]["bundle_hash"]
    held = plan_retention(
        bundles, index=before_index, now=PLAN_NOW,
        policy=dict(POLICY,
                    legal_hold_bundle_hashes=[middle_hash]),
        identity_key=KEY)
    assert held["counts"]["prune_candidate"] == 0
    current = [bundles[0], bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        current, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    receipt = audit(held, bundles, current, before_index, rebuilt)
    assert receipt["status"] == "inconsistent"
    assert f"legal_hold_missing:{middle_hash}" in \
        receipt["inconsistent_findings"]
    assert receipt["protected_anchors"][
        "legal_holds_all_present"] is False
    assert receipt["counts"]["legal_holds_missing"] == 1


def test_no_candidates_nothing_pruned_complete():
    bundles, plan, before_index, _, _ = scenario()
    middle_hash = plan["entries"][1]["bundle_hash"]
    held = plan_retention(
        bundles, index=before_index, now=PLAN_NOW,
        policy=dict(POLICY,
                    legal_hold_bundle_hashes=[middle_hash]),
        identity_key=KEY)
    receipt = audit(held, bundles, bundles, before_index,
                    before_index)
    assert receipt["status"] == "complete"
    assert receipt["phase"] == "no_candidates"
    assert receipt["index"]["rebuild_verified"] is True
    assert receipt["protected_anchors"][
        "legal_holds_all_present"] is True


def test_keep_bundle_missing_named():
    # Blocked-at-capture middle real bundle is keep, not candidate.
    bundles = [forged_live(NOW, 2),
               forged_live(NOW + timedelta(hours=1), 2),
               forged_live(NOW + timedelta(hours=2), 2)]
    plan = plan_retention(bundles, now=PLAN_NOW, policy=POLICY,
                          identity_key=KEY)
    assert plan["entries"][1]["classification"] == "keep"
    current = [bundles[0], bundles[2]]
    receipt = audit_retention(
        plan, bundles, current, now=AUDIT_NOW, identity_key=KEY)
    keep_hash = plan["entries"][1]["bundle_hash"]
    assert receipt["status"] == "inconsistent"
    assert f"keep_bundle_missing:{keep_hash}" in \
        receipt["inconsistent_findings"]
    assert receipt["counts"]["keep_missing"] == 1


def test_prune_under_blocked_plan_inconsistent():
    bundles = demo_real_middle()
    plan = plan_retention(bundles, now=PLAN_NOW, policy=POLICY,
                          identity_key=KEY)
    assert plan["status"] == "blocked"
    assert plan["counts"]["actionable_prune_candidate"] == 0
    remaining = [bundles[0], bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        remaining, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    receipt = audit_retention(
        plan, bundles, remaining, current_index=rebuilt,
        now=AUDIT_NOW, identity_key=KEY)
    assert receipt["status"] == "inconsistent"
    assert "prune_executed_without_actionable_plan" in \
        receipt["inconsistent_findings"]
    assert receipt["phase"] == "executed_exact"  # set matched,
    # but the plan never authorized it: never blurred to complete.
    assert receipt["ok"] is False


def test_index_rebuild_missing_stale_or_predating_plan():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    missing = audit(plan, bundles, remaining, before_index, None)
    assert missing["status"] == "blocked"
    assert "index_rebuild_owed_after_prune" in \
        missing["blocked_findings"]
    assert missing["index"]["rebuild_verified"] is False
    stale = audit(plan, bundles, remaining, before_index,
                  before_index)
    assert stale["status"] == "inconsistent"
    assert "current_index_does_not_agree_with_remaining" in \
        stale["inconsistent_findings"]
    predating_index = build_archive_index(
        remaining, created_at=PLAN_NOW - DAY, identity_key=KEY)
    predating = audit(plan, bundles, remaining, before_index,
                      predating_index)
    assert predating["status"] == "blocked"
    assert "index_rebuild_predates_plan" in \
        predating["blocked_findings"]
    assert predating["index"]["rebuild_created_after_plan"] is False
    assert predating["index"]["rebuild_verified"] is False


def test_before_index_missing_blocks_recompute_not_inconsistent():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    receipt = audit_retention(
        plan, bundles, remaining, current_index=rebuilt,
        now=AUDIT_NOW, identity_key=KEY)
    assert receipt["status"] == "blocked"
    assert "before_index_missing_plan_recompute_owed" in \
        receipt["blocked_findings"]
    assert receipt["plan_verify"]["status"] == "blocked"


def test_added_bundle_since_plan_blocks_new_plan_owed():
    bundles, plan, before_index, remaining, _ = scenario()
    extra = forged_live(NOW + timedelta(hours=4), 0)
    current = remaining + [extra]
    rebuilt = build_archive_index(
        current, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    receipt = audit(plan, bundles, current, before_index, rebuilt)
    assert receipt["status"] == "blocked"
    assert receipt["phase"] == "executed_exact"
    assert any(f.startswith("unexpected_bundle_added_since_plan:")
               for f in receipt["blocked_findings"])
    assert "new_retention_plan_owed" in receipt["owed"]
    assert receipt["counts"]["added_since_plan"] == 1


def test_forged_plan_claims_inconsistent_in_audit():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    forged = copy.deepcopy(plan)
    forged["entries"][0]["classification"] = "prune_candidate"
    forged["entries"][0]["actionable"] = True
    receipt = audit(_rehash_plan(forged), bundles, remaining,
                    before_index, rebuilt)
    assert receipt["status"] == "inconsistent"
    assert any("protected_entry_reclassified:entry_0" in f
               for f in receipt["inconsistent_findings"])
    for field, finding in (
            ("deleted", "plan_deleted_claimed"),
            ("live_allowed", "plan_live_allowed_claimed"),
            ("promotion_authorized", "plan_promotion_claimed")):
        forged = copy.deepcopy(plan)
        forged[field] = True
        receipt = audit(_rehash_plan(forged), bundles, remaining,
                        before_index, rebuilt)
        assert receipt["status"] == "inconsistent"
        assert finding in receipt["inconsistent_findings"]
        assert receipt["live_allowed"] is False
        assert receipt["promotion_authorized"] is False
    # A different supplied policy does not verify this plan.
    receipt = audit(plan, bundles, remaining, before_index,
                    rebuilt, policy={"max_age_seconds": 86400})
    assert receipt["status"] == "inconsistent"
    assert any("plan_policy_mismatch" in f
               for f in receipt["inconsistent_findings"])


def test_forged_receipt_promotion_and_claims_named():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    blocked_receipt = audit(plan, bundles, bundles, before_index,
                            before_index)
    forged = copy.deepcopy(blocked_receipt)
    forged["status"] = "complete"
    forged["ok"] = True
    forged["phase"] = "executed_exact"
    forged["index"]["rebuild_verified"] = True
    forged["blocked_findings"] = []
    forged["findings"] = []
    verdict = verify_retention_audit(
        _rehash_receipt(forged), plan, bundles, bundles,
        before_index=before_index, current_index=before_index,
        now=AUDIT_NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "audit_status_promoted_to_complete_over_blocked" in \
        verdict["inconsistent_findings"]
    assert any(f.startswith("audit_phase_forged:")
               for f in verdict["inconsistent_findings"])
    assert "index_rebuild_claim_forged" in \
        verdict["inconsistent_findings"]
    good = audit(plan, bundles, remaining, before_index, rebuilt)
    for field, finding in (
            ("deleted", "receipt_deleted_claimed"),
            ("live_allowed", "receipt_live_allowed_claimed"),
            ("promotion_authorized", "receipt_promotion_claimed")):
        forged = copy.deepcopy(good)
        forged[field] = True
        verdict = verify_retention_audit(
            _rehash_receipt(forged), plan, bundles, remaining,
            before_index=before_index, current_index=rebuilt,
            now=AUDIT_NOW + DAY, identity_key=KEY)
        assert verdict["status"] == "inconsistent"
        assert finding in verdict["inconsistent_findings"]
        assert verdict["deleted"] is False


def test_audit_predates_plan_and_tampered_current_named():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    early = audit_retention(
        plan, bundles, remaining, before_index=before_index,
        current_index=rebuilt, now=PLAN_NOW - DAY,
        identity_key=KEY)
    assert early["status"] == "inconsistent"
    assert "audit_predates_plan" in early["inconsistent_findings"]
    tampered = copy.deepcopy(remaining)
    tampered[0]["manifest"]["account"]["balance"] = 1.0
    receipt = audit(plan, bundles, tampered, before_index, rebuilt)
    assert receipt["status"] == "inconsistent"
    assert any(f.startswith("current_archive:")
               for f in receipt["inconsistent_findings"])


def test_forged_archive_complete_is_consistency_only_honesty():
    # The bound, stated as a test: forged live-shaped bundles, a
    # matching prune and a rebuilt index audit complete without
    # any terminal.  Nobody may upgrade this claim.
    bundles, plan, before_index, remaining, rebuilt = scenario()
    receipt = audit(plan, bundles, remaining, before_index, rebuilt)
    assert receipt["status"] == "complete"
    assert "authenticity" in receipt["honesty_bound"]
    assert "who performed a deletion" in receipt["honesty_bound"]
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_retention_audit.py"),
         *argv], capture_output=True, text=True, env=env)


def test_cli_audit_verify_exit_codes_and_no_delete(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    real_now = datetime.now(timezone.utc)
    past = real_now - 30 * DAY
    bundles = [forged_live(past, 0),
               forged_live(past + timedelta(hours=1), 0),
               forged_live(past + timedelta(hours=2), 0),
               forged_live(past + timedelta(hours=3), 2)]
    before_dir = tmp / "before"
    current_dir = tmp / "current"
    before_dir.mkdir()
    current_dir.mkdir()
    names = ["a-demo.json", "b-demo.json", "c-demo.json",
             "d-real.json"]
    for name, kept in zip(names, bundles):
        (before_dir / name).write_text(json.dumps(kept))
    for name, kept in (("a-demo.json", bundles[0]),
                       ("c-demo.json", bundles[2]),
                       ("d-real.json", bundles[3])):
        (current_dir / name).write_text(json.dumps(kept))
    before_index = build_archive_index(
        bundles, created_at=past + timedelta(hours=4),
        identity_key=KEY)
    before_index_path = tmp / "before-index.json"
    before_index_path.write_text(json.dumps(before_index))
    plan = plan_retention(bundles, index=before_index,
                          now=real_now - DAY, policy=POLICY,
                          identity_key=KEY)
    assert plan["status"] == "complete"
    plan_path = tmp / "retention-plan.json"
    plan_path.write_text(json.dumps(plan))
    rebuilt = build_archive_index(
        [bundles[0], bundles[2], bundles[3]],
        created_at=real_now - timedelta(hours=12),
        identity_key=KEY)
    rebuilt_path = tmp / "current-index.json"
    rebuilt_path.write_text(json.dumps(rebuilt))
    receipt_path = current_dir / "retention-audit.json"
    common = ("--plan", str(plan_path),
              "--before-dir", str(before_dir),
              "--before-index", str(before_index_path))
    run = _cli("audit", *common, "--current-dir", str(current_dir),
               "--current-index", str(rebuilt_path),
               "--out", str(receipt_path))
    assert run.returncode == 0, run.stderr
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == "complete"
    assert receipt["phase"] == "executed_exact"
    assert receipt["deleted"] is False
    # Receipt inside the current dir is not read as a bundle.
    run = _cli("verify", *common, "--current-dir",
               str(current_dir), "--current-index",
               str(rebuilt_path), "--receipt", str(receipt_path))
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["status"] == "complete"
    # Not yet pruned: current == before, blocked exit 3.
    run = _cli("audit", *common, "--current-dir", str(before_dir),
               "--current-index", str(before_index_path))
    assert run.returncode == 3
    assert json.loads(run.stdout)["phase"] == "not_executed"
    # Forged receipt claiming deletion: verify refuses, exit 3.
    forged = copy.deepcopy(receipt)
    forged["deleted"] = True
    forged_path = tmp / "forged-receipt.json"
    forged_path.write_text(json.dumps(_rehash_receipt(forged)))
    run = _cli("verify", *common, "--current-dir",
               str(current_dir), "--current-index",
               str(rebuilt_path), "--receipt", str(forged_path))
    assert run.returncode == 3
    assert "receipt_deleted_claimed" in run.stdout
    # Usage errors exit 2: duplicate keys, NaN, symlink, --delete.
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("audit", "--plan", str(plan_path),
               "--before-bundle", str(bad),
               "--current-dir", str(current_dir))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    nan = tmp / "nan.json"
    nan.write_text('{"manifest": NaN}')
    run = _cli("audit", "--plan", str(plan_path),
               "--before-bundle", str(nan),
               "--current-dir", str(current_dir))
    assert run.returncode == 2
    assert "nonfinite_json_constant" in run.stderr
    link = tmp / "link.json"
    try:
        link.symlink_to(before_dir / "a-demo.json")
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("audit", "--plan", str(plan_path),
                   "--before-bundle", str(link),
                   "--current-dir", str(current_dir))
        assert run.returncode == 2
    run = _cli("audit", *common, "--current-dir",
               str(current_dir), "--delete")
    assert run.returncode == 2
    run = _cli("audit", *common, "--current-dir",
               str(current_dir), "--rotate")
    assert run.returncode == 2
    # The audit deleted/rewrote nothing on disk.
    for name in names:
        assert (before_dir / name).exists()
    for name in ("a-demo.json", "c-demo.json", "d-real.json"):
        assert (current_dir / name).exists()


def test_garbage_inputs_never_crash():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    for garbage_plan, before, current in (
            (None, bundles, remaining),
            (42, bundles, remaining),
            ("plan", bundles, remaining),
            ({"entries": "nope"}, bundles, remaining),
            ({"deleted": True, "live_allowed": True},
             bundles, remaining),
            (plan, "not-a-list", remaining),
            (plan, bundles, [None, 42, "x", {"manifest": []}]),
            (plan, [], [])):
        receipt = audit_retention(
            garbage_plan, before, current,
            before_index=before_index, current_index=rebuilt,
            now=AUDIT_NOW, identity_key=KEY)
        assert receipt["status"] in ("blocked", "inconsistent")
        assert receipt["ok"] is False
        assert receipt["deleted"] is False
        json.dumps(receipt, default=str)
    for garbage in (None, 42, "receipt", [],
                    {"deleted": True, "live_allowed": True}):
        verdict = verify_retention_audit(
            garbage, plan, bundles, remaining,
            before_index=before_index, current_index=rebuilt,
            now=AUDIT_NOW, identity_key=KEY)
        assert verdict["status"] == "inconsistent"
        assert verdict["ok"] is False
        json.dumps(verdict, default=str)


def test_mutation_fuzz_no_crash_no_raw_identity_echo():
    import random
    rng = random.Random(20261226)
    bundles, plan, before_index, remaining, rebuilt = scenario()
    good = audit(plan, bundles, remaining, before_index, rebuilt)
    for _ in range(150):
        plan_m = copy.deepcopy(plan)
        before_m = copy.deepcopy(bundles)
        current_m = copy.deepcopy(remaining)
        before_index_m = copy.deepcopy(before_index)
        current_index_m = copy.deepcopy(rebuilt)
        receipt_m = copy.deepcopy(good)
        target = rng.choice([
            plan_m, plan_m["entries"][0], before_m[0]["manifest"],
            current_m[0]["receipt"], before_index_m,
            before_index_m["entries"][0], current_index_m,
            receipt_m, receipt_m["counts"]])
        key = rng.choice(list(target))
        target[key] = rng.choice(
            [None, 0, "x", [], {}, float("nan"), True])
        receipt = audit_retention(
            plan_m, before_m, current_m,
            before_index=before_index_m,
            current_index=current_index_m, now=AUDIT_NOW,
            identity_key=KEY)
        assert receipt["status"] in (
            "complete", "blocked", "inconsistent")
        assert receipt["deleted"] is False
        assert receipt["live_allowed"] is False
        assert receipt["promotion_authorized"] is False
        json.dumps(receipt, default=str)
        assert "123456" not in repr(receipt["findings"])
        assert "Broker" not in repr(receipt["findings"])
        verdict = verify_retention_audit(
            receipt_m, plan, bundles, remaining,
            before_index=before_index, current_index=rebuilt,
            now=AUDIT_NOW + DAY, identity_key=KEY)
        assert verdict["status"] in (
            "complete", "blocked", "inconsistent")
        assert verdict["deleted"] is False
        json.dumps(verdict, default=str)
