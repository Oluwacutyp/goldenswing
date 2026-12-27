"""Terminal continuity proof: cadence, staleness, drift, chain.

A forged archive of live-shaped bundles can monitor complete --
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

from goldenswing.execution.terminal_snapshot import produce_manifest
from goldenswing.execution.terminal_continuity import (
    legacy_policy_filled, monitor_continuity,
    normalize_continuity_policy, verify_continuity)
from goldenswing.execution.terminal_retention_audit import (
    audit_retention)
from goldenswing.execution.terminal_snapshot_archive import (
    build_archive_index)
from goldenswing.execution.terminal_snapshot_retention import (
    plan_retention)

NOW = datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)
KEY = "test-identity-key-0123456789abcdef"  # >=32 bytes (#15)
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


_BINDING_KEYS = ("manifest_hash", "manifest_binding_hash",
                 "receipt_binding_hmac", "key_id",
                 "receipt_binding_version")


def rehash(kept):
    """Recompute every checksum + pair binding (the forgery move).

    Mirrors the #15 bound pair: receipt_hash binds the core
    receipt (binding fields excluded), the manifest carries
    producer_receipt_hash, the receipt carries manifest_hash /
    manifest_binding_hash, and the binding HMAC is recomputed
    with KEY -- i.e. this forger holds the identity key, which
    is exactly the stated honesty bound (consistency-only,
    never capture authenticity).  Legit bundles come from
    produce_manifest, never from this helper.
    """
    kept = copy.deepcopy(kept)
    if "snapshot" in kept:
        kept["receipt"]["snapshot_hash"] = _hash(kept["snapshot"])
    manifest = kept["manifest"]
    receipt = kept["receipt"]
    receipt["receipt_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "receipt_hash" and k not in _BINDING_KEYS})
    manifest["producer_receipt_hash"] = receipt["receipt_hash"]
    if manifest.get("identity_binding_hmac") is not None:
        # Key-holder forger also rebinds identity to the
        # (possibly relabelled) source/capture/receipt:
        # v2 binding is no defence against the key holder,
        # only against non-key-holder transplants.
        from goldenswing.execution.terminal_evidence import (
            identity_binding_hmac, identity_key_bytes)
        _kb, _ = identity_key_bytes(KEY)
        _acct = manifest.get("account") or {}
        _term = manifest.get("terminal") or {}
        manifest["identity_binding_hmac"] = \
            identity_binding_hmac(
                _kb, environment=_acct.get("environment"),
                symbol=(manifest.get("symbol") or {}).get(
                    "name"),
                login_hmac=_acct.get("login_hmac"),
                server_hmac=_term.get("server_hmac"),
                key_id=manifest.get("key_id"),
                currency=_acct.get("currency"),
                terminal_build=_term.get("build"),
                source=manifest.get("source"),
                captured_at=manifest.get("captured_at"),
                producer_receipt_hash=manifest[
                    "producer_receipt_hash"])
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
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



HOURLY = {"expected_cadence_seconds": 3600,
          "max_gap_seconds": 7200,
          "stale_after_seconds": 7200}
HOUR = timedelta(hours=1)


def indexed_archive(bundles, created_at):
    return build_archive_index(
        bundles, created_at=created_at, identity_key=KEY)


def hourly_bundles():
    return [forged_live(NOW, 0), forged_live(NOW + HOUR, 0),
            forged_live(NOW + 2 * HOUR, 2)]


def monitor(bundles, index=None, now=None, policy=None, **kw):
    if index is None and bundles:
        last = max(
            datetime.fromisoformat(
                b["manifest"]["captured_at"].replace(
                    "Z", "+00:00")) for b in bundles)
        index = indexed_archive(bundles, last + timedelta(minutes=30))
    return monitor_continuity(
        bundles, index=index, now=now or NOW + 3 * HOUR,
        policy=policy or HOURLY, identity_key=KEY, **kw)


def chain_scenario():
    bundles, plan, before_index, remaining, rebuilt = scenario()
    receipt = audit_retention(
        plan, bundles, remaining, before_index=before_index,
        current_index=rebuilt, now=AUDIT_NOW, identity_key=KEY)
    assert receipt["status"] == "complete"
    return bundles, plan, before_index, remaining, rebuilt, receipt


def _rehash_continuity(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["continuity_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "continuity_hash"})
    return receipt


def _rehash_audit(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["audit_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "audit_hash"})
    return receipt


def forged_symbol(at, symbol_name, trade_mode=0):
    fake = FakeMT5(
        at,
        account=Account(123456, "Broker", 10000.0, 10010.0,
                        9990.0, "USD", trade_mode),
        symbol=Symbol(symbol_name, 2, 0.01, 0.01, 50.0, 0.01,
                      4, 2, 0, 0),
        positions=(Position(11, symbol_name, 0, 0.01, 2640.0,
                            0.0, 0.0, 7),))
    kept = bundle(at, fake, with_snapshot=True,
                  symbol_name=symbol_name)
    kept["snapshot"]["source"] = "live_terminal"
    kept["manifest"]["source"] = "live_terminal"
    kept["manifest"]["proof_level"] = "live_terminal"
    kept["receipt"]["source"] = "live_terminal"
    return rehash(kept)


def test_complete_hourly_demo_to_real_and_verify_roundtrip():
    bundles = hourly_bundles()
    index = indexed_archive(bundles, NOW + 3 * HOUR)
    receipt = monitor(bundles, index=index)
    assert receipt["status"] == "complete" and receipt["ok"] is True
    assert receipt["counts"]["gaps_ok"] == 2
    assert receipt["cadence"]["median_gap_seconds"] == 3600
    assert receipt["staleness"]["status"] == "fresh"
    assert receipt["chronology"]["demo_first_satisfied"] is True
    assert receipt["chronology"]["demo_to_real_delta_seconds"] \
        == 7200
    assert receipt["chronology"]["demo_bundles_before_first_real"] \
        == 2
    assert receipt["timeline"]["environment_runs"] == [
        {"environment": "demo", "from_sequence": 0,
         "to_sequence": 1, "bundles": 2},
        {"environment": "real", "from_sequence": 2,
         "to_sequence": 2, "bundles": 1}]
    plan = receipt["alert_plan"]
    assert plan["digest_only"] is True
    assert plan["external_send"] is False and plan["sent"] is False
    assert plan["highest_severity"] == "none"
    assert plan["alert_count"] == 0
    assert receipt["deleted"] is False
    assert receipt["execution"]["refusal"] == \
        "continuity_monitor_never_deletes_or_sends"
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False
    # Consistency-only, never capture-proven (#16 downgrade
    # consumed, not upgraded); named owed propagated.
    assert receipt["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert receipt["capture_authenticity_proven"] is False
    assert "external_index_anchor_owed" in receipt["owed"]
    assert "private_snapshot_storage_owed" in receipt["owed"]
    assert receipt["archive"]["index_anchor"]["anchored"] is False
    assert receipt["chronology"]["demo_binding"] == \
        "symbol+server_hmac+login_hmac"
    assert receipt["chronology"]["demo_age_seconds"] == 3600
    assert receipt["chronology"]["max_demo_age_seconds"] == 604800
    assert "Broker" not in repr(receipt)
    assert "123456" not in repr(receipt["findings"])
    verdict = verify_continuity(
        receipt, bundles, index=index, now=NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "complete" and verdict["ok"] is True
    assert verdict["recomputed_continuity_hash"] == \
        receipt["continuity_hash"]
    assert verdict["sent"] is False


def test_gap_exceeded_blocked_missing_estimate_and_alert():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + 5 * HOUR, 0),
               forged_live(NOW + 6 * HOUR, 2)]
    index = indexed_archive(
        bundles, NOW + 6 * HOUR + timedelta(minutes=30))
    receipt = monitor(bundles, index=index, now=NOW + 7 * HOUR)
    assert receipt["status"] == "blocked" and receipt["ok"] is False
    gap = receipt["cadence"]["gaps"][0]
    assert gap["classification"] == "exceeded"
    assert gap["seconds"] == 18000
    assert gap["estimated_missing_captures"] == 4
    assert receipt["counts"]["estimated_missing_captures"] == 4
    assert any(f.startswith("capture_gap_exceeded:entry_0->entry_1")
               for f in receipt["blocked_findings"])
    assert "capture_gap_explanation_owed" in receipt["owed"]
    assert receipt["alert_plan"]["highest_severity"] == "critical"
    assert any(a["code"] == "capture_gap_exceeded"
               and a["sequences"] == [0, 1]
               for a in receipt["alert_plan"]["alerts"])
    # Authentic blocked receipt verifies blocked, never upgraded.
    verdict = verify_continuity(
        receipt, bundles, index=index, now=NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["receipt_status"] == "blocked"
    assert any(f.startswith("receipt_authentic_but_blocked")
               for f in verdict["blocked_findings"])


def test_late_gap_warning_still_complete():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(seconds=6000), 0),
               forged_live(NOW + timedelta(seconds=9600), 2)]
    receipt = monitor(
        bundles, now=NOW + timedelta(seconds=9600 + 1800))
    assert receipt["status"] == "complete"
    assert receipt["cadence"]["gaps"][0]["classification"] == "late"
    assert receipt["counts"]["gaps_late"] == 1
    assert any(w.startswith("capture_gap_late")
               for w in receipt["warnings"])
    assert receipt["alert_plan"]["highest_severity"] == "warning"


def test_gap_explained_by_verified_retention_prune():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 5400,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    receipt = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert receipt["status"] == "complete", receipt["findings"]
    gap = receipt["cadence"]["gaps"][0]
    assert gap["classification"] == \
        "explained_by_retention_prune"
    assert gap["explained_by_retention_prune"] is True
    assert gap["pruned_captures_inside"] == 1
    assert gap["max_subgap_seconds"] == 3600
    assert receipt["counts"][
        "gaps_explained_by_retention_prune"] == 1
    chain = receipt["retention_chain"]
    assert chain["recompute_status"] == "verified_complete"
    assert chain["plan_audit_hash_agree"] is True
    assert chain["remaining_all_present"] is True
    assert chain["chronology_preserved_post_prune"] is True
    assert chain["index_rebuild_verified"] is True
    verdict = verify_continuity(
        receipt, remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, now=AUDIT_NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "complete"


def test_same_gap_unexplained_without_chain_blocked():
    _, _, _, remaining, rebuilt, _ = chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 5400,
              "stale_after_seconds": 60 * 86400}
    receipt = monitor_continuity(
        remaining, index=rebuilt, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert receipt["status"] == "blocked"
    gap = receipt["cadence"]["gaps"][0]
    assert gap["classification"] == "exceeded"
    assert gap["explained_by_retention_prune"] is False
    assert gap["pruned_captures_inside"] == 0


def test_partially_explained_gap_still_blocked():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    # Pruned capture subdivides to 3600s sub-gaps, still above a
    # 2700s maximum: explanation is partial, gap stays blocked.
    policy = {"expected_cadence_seconds": 1800,
              "max_gap_seconds": 2700,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    receipt = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert receipt["status"] == "blocked"
    gap = receipt["cadence"]["gaps"][0]
    assert gap["pruned_captures_inside"] == 1
    assert gap["max_subgap_seconds"] == 3600
    assert gap["explained_by_retention_prune"] is False
    assert gap["classification"] == "exceeded"


def test_stale_blocked_with_digest_deadlines():
    bundles = hourly_bundles()
    receipt = monitor(bundles, now=NOW + 6 * HOUR)
    assert receipt["status"] == "blocked"
    stale = receipt["staleness"]
    assert stale["status"] == "stale"
    assert stale["last_capture_age_seconds"] == 4 * 3600
    assert stale["overdue_seconds"] == 3 * 3600
    assert stale["next_expected_capture_at"] == \
        (NOW + 3 * HOUR).isoformat()
    assert stale["stale_deadline_at"] == \
        (NOW + 4 * HOUR).isoformat()
    assert any(f.startswith("capture_stale")
               for f in receipt["blocked_findings"])
    assert "fresh_host_capture_owed" in receipt["owed"]
    assert any(a["code"] == "capture_stale"
               and a["severity"] == "critical"
               for a in receipt["alert_plan"]["alerts"])
    assert receipt["alert_plan"]["sent"] is False


def test_late_capture_warning_complete():
    bundles = hourly_bundles()
    receipt = monitor(
        bundles, now=NOW + 2 * HOUR + timedelta(seconds=5400))
    assert receipt["status"] == "complete"
    assert receipt["staleness"]["status"] == "late"
    assert any(w.startswith("capture_late")
               for w in receipt["warnings"])


def test_account_identity_drift_located():
    bundles = [forged_live(NOW, 0, login=123456),
               forged_live(NOW + HOUR, 0, login=999999),
               forged_live(NOW + 2 * HOUR, 2, login=123456)]
    receipt = monitor(bundles)
    assert receipt["status"] == "blocked"
    assert "account_identity_drift:demo:entry_0->entry_1" in \
        receipt["blocked_findings"]
    demo = receipt["identity"]["environments"]["demo"]
    assert demo["distinct_login_hmacs"] == 2
    assert demo["login_transitions"] == [
        {"from_sequence": 0, "to_sequence": 1}]
    assert "999999" not in repr(receipt)


def test_server_identity_drift_located():
    bundles = [forged_live(NOW, 0, server="Broker-A"),
               forged_live(NOW + HOUR, 0, server="Broker-B"),
               forged_live(NOW + 2 * HOUR, 2, server="Broker-A")]
    receipt = monitor(bundles)
    assert receipt["status"] == "blocked"
    assert "server_identity_drift:demo:entry_0->entry_1" in \
        receipt["blocked_findings"]
    assert "Broker-A" not in repr(receipt)
    assert "Broker-B" not in repr(receipt)


def test_symbol_base_drift_blocked():
    bundles = [forged_symbol(NOW, "XAUUSD"),
               forged_symbol(NOW + HOUR, "EURUSD"),
               forged_symbol(NOW + 2 * HOUR, "XAUUSD", 2)]
    receipt = monitor(bundles)
    assert receipt["status"] == "blocked"
    assert any(f.startswith("symbol_base_drift:")
               for f in receipt["blocked_findings"])
    assert receipt["identity"]["symbol_bases"] == \
        ["EURUSD", "XAUUSD"]


def test_symbol_variant_drift_and_allowed_variant():
    bundles = [forged_symbol(NOW, "XAUUSD"),
               forged_symbol(NOW + HOUR, "XAUUSD.m"),
               forged_symbol(NOW + 2 * HOUR, "XAUUSD.m", 2)]
    receipt = monitor(bundles)
    assert receipt["status"] == "blocked"
    assert any(f.startswith("symbol_variant_drift:")
               for f in receipt["blocked_findings"])
    allowed = monitor(bundles, policy={
        **HOURLY, "allow_symbol_variant_change": True})
    assert allowed["status"] == "complete", allowed["findings"]
    assert any(w.startswith("symbol_variant_changed_allowed")
               for w in allowed["warnings"])


def test_demo_before_first_real_continuity_broken():
    bundles = [forged_live(NOW, 2),
               forged_live(NOW + HOUR, 0),
               forged_live(NOW + 2 * HOUR, 2)]
    receipt = monitor(bundles)
    assert receipt["status"] == "blocked"
    assert receipt["chronology"]["demo_first_satisfied"] is False
    assert any(f.startswith(
        "demo_before_first_real_continuity_broken")
        for f in receipt["blocked_findings"])
    assert "live_demo_capture_owed" in receipt["owed"]
    # Real with no demo at all names the same break.
    only_real = [forged_live(NOW, 2),
                 forged_live(NOW + HOUR, 2)]
    receipt = monitor(only_real, now=NOW + 2 * HOUR)
    assert receipt["status"] == "blocked"
    assert receipt["chronology"][
        "first_complete_live_demo_sequence"] is None


def test_retention_chain_required_and_recompute_owed():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 7200,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    missing = monitor_continuity(
        remaining, index=rebuilt, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert missing["status"] == "blocked"
    assert "retention_chain_required_missing:retention_plan" in \
        missing["blocked_findings"]
    assert "retention_chain_required_missing:retention_audit" in \
        missing["blocked_findings"]
    # Audit supplied without the before archive: recomputation
    # is owed by name, the receipt is never trusted as-is.
    no_before = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert no_before["status"] == "blocked"
    assert "retention_audit_recompute_owed_before_archive" in \
        no_before["blocked_findings"]
    assert no_before["retention_chain"]["recompute_status"] == \
        "owed_before_archive"
    # Plan alone without before archive likewise.
    plan_only = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        now=AUDIT_NOW, policy=policy, identity_key=KEY)
    assert plan_only["status"] == "blocked"
    assert "retention_plan_recompute_owed_before_archive" in \
        plan_only["blocked_findings"]


def test_added_since_audit_with_audit_index_complete():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    new_capture = forged_live(AUDIT_NOW + HOUR, 2)
    current = remaining + [new_capture]
    current_index = indexed_archive(current, AUDIT_NOW + 2 * HOUR)
    policy = {"expected_cadence_seconds": 86400,
              "max_gap_seconds": 40 * 86400,
              "stale_after_seconds": 2 * 86400,
              "require_retention_chain": True}
    receipt = monitor_continuity(
        current, index=current_index, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + 2 * HOUR, policy=policy,
        identity_key=KEY)
    assert receipt["status"] == "complete", receipt["findings"]
    assert receipt["counts"]["added_since_retention_audit"] == 1
    assert receipt["retention_chain"]["recompute_status"] == \
        "verified_complete"
    assert receipt["retention_chain"]["remaining_all_present"] \
        is True
    # Same present, no audit-time index: recompute owed, blocked.
    owed = monitor_continuity(
        current, index=current_index, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, now=AUDIT_NOW + 2 * HOUR,
        policy=policy, identity_key=KEY)
    assert owed["status"] == "blocked"
    assert "retention_audit_recompute_owed_audit_index" in \
        owed["blocked_findings"]
    assert "audit_index_owed" in owed["owed"]


def test_remaining_missing_from_current_inconsistent():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    shrunk = [remaining[0], remaining[2]]
    shrunk_index = indexed_archive(shrunk, AUDIT_NOW + HOUR)
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 7200,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    receipt = monitor_continuity(
        shrunk, index=shrunk_index, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + HOUR, policy=policy, identity_key=KEY)
    assert receipt["status"] == "inconsistent"
    assert any(f.startswith(
        "retention_audit_remaining_missing_from_current:")
        for f in receipt["inconsistent_findings"])
    assert receipt["retention_chain"]["remaining_all_present"] \
        is False


def test_forged_audit_receipt_inconsistent():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 7200,
              "stale_after_seconds": 60 * 86400}
    # Re-hashed audit claiming a different plan.
    forged = copy.deepcopy(audit)
    forged["plan_hash"] = "0" * 64
    receipt = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=_rehash_audit(forged),
        before_bundles=bundles, before_index=before_index,
        now=AUDIT_NOW, policy=policy, identity_key=KEY)
    assert receipt["status"] == "inconsistent"
    assert "retention_audit_plan_hash_mismatch" in \
        receipt["inconsistent_findings"]
    # Re-hashed audit claiming deletion / live.
    forged = copy.deepcopy(audit)
    forged["deleted"] = True
    forged["live_allowed"] = True
    receipt = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=_rehash_audit(forged),
        before_bundles=bundles, before_index=before_index,
        now=AUDIT_NOW, policy=policy, identity_key=KEY)
    assert receipt["status"] == "inconsistent"
    assert "retention_audit_deleted_claimed" in \
        receipt["inconsistent_findings"]
    assert "retention_audit_live_allowed_claimed" in \
        receipt["inconsistent_findings"]


def test_forged_continuity_receipt_claims_inconsistent():
    bundles = hourly_bundles()
    index = indexed_archive(bundles, NOW + 3 * HOUR)
    stale = monitor(bundles, index=index, now=NOW + 6 * HOUR)
    assert stale["status"] == "blocked"
    promoted = copy.deepcopy(stale)
    promoted["status"] = "complete"
    promoted["ok"] = True
    verdict = verify_continuity(
        _rehash_continuity(promoted), bundles, index=index,
        now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any(f.startswith(
        "continuity_status_promoted_to_complete_over_blocked")
        for f in verdict["inconsistent_findings"])
    good = monitor(bundles, index=index)
    for mutate, finding in (
            (lambda r: r["alert_plan"].update(sent=True),
             "receipt_alert_plan_send_claimed"),
            (lambda r: r["execution"].update(
                external_send=True),
             "receipt_alert_send_claimed"),
            (lambda r: r.update(deleted=True),
             "receipt_deleted_claimed"),
            (lambda r: r.update(live_allowed=True),
             "receipt_live_allowed_claimed"),
            (lambda r: r.update(promotion_authorized=True),
             "receipt_promotion_claimed")):
        forged = copy.deepcopy(good)
        mutate(forged)
        verdict = verify_continuity(
            _rehash_continuity(forged), bundles, index=index,
            now=NOW + DAY, identity_key=KEY)
        assert verdict["status"] == "inconsistent", finding
        assert finding in verdict["inconsistent_findings"]
    # Forged explained-gap claim over an unexplained gap.
    _, _, _, remaining, rebuilt, _ = chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 5400,
              "stale_after_seconds": 60 * 86400}
    unexplained = monitor_continuity(
        remaining, index=rebuilt, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    forged = copy.deepcopy(unexplained)
    forged["cadence"]["gaps"][0][
        "explained_by_retention_prune"] = True
    forged["cadence"]["gaps"][0]["classification"] = \
        "explained_by_retention_prune"
    verdict = verify_continuity(
        _rehash_continuity(forged), remaining, index=rebuilt,
        now=AUDIT_NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "explained_gap_claim_forged" in \
        verdict["inconsistent_findings"]


def test_index_missing_required_vs_not_required():
    bundles = hourly_bundles()
    receipt = monitor_continuity(
        bundles, index=None, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY)
    assert receipt["status"] == "blocked"
    assert "archive_index_owed" in receipt["owed"]
    relaxed = monitor_continuity(
        bundles, index=None, now=NOW + 3 * HOUR,
        policy={**HOURLY, "require_index": False},
        identity_key=KEY)
    assert relaxed["status"] == "complete", relaxed["findings"]
    assert "archive_index_owed" in relaxed["owed"]


def test_tampered_bundle_inconsistent():
    bundles = hourly_bundles()
    bundles[1]["manifest"]["account"]["balance"] = 1.0
    receipt = monitor(bundles, index=indexed_archive(
        hourly_bundles(), NOW + 3 * HOUR))
    assert receipt["status"] == "inconsistent"
    assert receipt["counts"]["inconsistent_at_capture"] >= 1


def test_policy_validation_refuses_incoherent_bounds():
    assert normalize_continuity_policy(None)[
        "expected_cadence_seconds"] == 86400
    for bad in ({"unknown_key": 1},
                {"expected_cadence_seconds": 7200,
                 "max_gap_seconds": 3600},
                {"expected_cadence_seconds": True},
                {"stale_after_seconds": 0},
                {"require_index": "yes"},
                {"expected_symbol": "XAU USD"},
                {"expected_symbol": ""},
                "not-a-policy"):
        try:
            normalize_continuity_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"policy accepted: {bad!r}")
    try:
        monitor_continuity([], policy={"max_gap_seconds": -1})
    except ValueError:
        pass
    else:
        raise AssertionError("monitor accepted bad policy")


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_continuity.py"),
         *argv], capture_output=True, text=True, env=env)


def test_cli_monitor_verify_exit_codes_and_no_send(tmp_path=None):
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    real_now = datetime.now(timezone.utc)
    bundles = [forged_live(real_now - 2 * HOUR
                           - timedelta(minutes=10), 0),
               forged_live(real_now - HOUR
                           - timedelta(minutes=10), 0),
               forged_live(real_now - timedelta(minutes=10), 2)]
    current_dir = tmp / "current"
    current_dir.mkdir()
    names = ["a-demo.json", "b-demo.json", "c-real.json"]
    for name, kept in zip(names, bundles):
        (current_dir / name).write_text(json.dumps(kept))
    index = build_archive_index(
        bundles, created_at=real_now, identity_key=KEY,
        bundle_paths=names)
    index_path = tmp / "index.json"
    index_path.write_text(json.dumps(index))
    receipt_path = current_dir / "continuity.json"
    common = ("--current-dir", str(current_dir),
              "--index", str(index_path),
              "--expected-cadence-seconds", "3600",
              "--max-gap-seconds", "7200",
              "--stale-after-seconds", "7200")
    run = _cli("monitor", *common, "--out", str(receipt_path))
    assert run.returncode == 0, run.stderr
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == "complete"
    assert receipt["alert_plan"]["sent"] is False
    assert receipt["deleted"] is False
    # Receipt inside the current dir is not read as a bundle;
    # verify reuses the receipt's declared policy.
    run = _cli("verify", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--receipt", str(receipt_path))
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["status"] == "complete"
    # Stale bound of 60s vs 10-minute-old capture: exit 3.
    run = _cli("monitor", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--expected-cadence-seconds", "3600",
               "--max-gap-seconds", "7200",
               "--stale-after-seconds", "60")
    assert run.returncode == 3
    stale = json.loads(run.stdout)
    assert stale["staleness"]["status"] == "stale"
    assert stale["alert_plan"]["external_send"] is False
    # Forged receipt claiming the alert was sent: exit 3.
    forged = copy.deepcopy(receipt)
    forged["alert_plan"]["sent"] = True
    forged_path = tmp / "forged-receipt.json"
    forged_path.write_text(
        json.dumps(_rehash_continuity(forged)))
    run = _cli("verify", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--receipt", str(forged_path))
    assert run.returncode == 3
    assert "receipt_alert_plan_send_claimed" in run.stdout
    # Usage errors exit 2: duplicate keys, NaN, symlink,
    # oversize input, --delete/--send/--rotate flags.
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("monitor", "--current-bundle", str(bad))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    nan = tmp / "nan.json"
    nan.write_text('{"manifest": NaN}')
    run = _cli("monitor", "--current-bundle", str(nan))
    assert run.returncode == 2
    assert "nonfinite_json_constant" in run.stderr
    big = tmp / "big.json"
    big.write_text('{"manifest": "' + "x" * 5_000_001 + '"}')
    run = _cli("monitor", "--current-bundle", str(big))
    assert run.returncode == 2
    assert "input_too_large" in run.stderr
    link = tmp / "link.json"
    try:
        link.symlink_to(current_dir / "a-demo.json")
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("monitor", "--current-bundle", str(link))
        assert run.returncode == 2
    for flag in ("--delete", "--send", "--rotate"):
        run = _cli("monitor", *common, flag)
        assert run.returncode == 2, flag
    # The monitor deleted/rewrote nothing on disk.
    for name in names:
        assert (current_dir / name).exists()
    assert index_path.exists()


def test_garbage_inputs_never_crash():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    for garbage_bundles, garbage_plan, garbage_audit in (
            (None, plan, audit),
            (42, plan, audit),
            ("archive", plan, audit),
            ([None, 42, "x", {"manifest": []}], plan, audit),
            (remaining, 42, audit),
            (remaining, plan, "audit"),
            (remaining, {"deleted": True}, {"live_allowed": True}),
            ([], None, None)):
        receipt = monitor_continuity(
            garbage_bundles, index=rebuilt,
            retention_plan=garbage_plan,
            retention_audit=garbage_audit,
            before_bundles=bundles, before_index=before_index,
            now=AUDIT_NOW, policy=HOURLY, identity_key=KEY)
        assert receipt["status"] in ("blocked", "inconsistent")
        assert receipt["ok"] is False
        assert receipt["deleted"] is False
        assert receipt["alert_plan"]["sent"] is False
        json.dumps(receipt, default=str)
    for garbage in (None, 42, "receipt", [],
                    {"deleted": True, "live_allowed": True}):
        verdict = verify_continuity(
            garbage, remaining, index=rebuilt, now=AUDIT_NOW,
            identity_key=KEY)
        assert verdict["status"] == "inconsistent"
        assert verdict["ok"] is False
        json.dumps(verdict, default=str)


def test_mutation_fuzz_no_crash_no_raw_identity_echo():
    import random
    rng = random.Random(20261226)
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 5400,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    good = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, now=AUDIT_NOW, policy=policy,
        identity_key=KEY)
    assert good["status"] == "complete"
    for _ in range(150):
        plan_m = copy.deepcopy(plan)
        audit_m = copy.deepcopy(audit)
        before_m = copy.deepcopy(bundles)
        current_m = copy.deepcopy(remaining)
        index_m = copy.deepcopy(rebuilt)
        receipt_m = copy.deepcopy(good)
        target = rng.choice([
            plan_m, audit_m, audit_m["counts"],
            before_m[0]["manifest"], current_m[0]["receipt"],
            index_m, index_m["entries"][0], receipt_m,
            receipt_m["cadence"], receipt_m["alert_plan"]])
        key = rng.choice(list(target))
        target[key] = rng.choice(
            [None, 0, "x", [], {}, float("nan"), True])
        receipt = monitor_continuity(
            current_m, index=index_m, retention_plan=plan_m,
            retention_audit=audit_m, before_bundles=before_m,
            before_index=before_index, now=AUDIT_NOW,
            policy=policy, identity_key=KEY)
        assert receipt["status"] in (
            "complete", "blocked", "inconsistent")
        assert receipt["deleted"] is False
        assert receipt["alert_plan"]["sent"] is False
        assert receipt["alert_plan"]["external_send"] is False
        assert receipt["live_allowed"] is False
        assert receipt["promotion_authorized"] is False
        json.dumps(receipt, default=str)
        assert "123456" not in repr(receipt["findings"])
        assert "Broker" not in repr(receipt["findings"])
        verdict = verify_continuity(
            receipt_m, remaining, index=rebuilt,
            retention_plan=plan, retention_audit=audit,
            before_bundles=bundles, before_index=before_index,
            now=AUDIT_NOW + DAY, identity_key=KEY)
        assert verdict["status"] in (
            "complete", "blocked", "inconsistent")
        assert verdict["deleted"] is False
        assert verdict["sent"] is False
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
        run = _cli("monitor", "--current-bundle", str(bad))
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
    run = _cli("monitor", "--current-bundle", str(bundle_path),
               "--out", str(bundle_path))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_input" in run.stderr
    assert bundle_path.read_bytes() == original
    victim = tmp / "victim.json"
    victim.write_text('{"schema": "not-a-report"}')
    run = _cli("monitor", "--current-bundle", str(bundle_path),
               "--out", str(victim))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_existing_non_report" in run.stderr
    assert victim.read_text() == '{"schema": "not-a-report"}'
    out = tmp / "continuity.json"
    planted_victim = tmp / "planted-victim.json"
    planted_victim.write_text("evidence")
    try:
        (tmp / "continuity.json.tmp").symlink_to(planted_victim)
        link = tmp / "link-out.json"
        link.symlink_to(victim)
    except (OSError, NotImplementedError):
        link = None
    run = _cli("monitor", "--current-bundle", str(bundle_path),
               "--out", str(out))
    assert run.returncode in (0, 3), run.stderr
    receipt = json.loads(out.read_text())
    assert receipt["deleted"] is False
    assert receipt["alert_plan"]["sent"] is False
    assert receipt["alert_plan"]["external_send"] is False
    assert planted_victim.read_text() == "evidence"
    run = _cli("monitor", "--current-bundle", str(bundle_path),
               "--out", str(out))
    assert run.returncode in (0, 3), run.stderr
    if link is not None:
        run = _cli("monitor", "--current-bundle",
                   str(bundle_path), "--out", str(link))
        assert run.returncode == 2, run.stderr
        assert "out_is_symlink" in run.stderr
        assert victim.read_text() == '{"schema": "not-a-report"}'


def test_huge_policy_seconds_capped_and_forged_receipt_total(
        tmp_path=None):
    import tempfile
    from goldenswing.execution.terminal_continuity import (
        MAX_POLICY_SECONDS)
    assert MAX_POLICY_SECONDS == 158112000
    merged = normalize_continuity_policy({
        "expected_cadence_seconds": MAX_POLICY_SECONDS,
        "max_gap_seconds": MAX_POLICY_SECONDS,
        "stale_after_seconds": MAX_POLICY_SECONDS})
    assert merged["stale_after_seconds"] == MAX_POLICY_SECONDS
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        for value in (MAX_POLICY_SECONDS + 1, 10 ** 18):
            try:
                normalize_continuity_policy({name: value})
            except ValueError as exc:
                assert "exceeds_max_seconds" in str(exc)
            else:
                raise AssertionError(f"huge policy accepted: {name}")
    # CLI huge flag: named exit 2, never OverflowError traceback.
    tmp = Path(tmp_path or tempfile.mkdtemp())
    bundle_path = tmp / "bundle.json"
    bundle_path.write_text(json.dumps(
        forged_live(datetime.now(timezone.utc), 0)))
    run = _cli("monitor", "--current-bundle", str(bundle_path),
               "--stale-after-seconds", str(10 ** 18))
    assert run.returncode == 2, run.stderr
    assert "exceeds_max_seconds" in run.stderr
    assert "Traceback" not in run.stderr
    # Forged receipt carrying a huge policy verifies
    # inconsistent by name; verify is total, never crashes.
    bundles = hourly_bundles()
    receipt = monitor(bundles)
    forged = copy.deepcopy(receipt)
    forged["policy"]["stale_after_seconds"] = 10 ** 18
    forged = _rehash_continuity(forged)
    verdict = verify_continuity(
        forged, bundles, index=indexed_archive(
            bundles, NOW + 2 * HOUR + timedelta(minutes=30)),
        now=NOW + 4 * HOUR, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("receipt_policy_invalid" in finding
               and "exceeds_max_seconds" in finding
               for finding in verdict["findings"]), verdict
    assert verdict["sent"] is False
    assert verdict["external_send"] is False
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False


def test_bundle_paths_bound_and_claim_scope_forgery_named():
    """#17 index labels + #16 claim scope, consumed honestly.

    An index built with bundle_path labels mismatches by name
    when labels are not supplied, completes when they are, and
    a re-hashed receipt claiming capture authenticity (or an
    upgraded claim scope) verifies inconsistent by name.
    """
    bundles = hourly_bundles()
    names = ["a-demo.json", "b-demo.json", "c-real.json"]
    index = build_archive_index(
        bundles, created_at=NOW + 3 * HOUR, identity_key=KEY,
        bundle_paths=names)
    unlabelled = monitor(bundles, index=index)
    assert unlabelled["status"] == "inconsistent"
    assert any("bundle_path_mismatch" in f
               for f in unlabelled["inconsistent_findings"])
    labelled = monitor(bundles, index=index, bundle_paths=names)
    assert labelled["status"] == "complete", labelled["findings"]
    assert labelled["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert labelled["capture_authenticity_proven"] is False
    verdict = verify_continuity(
        labelled, bundles, index=index, now=NOW + DAY,
        identity_key=KEY, bundle_paths=names)
    assert verdict["status"] == "complete"
    assert verdict["capture_authenticity_proven"] is False
    for mutate, finding in (
            (lambda r: r.update(
                capture_authenticity_proven=True),
             "receipt_capture_authenticity_claimed"),
            (lambda r: r.update(
                claim_scope="capture_authenticity_proven"),
             "receipt_claim_scope_mismatch")):
        forged = copy.deepcopy(labelled)
        mutate(forged)
        verdict = verify_continuity(
            _rehash_continuity(forged), bundles, index=index,
            now=NOW + DAY, identity_key=KEY, bundle_paths=names)
        assert verdict["status"] == "inconsistent", finding
        assert finding in verdict["inconsistent_findings"]
        assert verdict["sent"] is False
        assert verdict["external_send"] is False
        assert verdict["deleted"] is False


def test_continuity_identity_key_id_grouping():
    from goldenswing.execution.terminal_evidence import (
        identity_key_id)
    bundles = hourly_bundles()
    receipt = monitor(bundles)
    label = identity_key_id(KEY.encode())
    for env in ("demo", "real"):
        block = receipt["identity"]["environments"][env]
        assert block["key_ids"] == [label]
        assert block["distinct_key_ids"] == 1
        assert block["key_id_transitions"] == []
        assert block["unlabelled_key_id_bundles"] == 0


def test_legacy_policy_receipt_blocked_never_tamper():
    # Pre-allow-key mint: exact old policy key set, self-hash
    # over the legacy body.  Verifies blocked by name, never
    # complete, never inconsistent for the missing key alone.
    bundles = hourly_bundles()
    index = indexed_archive(
        bundles, NOW + 2 * HOUR + timedelta(minutes=30))
    receipt = monitor(bundles, index=index)
    assert receipt["status"] == "complete"
    legacy = copy.deepcopy(receipt)
    del legacy["policy"]["allow_demo_identity_change"]
    legacy = _rehash_continuity(legacy)
    verdict = verify_continuity(
        legacy, bundles, index=index, identity_key=KEY)
    assert verdict["status"] == "blocked", verdict
    assert verdict["ok"] is False
    assert verdict["blocked_findings"] == [
        "receipt_legacy_policy_allow_demo_identity_change_"
        "unbound"]
    assert verdict["inconsistent_findings"] == []
    assert verdict["live_allowed"] is False
    # Caller declaring allow=true against legacy mismatches.
    declared = verify_continuity(
        legacy, bundles, index=index, identity_key=KEY,
        policy=dict(HOURLY, allow_demo_identity_change=True))
    assert declared["status"] == "inconsistent"
    assert "receipt_policy_mismatch" in \
        declared["inconsistent_findings"]
    # Any other divergence stays tamper-class.
    tampered = copy.deepcopy(legacy)
    tampered["counts"] = dict(tampered["counts"], bundles=99)
    verdict = verify_continuity(
        _rehash_continuity(tampered), bundles, index=index,
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    # Missing a second policy key is not the legacy shape.
    shrunk = copy.deepcopy(legacy)
    del shrunk["policy"]["require_index"]
    verdict = verify_continuity(
        _rehash_continuity(shrunk), bundles, index=index,
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "receipt_policy_mismatch" in \
        verdict["inconsistent_findings"]


def test_per_role_anchors_before_audit_retention():
    from goldenswing.execution.terminal_snapshot_archive import (
        build_index_anchor)
    bundles = demo_real_middle()
    before_index = build_archive_index(
        bundles, created_at=NOW + timedelta(hours=4),
        identity_key=KEY)
    before_anchor = build_index_anchor(
        before_index, anchored_at=NOW + timedelta(hours=5),
        role="before", now=PLAN_NOW)
    plan = plan_retention(
        bundles, index=before_index, now=PLAN_NOW,
        policy=POLICY, identity_key=KEY,
        before_index_anchor=before_anchor)
    assert plan["status"] == "complete", plan["findings"]
    remaining = [bundles[0], bundles[2], bundles[3]]
    rebuilt = build_archive_index(
        remaining, created_at=PLAN_NOW + timedelta(hours=1),
        identity_key=KEY)
    # Audit anchor binds the plan, minted after the plan
    # and before the audit; retention anchor binds plan +
    # audit + discontinuity, minted after the audit
    # receipt exists and judged post-receipt here.
    audit_anchor = build_index_anchor(
        rebuilt, anchored_at=PLAN_NOW + timedelta(hours=2),
        role="audit", retention_plan=plan, now=AUDIT_NOW)
    assert audit_anchor["schema"].endswith("/3")
    assert audit_anchor["retention_plan_hash"] \
        == plan["plan_hash"]
    assert audit_anchor["retention_audit_hash"] is None
    audit = audit_retention(
        plan, bundles, remaining, before_index=before_index,
        current_index=rebuilt, now=AUDIT_NOW, identity_key=KEY,
        before_index_anchor=before_anchor)
    assert audit["status"] == "complete", audit["findings"]
    assert audit["index"]["index_anchors"]["before"][
        "declared_match"] is True
    assert audit["index"]["index_anchors"]["retention"][
        "anchored"] is False
    assert audit["index"]["index_anchors"]["retention"][
        "declared_match"] is False
    assert "external_retention_index_anchor_owed" \
        in audit["owed"]
    retention_anchor = build_index_anchor(
        rebuilt, anchored_at=AUDIT_NOW + timedelta(minutes=30),
        role="retention", retention_plan=plan,
        retention_audit=audit, before_index=before_index,
        now=AUDIT_NOW + HOUR)
    assert retention_anchor["retention_plan_hash"] \
        == plan["plan_hash"]
    assert retention_anchor["retention_audit_hash"] \
        == audit["audit_hash"]
    assert retention_anchor["retention_discontinuity"][
        "kind"] == "prune_rebuild"
    assert retention_anchor["retention_discontinuity"][
        "before_index_hash"] == before_index["index_hash"]
    # Presenting the bound retention anchor back into
    # the audit is self-reference, blocked by name.
    self_ref = audit_retention(
        plan, bundles, remaining, before_index=before_index,
        current_index=rebuilt, now=AUDIT_NOW + HOUR,
        identity_key=KEY,
        before_index_anchor=before_anchor,
        retention_index_anchor=retention_anchor)
    assert self_ref["status"] == "blocked"
    assert any("self_reference" in f
               for f in self_ref["findings"])
    receipt = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + HOUR, identity_key=KEY,
        before_index_anchor=before_anchor,
        audit_index_anchor=audit_anchor,
        retention_index_anchor=retention_anchor)
    anchors = receipt["archive"]["index_anchors"]
    assert anchors["before"]["declared_match"] is True
    assert anchors["audit"]["declared_match"] is True
    assert anchors["retention"]["declared_match"] is True
    assert anchors["audit"]["binding_status"] \
        == "declared_bound"
    assert anchors["audit"]["declared_bound_plan_hash"] \
        == plan["plan_hash"]
    assert anchors["retention"]["binding_status"] \
        == "declared_bound"
    assert anchors["retention"][
        "declared_bound_audit_hash"] == audit["audit_hash"]
    assert anchors["retention"]["anchor_hash"] \
        == retention_anchor["anchor_hash"]
    assert anchors["retention"][
        "retention_discontinuity"]["kind"] \
        == "prune_rebuild"
    assert all(v["anchored"] is False
               for v in anchors.values()
               if isinstance(v, dict))
    assert "external_before_index_anchor_owed" \
        not in receipt["owed"]
    assert "external_audit_index_anchor_owed" \
        not in receipt["owed"]
    assert "external_anchor_provenance_owed" in receipt["owed"]
    assert not any("anchor" in f
                   for f in receipt["findings"]), \
        receipt["findings"]
    # Hash-only retention input in a bound slot blocks:
    # a bare index hash binds no plan/audit.
    hash_only = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + HOUR, identity_key=KEY,
        before_index_anchor=before_anchor,
        audit_index_anchor=audit_anchor,
        expected_retention_index_hash=rebuilt["index_hash"])
    assert hash_only["status"] == "blocked"
    assert any("unbound_hash_only" in f
               for f in hash_only["findings"])
    # Unbound legacy /2 retention record blocks where
    # binding is in play -- no presenter opt-out.
    legacy = {k: v for k, v in retention_anchor.items()
              if k not in ("retention_plan_hash",
                           "retention_audit_hash",
                           "retention_discontinuity",
                           "anchor_hash")}
    legacy["schema"] = \
        "goldenswing-terminal-index-anchor/2"
    from goldenswing.execution.terminal_snapshot_archive \
        import _ANCHOR_HONESTY_V2, _hash as _anchor_hash
    legacy["honesty_bound"] = _ANCHOR_HONESTY_V2
    legacy["anchor_hash"] = _anchor_hash(legacy)
    unbound = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + HOUR, identity_key=KEY,
        before_index_anchor=before_anchor,
        audit_index_anchor=audit_anchor,
        retention_index_anchor=legacy)
    assert unbound["status"] == "blocked"
    assert any("retention_binding_unbound_legacy" in f
               for f in unbound["findings"])
    assert "external_anchor_remint_v3_owed" \
        in unbound["owed"]
    # Only-current anchor discharges only current owed.
    current_anchor = build_index_anchor(
        rebuilt, anchored_at=PLAN_NOW + timedelta(hours=2),
        role="current", schema_v2=True, now=AUDIT_NOW)
    receipt2 = monitor_continuity(
        remaining, index=rebuilt, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW + HOUR, identity_key=KEY,
        index_anchor=current_anchor)
    assert "external_before_index_anchor_owed" \
        in receipt2["owed"]
    assert "external_audit_index_anchor_owed" \
        in receipt2["owed"]
    # Same anchor object aliased across roles blocks.
    receipt3 = monitor_continuity(
        remaining, index=rebuilt, now=AUDIT_NOW + HOUR,
        identity_key=KEY, index_anchor=before_anchor,
        before_index=before_index,
        before_index_anchor=before_anchor)
    assert any("index_anchor_aliased_across_roles" in f
               for f in receipt3["findings"])
    assert receipt3["live_allowed"] is False


def test_legacy_policy_filled_validates_values():
    legacy = normalize_continuity_policy()
    del legacy["allow_demo_identity_change"]
    filled = legacy_policy_filled(legacy)
    assert filled == {**legacy,
                      "allow_demo_identity_change": False}
    # Exact key set, invalid value: not the legacy shape.
    for key, value in (
            ("expected_cadence_seconds", "garbage"),
            ("max_gap_seconds", -5),
            ("require_index", "yes"),
            ("expected_symbol", "bad symbol")):
        bad = dict(legacy)
        bad[key] = value
        assert legacy_policy_filled(bad) is None, key
    # Health extra keys are bool policy keys.
    with_extra = {**legacy, "require_continuity_receipt": True}
    assert legacy_policy_filled(
        with_extra,
        extra_keys={"require_continuity_receipt"}) is not None
    with_extra["require_continuity_receipt"] = "yes"
    assert legacy_policy_filled(
        with_extra,
        extra_keys={"require_continuity_receipt"}) is None
    # Garbage shapes refuse as None, never crash or echo.
    assert legacy_policy_filled("garbage") is None
    assert legacy_policy_filled(legacy, extra_keys=123) is None
    assert legacy_policy_filled(legacy, extra_keys="x") is None
    assert legacy_policy_filled(
        legacy, extra_keys={"require_index"}) is None
