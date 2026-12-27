"""External index anchor: declared match, never proven."""
import copy
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive, build_archive_index, build_index_anchor,
    verify_index_anchor)
from test_terminal_snapshot_archive import (
    KEY, NOW, demo_real_archive, forged_live)

ROOT = Path(__file__).resolve().parents[1]


def _archive(extra=0):
    bundles = demo_real_archive()
    for i in range(extra):
        bundles.append(forged_live(
            NOW + timedelta(hours=3 + i), 2))
    index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=6),
        identity_key=KEY)
    return bundles, index


def _audit(bundles, index, **kw):
    return audit_archive(
        bundles, index=index, now=NOW + timedelta(hours=7),
        identity_key=KEY, require_index=True,
        require_live_demo=True, **kw)


def test_anchor_record_exact_declared_not_proven():
    bundles, index = _archive()
    anchor = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        anchor_source="git", now=NOW + timedelta(hours=7))
    verdict = verify_index_anchor(
        index, anchor, now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is True
    assert verdict["anchored"] is False
    assert verdict["externality"] == "declared_not_proven"
    assert verdict["scope"] == "exact"
    audit = _audit(bundles, index, index_anchor=anchor)
    assert audit["status"] == "complete"
    assert audit["index_anchor"]["anchored"] is False
    assert audit["index_anchor"]["declared_match"] is True
    assert "external_index_anchor_owed" not in audit["owed"]
    assert "external_anchor_provenance_owed" in audit["owed"]
    assert audit["live_allowed"] is False


def test_expected_hash_declared_and_mismatch_blocks_in_verdict():
    bundles, index = _archive()
    ok = _audit(bundles, index,
                expected_index_hash=index["index_hash"])
    assert ok["index_anchor"]["declared_match"] is True
    assert ok["index_anchor"]["anchored"] is False
    bad = _audit(bundles, index,
                 expected_index_hash="0" * 64)
    assert bad["status"] == "blocked"
    assert "index_anchor_mismatch" in bad["findings"]
    assert bad["index_anchor"]["declared_match"] is False
    malformed = _audit(bundles, index,
                       expected_index_hash="nope")
    assert "index_anchor_malformed" in malformed["findings"]
    no_index = audit_archive(
        bundles, now=NOW + timedelta(hours=7),
        identity_key=KEY,
        expected_index_hash=index["index_hash"])
    assert "index_anchor_without_index" in no_index["findings"]


def test_self_anchor_forged_index_stays_unproven():
    # Presenter omits nothing here but supplies a hash
    # computed from the presented index itself: declared
    # match, provenance still owed, never anchored.
    bundles, index = _archive()
    audit = _audit(bundles, index,
                   expected_index_hash=index["index_hash"])
    assert audit["index_anchor"]["anchored"] is False
    assert "external_anchor_provenance_owed" in audit["owed"]


def test_prefix_scope_tail_owed_and_rebuild_mismatch():
    bundles, index = _archive()
    anchor = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        now=NOW + timedelta(hours=7))
    grown_bundles, grown = _archive(extra=1)
    verdict = verify_index_anchor(
        grown, anchor, now=NOW + timedelta(hours=7))
    assert verdict["scope"] == "prefix"
    assert verdict["declared_match"] is True
    audit = _audit(grown_bundles, grown, index_anchor=anchor)
    assert audit["index_anchor"]["scope"] == "prefix"
    assert audit["index_anchor"]["tail_unanchored_count"] == 1
    assert "external_index_anchor_refresh_owed" in audit["owed"]
    # Pruned/rebuilt index is not a prefix: mismatch blocks.
    pruned_bundles = bundles[:1]
    pruned = build_archive_index(
        pruned_bundles, created_at=NOW + timedelta(hours=6),
        identity_key=KEY)
    verdict = verify_index_anchor(
        pruned, anchor, now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert "index_anchor_mismatch" in verdict["findings"]


def test_anchor_tamper_and_disagreement_refused():
    bundles, index = _archive()
    anchor = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        now=NOW + timedelta(hours=7))
    tampered = copy.deepcopy(anchor)
    tampered["entry_count"] = 99
    verdict = verify_index_anchor(
        index, tampered, now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert "index_anchor_hash_mismatch" in verdict["findings"]
    audit = _audit(bundles, index, index_anchor=anchor,
                   expected_index_hash="0" * 64)
    assert "index_anchor_disagreement" in audit["findings"]
    with pytest.raises(ValueError):
        build_index_anchor(
            index, anchored_at=NOW,
            now=NOW + timedelta(hours=7))
    with pytest.raises(ValueError):
        build_index_anchor(
            index, anchor_source="my_diary",
            now=NOW + timedelta(hours=7))


def test_no_anchor_input_legacy_shape():
    bundles, index = _archive()
    audit = _audit(bundles, index)
    assert set(audit["index_anchor"]) == {"anchored", "bound"}
    assert audit["index_anchor"]["anchored"] is False
    assert "external_index_anchor_owed" in audit["owed"]


def test_anchor_cli_mint_verify_and_archive_cli(tmp_path):
    bundles, index = _archive()
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(index))
    anchor_path = tmp_path / "anchor.json"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    mint = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "mint", "--index", str(index_path),
         "--role", "current",
         "--anchor-source", "git",
         "--anchored-at",
         (NOW + timedelta(hours=6)).isoformat(),
         "--out", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert mint.returncode == 0, mint.stderr
    assert "record_externally_owed" in mint.stderr
    verify = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "verify", "--index", str(index_path),
         "--role", "current",
         "--anchor", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert verify.returncode == 0, verify.stderr
    assert json.loads(verify.stdout)["declared_match"] is True
    # Archive CLI: mismatch blocks inside emitted verdict.
    bundle_paths = []
    for i, kept in enumerate(bundles):
        path = tmp_path / f"bundle{i}.json"
        path.write_text(json.dumps(kept))
        bundle_paths += ["--bundle", str(path)]
    bad = subprocess.run(
        [sys.executable, "scripts/terminal_snapshot_archive.py",
         *bundle_paths, "--index", str(index_path),
         "--expected-index-hash", "0" * 64,
         "--allow-rehearsal-only"],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert bad.returncode == 3
    verdict = json.loads(bad.stdout)
    assert "index_anchor_mismatch" in verdict["findings"]
    assert verdict["ok"] is False


def test_role_bound_anchor_refuses_wrong_slot():
    bundles, index = _archive()
    grown_bundles, grown = _archive(extra=1)
    before = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        role="before", now=NOW + timedelta(hours=7))
    assert before["schema"].endswith("/2")
    assert before["role"] == "before"
    assert before["prev_anchor_hash"] is None
    # Prefix-shaped before anchor in current slot: blocked.
    verdict = verify_index_anchor(
        grown, before, role="current",
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert "index_anchor_role_mismatch" in verdict["findings"]
    # Exact in its own slot.
    verdict = verify_index_anchor(
        index, before, role="before",
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is True
    assert verdict["scope"] == "exact"
    assert verdict["anchored"] is False
    # Historical slot refuses prefix growth.
    verdict = verify_index_anchor(
        grown, before, role="before",
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert "index_anchor_mismatch" in verdict["findings"]
    # Legacy /1 in a per-role slot: named blocked.
    legacy = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        now=NOW + timedelta(hours=7))
    assert legacy["schema"].endswith("/1")
    verdict = verify_index_anchor(
        index, legacy, role="before",
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert "index_anchor_role_unbound_legacy_not_actionable" \
        in verdict["findings"]
    # /1 current still declares, remint owed by name.
    audit = _audit(bundles, index, index_anchor=legacy)
    assert audit["index_anchor"]["declared_match"] is True
    assert "external_anchor_remint_v2_owed" in audit["owed"]


def test_prev_chain_link_presentation_and_fork():
    from goldenswing.execution.terminal_snapshot_archive import (
        verify_anchor_chain)
    bundles, index = _archive()
    grown_bundles, grown = _archive(extra=1)
    first = build_index_anchor(
        index, anchored_at=NOW + timedelta(hours=6),
        role="current", schema_v2=True,
        now=NOW + timedelta(hours=7))
    second = build_index_anchor(
        grown, anchored_at=NOW + timedelta(hours=6, minutes=30),
        role="current", prev_anchor=first,
        now=NOW + timedelta(hours=7))
    assert second["prev_anchor_hash"] == first["anchor_hash"]
    # Bound prev without predecessor presented: blocked.
    verdict = verify_index_anchor(
        grown, second, role="current",
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is False
    assert verdict["chain_status"] == "unbound"
    assert "index_anchor_prev_presentation_owed" \
        in verdict["findings"]
    verdict = verify_index_anchor(
        grown, second, role="current", prev_anchor=first,
        now=NOW + timedelta(hours=7))
    assert verdict["declared_match"] is True
    assert verdict["chain_status"] == "verified"
    assert verdict["anchored"] is False
    chain = verify_anchor_chain(
        [first, second], role="current",
        now=NOW + timedelta(hours=7))
    assert chain["declared_match"] is True
    assert chain["anchored"] is False
    assert chain["chain_length"] == 2
    # Fork: two successors binding the same prev.
    fork = build_index_anchor(
        grown, anchored_at=NOW + timedelta(hours=6, minutes=45),
        role="current", prev_anchor=first,
        anchor_source="git", now=NOW + timedelta(hours=7))
    chain = verify_anchor_chain(
        [first, second, fork], role="current",
        now=NOW + timedelta(hours=7))
    assert chain["declared_match"] is False
    assert any("anchor_chain_fork" in f
               or "anchor_chain_link_break" in f
               for f in chain["findings"])
    # Same-index replay successor refused at mint.
    with pytest.raises(ValueError):
        build_index_anchor(
            index, anchored_at=NOW + timedelta(hours=6, minutes=10),
            role="current", prev_anchor=first,
            now=NOW + timedelta(hours=7))
    # Cross-role prev refused.
    with pytest.raises(ValueError):
        build_index_anchor(
            grown, anchored_at=NOW + timedelta(hours=6, minutes=30),
            role="before", prev_anchor=first,
            now=NOW + timedelta(hours=7))


def test_anchor_cli_role_required_and_chain(tmp_path):
    bundles, index = _archive()
    index_path = tmp_path / "index.json"
    index_path.write_text(json.dumps(index))
    anchor_path = tmp_path / "anchor.json"
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    no_role = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "mint", "--index", str(index_path),
         "--anchored-at",
         (NOW + timedelta(hours=6)).isoformat(),
         "--out", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert no_role.returncode == 2
    mint = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "mint", "--index", str(index_path),
         "--role", "before", "--anchor-source", "git",
         "--anchored-at",
         (NOW + timedelta(hours=6)).isoformat(),
         "--out", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert mint.returncode == 0, mint.stderr
    record = json.loads(anchor_path.read_text())
    assert record["role"] == "before"
    assert record["schema"].endswith("/3")
    assert record["retention_plan_hash"] is None
    assert record["retention_audit_hash"] is None
    assert record["retention_discontinuity"] is None
    # Minting a bound slot without its documents refuses.
    unbound = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "mint", "--index", str(index_path),
         "--role", "retention",
         "--anchored-at",
         (NOW + timedelta(hours=6)).isoformat()],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert unbound.returncode == 2
    assert "binding_documents_owed" in unbound.stderr
    wrong = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "verify", "--index", str(index_path),
         "--role", "current",
         "--anchor", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert wrong.returncode == 3
    assert "index_anchor_role_mismatch" in wrong.stdout
    chain = subprocess.run(
        [sys.executable, "scripts/terminal_index_anchor.py",
         "chain", "--role", "before",
         "--anchor", str(anchor_path)],
        cwd=ROOT, capture_output=True, text=True, env=env)
    assert chain.returncode == 0, chain.stderr
    assert json.loads(chain.stdout)["anchored"] is False


def test_watch_anchor_summary_and_regression():
    import hashlib
    from goldenswing.execution.\
        terminal_health_alert_delivery import (
            normalize_delivery_policy)
    from goldenswing.execution.\
        terminal_health_alert_delivery_watch import (
            _sanitize_finding, watch_health_alert_delivery)
    assert _sanitize_finding(
        "alert_verify:current_verify:archive:"
        "index_anchor_role_mismatch") == \
        "index_anchor_role_mismatch"
    assert _sanitize_finding(
        "before:index_anchor_mismatch") == \
        "index_anchor_mismatch"

    def receipt(at, anchors, findings=()):
        body = {
            "schema":
                "goldenswing-terminal-health-alert-delivery/1",
            "status": "blocked" if findings else "complete",
            "ok": not findings,
            "audited_at": at.isoformat(),
            "policy": normalize_delivery_policy(),
            "identity_key_present": False,
            "identity_key_id": None,
            "alert": {"action": "notify_owner",
                      "severity": "warning",
                      "escalation_level": 1,
                      "fingerprint": "a" * 64,
                      "alert_hash": "b" * 64,
                      "index_anchors": anchors},
            "delivery": {"state": "not_required",
                         "required": False,
                         "delivery_proven": False,
                         "trust":
                             "hash_bound_declared_not_proven",
                         "record_count": 0,
                         "valid_record_count": 0,
                         "fixture_record_count": 0,
                         "delivered_count": 0,
                         "accepted_count": 0,
                         "failed_count": 0,
                         "entries": []},
            "acknowledgement": {"present": False,
                                "active": False,
                                "expired": False,
                                "condition_fixed": False,
                                "ack_is_not_fixed": True},
            "reasons": [], "findings": list(findings),
            "inconsistent_findings": [],
            "blocked_findings": list(findings),
            "warnings": [], "owed": [],
            "deleted": False, "sent": False,
            "external_send": False,
            "execution": {"deleted": False,
                          "executed": False,
                          "sent": False,
                          "external_send": False},
            "claim_scope":
                "consistency_only_not_capture_authenticity",
            "capture_authenticity_proven": False,
            "honesty_bound": "consistency only",
            "live_allowed": False,
            "promotion_authorized": False,
        }
        body["delivery_audit_hash"] = hashlib.sha256(
            json.dumps(body, sort_keys=True,
                       separators=(",", ":")).encode()
        ).hexdigest()
        return body

    exact = {"current": {"anchored": False,
                         "declared_match": True,
                         "scope": "exact",
                         "chain_status": "genesis"}}
    prefix = {"current": {"anchored": False,
                          "declared_match": True,
                          "scope": "prefix",
                          "chain_status": "genesis"}}
    previous = receipt(NOW, exact)
    current = receipt(NOW + timedelta(hours=1), prefix)
    watch = watch_health_alert_delivery(
        current, previous, now=NOW + timedelta(hours=2))
    assert watch["current"]["index_anchors"] == prefix
    assert "new_finding" in watch["events"], watch
    assert any(r.startswith("index_anchor_regression")
               for r in watch["reasons"])
    assert watch["live_allowed"] is False
    # Forged anchored=true summary is inconsistent.
    forged = receipt(NOW + timedelta(hours=1), {
        "current": {"anchored": True,
                    "declared_match": True,
                    "scope": "exact",
                    "chain_status": "genesis"}})
    watch = watch_health_alert_delivery(
        forged, None, now=NOW + timedelta(hours=2))
    assert watch["status"] == "inconsistent", watch
    assert any("index_anchors_invalid" in f
               for f in watch["findings"])


def _doc_hash(body):
    import hashlib
    return hashlib.sha256(json.dumps(
        body, sort_keys=True,
        separators=(",", ":")).encode()).hexdigest()


def _plan_audit_docs(before_index, rebuilt, pruned=()):
    plan = {
        "schema":
            "goldenswing-terminal-snapshot-retention-plan/1",
        "planned_at": (NOW + timedelta(hours=6)).isoformat(),
        "index": {"index_hash": before_index["index_hash"]},
        "live_allowed": False,
        "promotion_authorized": False,
    }
    plan["plan_hash"] = _doc_hash(plan)
    audit = {
        "schema": "goldenswing-terminal-retention-audit/1",
        "audited_at": (NOW + timedelta(hours=8)).isoformat(),
        "plan_hash": plan["plan_hash"],
        "phase": "executed_exact" if pruned
        else "no_candidates",
        "index": {"current": {
            "index_hash": rebuilt["index_hash"]}},
        "observed_pruned_bundle_hashes": list(pruned),
        "added_bundle_hashes": [],
        "remaining_bundle_hashes": [
            entry["bundle_hash"]
            for entry in rebuilt["entries"]],
        "live_allowed": False,
        "promotion_authorized": False,
    }
    audit["audit_hash"] = _doc_hash(audit)
    return plan, audit


def test_retention_binding_matrix_and_discontinuity():
    from goldenswing.execution.terminal_snapshot_archive import (
        judge_role_anchor, retention_discontinuity_descriptor,
        verify_anchor_chain)
    bundles, before_index = _archive(extra=1)
    remaining = bundles[:2]
    rebuilt = build_archive_index(
        remaining, created_at=NOW + timedelta(hours=7),
        identity_key=KEY)
    pruned = [before_index["entries"][-1]["bundle_hash"]]
    plan, audit = _plan_audit_docs(
        before_index, rebuilt, pruned=pruned)
    # Matrix mint refusals: unbound bound slots, context
    # in null slots, scalar-only retention, predating.
    with pytest.raises(ValueError, match="binding_owed"):
        build_index_anchor(
            rebuilt, role="audit",
            anchored_at=NOW + timedelta(hours=7),
            now=NOW + timedelta(hours=9))
    with pytest.raises(ValueError, match="documents_owed"):
        build_index_anchor(
            rebuilt, role="retention",
            retention_plan_hash=plan["plan_hash"],
            retention_audit_hash=audit["audit_hash"],
            anchored_at=NOW + timedelta(hours=9),
            now=NOW + timedelta(hours=9))
    with pytest.raises(ValueError, match="matrix_violation"):
        build_index_anchor(
            rebuilt, role="before", retention_plan=plan,
            anchored_at=NOW + timedelta(hours=7),
            now=NOW + timedelta(hours=9))
    with pytest.raises(ValueError, match="predates_bound"):
        build_index_anchor(
            rebuilt, role="retention",
            retention_plan=plan, retention_audit=audit,
            before_index=before_index,
            anchored_at=NOW + timedelta(hours=7),
            now=NOW + timedelta(hours=9))
    forged = dict(plan, plan_hash="f" * 64)
    with pytest.raises(ValueError, match="hash_mismatch"):
        build_index_anchor(
            rebuilt, role="audit", retention_plan=forged,
            anchored_at=NOW + timedelta(hours=7),
            now=NOW + timedelta(hours=9))
    anchor = build_index_anchor(
        rebuilt, role="retention",
        retention_plan=plan, retention_audit=audit,
        before_index=before_index,
        anchored_at=NOW + timedelta(hours=9),
        now=NOW + timedelta(hours=9))
    descriptor = retention_discontinuity_descriptor(
        before_index, rebuilt, audit)
    assert anchor["retention_discontinuity"] == descriptor
    assert descriptor["kind"] == "prune_rebuild"
    verdict = verify_index_anchor(
        rebuilt, anchor, role="retention",
        expected_retention_plan_hash=plan["plan_hash"],
        expected_retention_audit_hash=audit["audit_hash"],
        expected_discontinuity=descriptor,
        now=NOW + timedelta(hours=9))
    assert verdict["declared_match"] is True
    assert verdict["anchored"] is False
    assert verdict["binding_status"] == "declared_bound"
    assert verdict["anchor_hash"] == anchor["anchor_hash"]
    # Swapped audit binding blocks by name.
    swapped = verify_index_anchor(
        rebuilt, anchor, role="retention",
        expected_retention_plan_hash=plan["plan_hash"],
        expected_retention_audit_hash="e" * 64,
        expected_discontinuity=descriptor,
        now=NOW + timedelta(hours=9))
    assert swapped["declared_match"] is False
    assert "index_anchor_retention_audit_hash_mismatch" \
        in swapped["findings"]
    # Descriptor mismatch blocks; unjudged binding named.
    tampered = dict(descriptor, kind="none")
    mismatch = verify_index_anchor(
        rebuilt, anchor, role="retention",
        expected_retention_plan_hash=plan["plan_hash"],
        expected_retention_audit_hash=audit["audit_hash"],
        expected_discontinuity=tampered,
        now=NOW + timedelta(hours=9))
    assert mismatch["declared_match"] is False
    assert any("discontinuity_mismatch" in f
               for f in mismatch["findings"])
    unjudged, _blocked, owed = judge_role_anchor(
        rebuilt, role="retention", index_anchor=anchor,
        now=NOW + timedelta(hours=9))
    assert unjudged["declared_match"] is True
    assert unjudged["binding_status"] \
        == "declared_bound_unjudged"
    assert "external_anchor_binding_context_owed" in owed
    assert "external_anchor_provenance_owed" in owed
    # Chain: repeated bound audit replay blocks.
    successor = build_index_anchor(
        rebuilt, role="retention",
        retention_plan=plan, retention_audit=audit,
        before_index=before_index,
        anchored_at=NOW + timedelta(hours=10),
        now=NOW + timedelta(hours=10))
    # Same context + same index cannot chain at mint.
    with pytest.raises(ValueError, match="replay"):
        build_index_anchor(
            rebuilt, role="retention",
            retention_plan=plan, retention_audit=audit,
            before_index=before_index, prev_anchor=anchor,
            anchored_at=NOW + timedelta(hours=10),
            now=NOW + timedelta(hours=10))
    chained = dict(successor, prev_anchor_hash=
                   anchor["anchor_hash"])
    chained.pop("anchor_hash")
    chained["anchor_hash"] = _doc_hash(chained)
    chain = verify_anchor_chain(
        [anchor, chained], role="retention",
        now=NOW + timedelta(hours=10))
    assert chain["declared_match"] is False
    assert any("bound_audit_replay" in f
               for f in chain["findings"])
    assert chain["anchored"] is False
