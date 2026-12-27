"""Terminal health scorecard proof: grades named, not invented.

A forged archive+plan+prune+index+audit+continuity+archive
verdict chain of live-shaped bundles can score complete at
full marks -- the stated honesty bound, tested here so nobody
upgrades the claim.  Named owed (external index anchor,
private snapshot storage) degrades the grade; consistency is
never capture authenticity.  Live proof remains the host
run, demo first, kept.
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
    monitor_continuity, verify_continuity)
from goldenswing.execution.terminal_health import (
    COMPONENT_NAMES, HEALTH_GRADES, normalize_health_policy,
    score_terminal_health, verify_terminal_health)
from goldenswing.execution.terminal_snapshot_archive import (
    audit_archive)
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
                    "producer_receipt_hash"],
                    symbol_digits=(manifest.get("symbol") or {}).get("digits"),
                    symbol_point=(manifest.get("symbol") or {}).get("point"))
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




def component(receipt, name):
    return next(c for c in receipt["components"]
                if c["name"] == name)


def score(bundles, index=None, now=None, policy=None, **kw):
    if index is None and bundles:
        last = max(
            datetime.fromisoformat(
                b["manifest"]["captured_at"].replace(
                    "Z", "+00:00")) for b in bundles)
        index = indexed_archive(bundles, last + timedelta(minutes=30))
    return score_terminal_health(
        bundles, index=index, now=now or NOW + 3 * HOUR,
        policy=policy or HOURLY, identity_key=KEY, **kw)


def verdicts_at(bundles, index, now, policy=None, **kw):
    """Continuity receipt + archive verdict at the scored instant."""
    continuity = monitor_continuity(
        bundles, index=index, now=now,
        policy=policy or HOURLY, identity_key=KEY, **kw)
    archive = audit_archive(
        bundles, index=index, now=now, identity_key=KEY)
    return continuity, archive


def _rehash_health(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["health_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "health_hash"})
    return receipt


CHAIN_POLICY = {"expected_cadence_seconds": 3600,
                "max_gap_seconds": 5400,
                "stale_after_seconds": 60 * 86400,
                "require_retention_chain": True,
                "require_continuity_receipt": True,
                "require_archive_verdict": True}


def explained_chain():
    """Prune-explained gap chain: complete, cadence degraded."""
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    chain_kw = dict(retention_plan=plan, retention_audit=audit,
                    before_bundles=bundles,
                    before_index=before_index)
    continuity_policy = {
        k: v for k, v in CHAIN_POLICY.items()
        if not k.startswith("require_") or k
        == "require_retention_chain"}
    continuity, archive = verdicts_at(
        remaining, rebuilt, AUDIT_NOW, continuity_policy,
        **chain_kw)
    receipt = score_terminal_health(
        remaining, index=rebuilt, now=AUDIT_NOW,
        policy=CHAIN_POLICY, identity_key=KEY,
        continuity_receipt=continuity, archive_verdict=archive,
        **chain_kw)
    return (bundles, plan, before_index, remaining, rebuilt,
            audit, continuity, archive, receipt)


def healthy_chain():
    """Forged-live no-candidate chain, complete at full marks.

    The honesty bound in one fixture: every bundle is forged
    live-shaped, yet archive+plan+audit+continuity+archive
    verdict all recompute-agree.  The grade is degraded, not
    healthy: named owed is still outstanding.
    """
    bundles = hourly_bundles()
    index = indexed_archive(
        bundles, NOW + 2 * HOUR + timedelta(minutes=5))
    plan = plan_retention(
        bundles, index=index,
        now=NOW + 2 * HOUR + timedelta(minutes=10),
        policy=POLICY, identity_key=KEY)
    assert plan["status"] == "complete"
    audit = audit_retention(
        plan, bundles, bundles, before_index=index,
        current_index=index,
        now=NOW + 2 * HOUR + timedelta(minutes=20),
        identity_key=KEY)
    assert audit["status"] == "complete"
    assert audit["phase"] == "no_candidates"
    scored = NOW + 2 * HOUR + timedelta(minutes=30)
    policy = dict(HOURLY, require_retention_chain=True,
                  require_continuity_receipt=True,
                  require_archive_verdict=True)
    chain_kw = dict(retention_plan=plan, retention_audit=audit,
                    before_bundles=bundles, before_index=index)
    continuity_policy = dict(HOURLY, require_retention_chain=True)
    continuity, archive = verdicts_at(
        bundles, index, scored, continuity_policy, **chain_kw)
    receipt = score_terminal_health(
        bundles, index=index, now=scored, policy=policy,
        identity_key=KEY, continuity_receipt=continuity,
        archive_verdict=archive, **chain_kw)
    return (bundles, index, plan, audit, continuity, archive,
            receipt)



def test_forged_chain_complete_degraded_by_named_owed():
    # Every bundle is forged live-shaped; the full chain still
    # scores complete at 10000.  That is the named honesty
    # bound, not a live claim -- and named owed degrades the
    # grade instead of letting it read silently healthy.
    (bundles, index, plan, audit, continuity, archive,
     receipt) = healthy_chain()
    assert receipt["status"] == "complete"
    assert receipt["ok"] is True
    assert receipt["health_grade"] == "degraded"
    assert receipt["score_bps"] == 10000
    assert receipt["claim_scope"] == \
        "consistency_only_not_capture_authenticity"
    assert receipt["capture_authenticity_proven"] is False
    assert "external_index_anchor_owed" in receipt["owed"]
    assert "private_snapshot_storage_owed" in receipt["owed"]
    assert "owed:external_index_anchor_owed" in \
        receipt["warnings"]
    assert [c["name"] for c in receipt["components"]] == \
        list(COMPONENT_NAMES)
    archive_c = component(receipt, "archive_integrity")
    assert archive_c["grade"] == "degraded"
    assert archive_c["basis"]["index_anchored"] is False
    assert "external_index_anchor_owed" in \
        archive_c["basis"]["owed"]
    assert all(c["grade"] == "healthy"
               for c in receipt["components"]
               if c["name"] != "archive_integrity")
    assert all(c["score_bps"] == 10000
               for c in receipt["components"])
    assert set(receipt["weakest_components"]) == \
        set(COMPONENT_NAMES)
    consumed = receipt["consumed_verdicts"]
    assert consumed["continuity"]["agrees"] is True
    assert consumed["archive"]["agrees"] is True
    assert consumed["retention_audit"]["agrees"] is True
    assert consumed["retention_audit"]["supplied_phase"] == \
        "no_candidates"
    assert receipt["deleted"] is False
    assert receipt["execution"]["sent"] is False
    assert receipt["execution"]["external_send"] is False
    assert receipt["execution"]["refusal"] == \
        "terminal_health_never_deletes_or_sends"
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False
    assert "forged" in receipt["honesty_bound"]
    assert "Broker" not in repr(receipt)
    verdict = verify_terminal_health(
        receipt, bundles, index=index, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=index, continuity_receipt=continuity,
        archive_verdict=archive, now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["health_grade"] == "degraded"
    assert verdict["capture_authenticity_proven"] is False
    assert verdict["score_bps"] == 10000
    assert verdict["recomputed_health_hash"] == \
        receipt["health_hash"]
    assert verdict["sent"] is False


def test_complete_without_chain_degraded_unknown_retention():
    bundles = hourly_bundles()
    receipt = score(bundles)
    assert receipt["status"] == "complete" and receipt["ok"]
    # ok is not healthy: no retention chain supplied, so that
    # component is unknown and the grade is degraded even
    # though every known score is 10000.
    assert receipt["health_grade"] == "degraded"
    assert receipt["score_bps"] == 10000
    retention = component(receipt, "retention_chain")
    assert retention["grade"] == "unknown"
    assert retention["score_bps"] is None
    assert retention["score_basis"] == \
        "unknown_no_retention_chain_supplied"
    assert "retention_chain" not in receipt["weakest_components"]
    assert receipt["consumed_verdicts"]["continuity"][
        "present"] is False
    assert receipt["consumed_verdicts"]["retention_audit"][
        "agrees"] is None
    # Authentic degraded verifies complete, grade degraded.
    index = indexed_archive(bundles, NOW + 2 * HOUR
                            + timedelta(minutes=30))
    verdict = verify_terminal_health(
        receipt, bundles, index=index, now=NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "complete"
    assert verdict["health_grade"] == "degraded"


def test_late_gap_degraded_cadence_score_named():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(seconds=6000), 0),
               forged_live(NOW + timedelta(seconds=9600), 2)]
    receipt = score(
        bundles, now=NOW + timedelta(seconds=9600 + 1800))
    assert receipt["status"] == "complete"
    assert receipt["health_grade"] == "degraded"
    cadence = component(receipt, "cadence")
    assert cadence["grade"] == "degraded"
    # 1 ok gap of 2, named in the basis beside the score.
    assert cadence["score_bps"] == 5000
    assert cadence["basis"]["gaps"] == 2
    assert cadence["basis"]["gaps_ok"] == 1
    assert cadence["basis"]["gaps_late"] == 1
    assert "gaps_ok" in cadence["score_basis"]
    assert receipt["score_bps"] == 5000
    assert receipt["weakest_components"] == ["cadence"]


def test_exceeded_gap_critical_blocked_authentic_verify():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + 5 * HOUR, 0),
               forged_live(NOW + 6 * HOUR, 2)]
    index = indexed_archive(
        bundles, NOW + 6 * HOUR + timedelta(minutes=30))
    receipt = score(bundles, index=index, now=NOW + 7 * HOUR)
    assert receipt["status"] == "blocked" and not receipt["ok"]
    assert receipt["health_grade"] == "critical"
    cadence = component(receipt, "cadence")
    assert cadence["grade"] == "critical"
    assert cadence["basis"]["gaps_exceeded"] == 1
    assert cadence["basis"]["estimated_missing_captures"] == 4
    assert any(f.startswith("capture_gap_exceeded")
               for f in cadence["findings"])
    verdict = verify_terminal_health(
        receipt, bundles, index=index, now=NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["receipt_status"] == "blocked"
    assert verdict["health_grade"] == "critical"
    assert any(f.startswith("receipt_authentic_but_blocked")
               for f in verdict["blocked_findings"])


def test_stale_critical_and_late_staleness_formula():
    bundles = hourly_bundles()
    stale = score(bundles, now=NOW + 6 * HOUR)
    assert stale["status"] == "blocked"
    assert stale["health_grade"] == "critical"
    staleness = component(stale, "staleness")
    assert staleness["grade"] == "critical"
    assert staleness["score_bps"] == 0
    assert staleness["basis"]["status"] == "stale"
    assert "fresh_host_capture_owed" in stale["owed"]
    # Late: age 5400, cadence 3600, stale-after 7200 ->
    # 10000*(7200-5400)//(7200-3600) = 5000, degraded, ok.
    late = score(bundles,
                 now=NOW + 2 * HOUR + timedelta(seconds=5400))
    assert late["status"] == "complete" and late["ok"]
    assert late["health_grade"] == "degraded"
    staleness = component(late, "staleness")
    assert staleness["grade"] == "degraded"
    assert staleness["score_bps"] == 5000
    assert staleness["basis"]["last_capture_age_seconds"] == 5400
    assert "stale_after_seconds-age_seconds" in \
        staleness["score_basis"]


def test_identity_drift_critical_component_score():
    bundles = [forged_live(NOW, 0, login=123456),
               forged_live(NOW + HOUR, 0, login=999999),
               forged_live(NOW + 2 * HOUR, 2, login=123456)]
    receipt = score(bundles)
    assert receipt["status"] == "blocked"
    assert receipt["health_grade"] == "critical"
    drift = component(receipt, "identity_drift")
    assert drift["grade"] == "critical"
    # 5 of 6 named drift checks pass (build checks pass).
    assert drift["score_bps"] == 8333
    assert drift["basis"]["checks"][
        "login_stable_all_environments"] is False
    assert drift["basis"]["login_transitions"] == 1
    assert "account_identity_drift:demo:entry_0->entry_1" in \
        drift["findings"]
    assert "999999" not in repr(receipt)
    server = score([forged_live(NOW, 0, server="Broker-A"),
                    forged_live(NOW + HOUR, 0, server="Broker-B"),
                    forged_live(NOW + 2 * HOUR, 2,
                                server="Broker-A")])
    assert component(server, "identity_drift")["grade"] == \
        "critical"
    assert "Broker-A" not in repr(server)


def test_symbol_variant_allowed_degraded_not_allowed_critical():
    bundles = [forged_symbol(NOW, "XAUUSD"),
               forged_symbol(NOW + HOUR, "XAUUSD.m"),
               forged_symbol(NOW + 2 * HOUR, "XAUUSD.m", 2)]
    blocked = score(bundles)
    assert blocked["status"] == "blocked"
    assert component(blocked, "identity_drift")["grade"] == \
        "critical"
    allowed = score(bundles, policy={
        **HOURLY, "allow_symbol_variant_change": True})
    assert allowed["status"] == "complete"
    assert allowed["health_grade"] == "degraded"
    drift = component(allowed, "identity_drift")
    assert drift["grade"] == "degraded"
    assert drift["score_bps"] == 8333
    assert drift["basis"]["symbol_variants"] == \
        ["XAUUSD", "XAUUSD.m"]


def test_demo_first_broken_critical_chronology_score():
    bundles = [forged_live(NOW, 2),
               forged_live(NOW + HOUR, 0),
               forged_live(NOW + 2 * HOUR, 2)]
    receipt = score(bundles)
    assert receipt["status"] == "blocked"
    assert receipt["health_grade"] == "critical"
    demo = component(receipt, "demo_real_chronology")
    assert demo["grade"] == "critical"
    assert demo["basis"]["demo_first_required"] is True
    assert demo["basis"]["demo_first_satisfied"] is False
    assert demo["basis"]["checks"][
        "demo_first_satisfied_or_not_required"] is False
    assert demo["basis"]["demo_binding"] == \
        "symbol+symbol_spec+server_hmac+login_hmac"
    assert any(f.startswith("demo_before_first_real")
               for f in demo["findings"])
    assert "live_demo_capture_owed" in receipt["owed"]


def test_explained_gap_chain_degraded_retention_healthy():
    (bundles, plan, before_index, remaining, rebuilt, audit,
     continuity, archive, receipt) = explained_chain()
    assert receipt["status"] == "complete", receipt["findings"]
    # Prune-explained gap is a warning: cadence degraded at
    # full score, overall degraded, retention chain healthy.
    assert receipt["health_grade"] == "degraded"
    cadence = component(receipt, "cadence")
    assert cadence["grade"] == "degraded"
    assert cadence["score_bps"] == 10000
    assert cadence["basis"][
        "gaps_explained_by_retention_prune"] == 1
    retention = component(receipt, "retention_chain")
    assert retention["grade"] == "healthy"
    assert retention["score_bps"] == 10000
    assert all(retention["basis"]["checks"].values())
    assert receipt["consumed_verdicts"]["continuity"][
        "agrees"] is True
    assert receipt["consumed_verdicts"]["archive"][
        "agrees"] is True
    assert receipt["consumed_verdicts"]["retention_audit"][
        "agrees"] is True


def test_required_verdicts_missing_blocked_by_name():
    bundles = hourly_bundles()
    policy = dict(HOURLY, require_continuity_receipt=True,
                  require_archive_verdict=True)
    receipt = score(bundles, policy=policy)
    assert receipt["status"] == "blocked"
    assert receipt["health_grade"] == "critical"
    assert "continuity_receipt_required_missing" in \
        receipt["blocked_findings"]
    assert "archive_verdict_required_missing" in \
        receipt["blocked_findings"]
    assert "continuity_receipt_owed" in receipt["owed"]
    assert "archive_verdict_owed" in receipt["owed"]


def test_stale_or_forged_supplied_verdicts_inconsistent():
    bundles = hourly_bundles()
    index = indexed_archive(bundles, NOW + 3 * HOUR)
    # Verdicts from an earlier instant mismatch at scored_at.
    stale_continuity, stale_archive = verdicts_at(
        bundles, index, NOW + 2 * HOUR + timedelta(minutes=30))
    receipt = score_terminal_health(
        bundles, index=index, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY, continuity_receipt=stale_continuity,
        archive_verdict=stale_archive)
    assert receipt["status"] == "inconsistent"
    assert receipt["health_grade"] == "critical"
    assert "continuity_receipt_mismatch_recomputed_at_scored_at" \
        in receipt["inconsistent_findings"]
    assert "archive_verdict_mismatch_recomputed_at_scored_at" \
        in receipt["inconsistent_findings"]
    assert receipt["consumed_verdicts"]["continuity"][
        "agrees"] is False
    # Forged sent/live claims inside a supplied verdict, even
    # re-hashed, are inconsistent by name.
    continuity, archive = verdicts_at(
        bundles, index, NOW + 3 * HOUR)
    forged = copy.deepcopy(continuity)
    forged["alert_plan"]["sent"] = True
    forged["continuity_hash"] = _hash(
        {k: v for k, v in forged.items()
         if k != "continuity_hash"})
    receipt = score_terminal_health(
        bundles, index=index, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY, continuity_receipt=forged,
        archive_verdict=archive)
    assert receipt["status"] == "inconsistent"
    assert "continuity_receipt_alert_send_claimed" in \
        receipt["inconsistent_findings"]
    forged_archive = copy.deepcopy(archive)
    forged_archive["live_allowed"] = True
    forged_archive["verdict_hash"] = _hash(
        {k: v for k, v in forged_archive.items()
         if k != "verdict_hash"})
    receipt = score_terminal_health(
        bundles, index=index, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY, archive_verdict=forged_archive)
    assert receipt["status"] == "inconsistent"
    assert "archive_verdict_live_allowed_claimed" in \
        receipt["inconsistent_findings"]


def test_retention_chain_required_missing_and_plan_only():
    bundles = hourly_bundles()
    policy = dict(HOURLY, require_retention_chain=True)
    receipt = score(bundles, policy=policy)
    assert receipt["status"] == "blocked"
    retention = component(receipt, "retention_chain")
    assert retention["grade"] == "critical"
    assert retention["score_bps"] == 0
    # Plan supplied without its audit: continuity does not
    # block, but the component is critical and the overall
    # grade degrades -- never healthy on half a chain.
    (chain_bundles, index, plan, audit, continuity, archive,
     healthy) = healthy_chain()
    receipt = score_terminal_health(
        chain_bundles, index=index,
        now=NOW + 2 * HOUR + timedelta(minutes=30),
        policy=HOURLY, identity_key=KEY, retention_plan=plan,
        before_bundles=chain_bundles, before_index=index)
    assert receipt["status"] == "complete", receipt["findings"]
    assert receipt["health_grade"] == "degraded"
    retention = component(receipt, "retention_chain")
    assert retention["grade"] == "critical"
    # Only plan_present of 6 named checks passes.
    assert retention["score_bps"] == 10000 // 6
    assert receipt["weakest_components"] == ["retention_chain"]


def test_remaining_missing_inconsistent_retention_critical():
    bundles, plan, before_index, remaining, rebuilt, audit = \
        chain_scenario()
    shrunk = remaining[:2]
    shrunk_index = indexed_archive(shrunk, AUDIT_NOW)
    policy = {"expected_cadence_seconds": 3600,
              "max_gap_seconds": 7200,
              "stale_after_seconds": 60 * 86400,
              "require_retention_chain": True}
    receipt = score_terminal_health(
        shrunk, index=shrunk_index, retention_plan=plan,
        retention_audit=audit, before_bundles=bundles,
        before_index=before_index, audit_index=rebuilt,
        now=AUDIT_NOW, policy=policy, identity_key=KEY)
    assert receipt["status"] == "inconsistent"
    assert receipt["health_grade"] == "critical"
    retention = component(receipt, "retention_chain")
    assert retention["grade"] == "critical"
    assert retention["basis"]["checks"][
        "remaining_all_present"] is False
    assert any(f.startswith(
        "retention_audit_remaining_missing_from_current")
        for f in retention["findings"])


def test_forged_health_receipt_claims_inconsistent():
    bundles = hourly_bundles()
    index = indexed_archive(bundles, NOW + 2 * HOUR
                            + timedelta(minutes=30))
    good = score(bundles, index=index)
    assert good["health_grade"] == "degraded"
    cases = []
    promoted = copy.deepcopy(good)
    promoted["health_grade"] = "healthy"
    cases.append((promoted,
                  "health_grade_promoted_to_healthy_over_degraded"))
    inflated = copy.deepcopy(good)
    inflated["components"][1]["score_bps"] = 10000
    inflated["score_bps"] = 10000
    # good already scores 10000 overall; inflate via a late
    # receipt instead below.  Here claim agreement forged:
    agreed = copy.deepcopy(good)
    agreed["consumed_verdicts"]["continuity"]["agrees"] = True
    cases.append((agreed,
                  "consumed_continuity_agreement_forged"))
    vocab = copy.deepcopy(good)
    vocab["health_grade"] = "excellent"
    cases.append((vocab,
                  "receipt_health_grade_outside_closed_vocab"))
    comp_vocab = copy.deepcopy(good)
    comp_vocab["components"][0]["grade"] = "great"
    cases.append(
        (comp_vocab,
         "receipt_component_grade_outside_closed_vocab"))
    deleted = copy.deepcopy(good)
    deleted["deleted"] = True
    cases.append((deleted, "receipt_deleted_claimed"))
    sent = copy.deepcopy(good)
    sent["execution"]["sent"] = True
    cases.append((sent, "receipt_send_claimed"))
    live = copy.deepcopy(good)
    live["live_allowed"] = True
    cases.append((live, "receipt_live_allowed_claimed"))
    promotion = copy.deepcopy(good)
    promotion["promotion_authorized"] = True
    cases.append((promotion, "receipt_promotion_claimed"))
    for forged, expected in cases:
        verdict = verify_terminal_health(
            _rehash_health(forged), bundles, index=index,
            now=NOW + DAY, identity_key=KEY)
        assert verdict["status"] == "inconsistent", expected
        assert expected in verdict["inconsistent_findings"], \
            (expected, verdict["inconsistent_findings"])
    # Inflated score over a degraded cadence receipt.
    late_bundles = [forged_live(NOW, 0),
                    forged_live(NOW + timedelta(seconds=6000), 0),
                    forged_live(NOW + timedelta(seconds=9600), 2)]
    late_index = indexed_archive(
        late_bundles, NOW + timedelta(seconds=9600 + 900))
    late = score(late_bundles, index=late_index,
                 now=NOW + timedelta(seconds=9600 + 1800))
    assert late["score_bps"] == 5000
    forged = copy.deepcopy(late)
    forged["score_bps"] = 10000
    forged["health_grade"] = "healthy"
    forged["status"] = "complete"
    verdict = verify_terminal_health(
        _rehash_health(forged), late_bundles, index=late_index,
        now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "health_score_inflated" in \
        verdict["inconsistent_findings"]
    assert "health_grade_promoted_to_healthy_over_degraded" in \
        verdict["inconsistent_findings"]
    # Blocked receipt re-hashed to complete/healthy.
    stale = score(bundles, index=index, now=NOW + 6 * HOUR)
    forged = copy.deepcopy(stale)
    forged["status"] = "complete"
    forged["ok"] = True
    forged["health_grade"] = "healthy"
    verdict = verify_terminal_health(
        _rehash_health(forged), bundles, index=index,
        now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert "health_status_promoted_to_complete_over_blocked" in \
        verdict["inconsistent_findings"]


def test_empty_archive_unknown_grade_no_score():
    receipt = score_terminal_health(
        [], now=NOW, policy=HOURLY, identity_key=KEY)
    assert receipt["status"] == "blocked"
    assert receipt["health_grade"] == "unknown"
    assert receipt["score_bps"] is None
    assert receipt["weakest_components"] == []
    assert all(c["grade"] == "unknown"
               for c in receipt["components"])
    assert all(c["score_bps"] is None
               for c in receipt["components"])
    assert receipt["health_grade"] in HEALTH_GRADES


def test_single_bundle_cadence_unknown_degraded():
    bundles = [forged_live(NOW, 0)]
    receipt = score(bundles, now=NOW + timedelta(minutes=30))
    assert receipt["status"] == "complete"
    assert receipt["health_grade"] == "degraded"
    cadence = component(receipt, "cadence")
    assert cadence["grade"] == "unknown"
    assert cadence["score_bps"] is None
    assert cadence["score_basis"] == \
        "unknown_no_inter_capture_gaps_to_score"


def test_tampered_bundle_archive_component_zero():
    bundles = hourly_bundles()
    bundles[1]["manifest"]["balance"] = 999999.0
    index = indexed_archive(hourly_bundles(), NOW + 3 * HOUR)
    receipt = score(bundles, index=index)
    assert receipt["status"] == "inconsistent"
    assert receipt["health_grade"] == "critical"
    archive = component(receipt, "archive_integrity")
    assert archive["grade"] == "critical"
    assert archive["score_bps"] == 0
    assert archive["basis"]["archive_status"] == "inconsistent"


def test_policy_validation_refuses_incoherent_bounds():
    for bad in ({"require_continuity_receipt": "yes"},
                {"require_archive_verdict": 1},
                {"unknown_key": True},
                {"max_gap_seconds": 60},
                {"expected_cadence_seconds": 0},
                "not-a-policy"):
        try:
            normalize_health_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"policy accepted: {bad!r}")
    merged = normalize_health_policy(
        {"require_archive_verdict": True})
    assert merged["require_archive_verdict"] is True
    assert merged["require_continuity_receipt"] is False
    assert merged["expected_cadence_seconds"] == 86400


def _cli(*argv, env_key=KEY):
    env = dict(os.environ)
    if env_key is None:
        env.pop("GS_TERMINAL_IDENTITY_KEY", None)
    else:
        env["GS_TERMINAL_IDENTITY_KEY"] = env_key
    return subprocess.run(
        [sys.executable,
         str(ROOT / "scripts" / "terminal_health.py"),
         *argv], capture_output=True, text=True, env=env)


def test_cli_score_verify_exit_codes_and_no_send(tmp_path=None):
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
    receipt_path = current_dir / "health.json"
    common = ("--current-dir", str(current_dir),
              "--index", str(index_path),
              "--expected-cadence-seconds", "3600",
              "--max-gap-seconds", "7200",
              "--stale-after-seconds", "7200")
    run = _cli("score", *common, "--out", str(receipt_path))
    assert run.returncode == 0, run.stderr
    receipt = json.loads(receipt_path.read_text())
    assert receipt["status"] == "complete"
    # No retention chain via CLI here: degraded, still exit 0.
    assert receipt["health_grade"] == "degraded"
    assert receipt["deleted"] is False
    assert "health_grade=degraded" in run.stderr
    # Receipt inside the current dir is not read as a bundle;
    # verify reuses the receipt's declared policy.
    run = _cli("verify", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--receipt", str(receipt_path))
    assert run.returncode == 0, run.stderr
    verdict = json.loads(run.stdout)
    assert verdict["status"] == "complete"
    assert verdict["health_grade"] == "degraded"
    # Stale bound of 60s vs 10-minute-old capture: exit 3.
    run = _cli("score", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--expected-cadence-seconds", "3600",
               "--max-gap-seconds", "7200",
               "--stale-after-seconds", "60")
    assert run.returncode == 3
    stale = json.loads(run.stdout)
    assert stale["health_grade"] == "critical"
    assert component(stale, "staleness")["score_bps"] == 0
    # Forged receipt claiming healthy: exit 3.
    forged = copy.deepcopy(receipt)
    forged["health_grade"] = "healthy"
    forged_path = tmp / "forged-health.json"
    forged_path.write_text(json.dumps(_rehash_health(forged)))
    run = _cli("verify", "--current-dir", str(current_dir),
               "--index", str(index_path),
               "--receipt", str(forged_path))
    assert run.returncode == 3
    assert "health_grade_promoted_to_healthy" in run.stdout
    # Usage errors exit 2: duplicate keys, NaN, symlink,
    # oversize input, --delete/--send/--rotate flags.
    bad = tmp / "bad.json"
    bad.write_text('{"manifest": {}, "manifest": {}}')
    run = _cli("score", "--current-bundle", str(bad))
    assert run.returncode == 2
    assert "duplicate_json_key" in run.stderr
    nan = tmp / "nan.json"
    nan.write_text('{"manifest": NaN}')
    run = _cli("score", "--current-bundle", str(nan))
    assert run.returncode == 2
    assert "nonfinite_json_constant" in run.stderr
    big = tmp / "big.json"
    big.write_text('{"manifest": "' + "x" * 5_000_001 + '"}')
    run = _cli("score", "--current-bundle", str(big))
    assert run.returncode == 2
    assert "input_too_large" in run.stderr
    link = tmp / "link.json"
    try:
        link.symlink_to(current_dir / "a-demo.json")
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("score", "--current-bundle", str(link))
        assert run.returncode == 2
    for flag in ("--delete", "--send", "--rotate"):
        run = _cli("score", *common, flag)
        assert run.returncode == 2, flag
    # Identity key env-only: no key in argv is accepted as a
    # flag, and scoring without the env key does not crash.
    run = _cli("score", *common, "--identity-key", KEY)
    assert run.returncode == 2
    # The scorecard deleted/rewrote nothing on disk.
    for name in names:
        assert (current_dir / name).exists()
    assert index_path.exists()


def test_garbage_inputs_never_crash():
    (bundles, plan, before_index, remaining, rebuilt, audit,
     continuity, archive, good) = explained_chain()
    for garbage_bundles, garbage_plan, garbage_audit in (
            (None, plan, audit),
            (42, plan, audit),
            ("archive", plan, audit),
            ([None, 42, "x", {"manifest": []}], plan, audit),
            (remaining, 42, audit),
            (remaining, plan, "audit"),
            (remaining, {"deleted": True}, {"live_allowed": True}),
            ([], None, None)):
        receipt = score_terminal_health(
            garbage_bundles, index=rebuilt,
            retention_plan=garbage_plan,
            retention_audit=garbage_audit,
            before_bundles=bundles, before_index=before_index,
            continuity_receipt=continuity,
            archive_verdict=archive,
            now=AUDIT_NOW, policy=CHAIN_POLICY, identity_key=KEY)
        assert receipt["status"] in ("blocked", "inconsistent")
        assert receipt["health_grade"] in HEALTH_GRADES
        assert receipt["ok"] is False
        assert receipt["deleted"] is False
        assert receipt["live_allowed"] is False
        assert receipt["promotion_authorized"] is False
        json.dumps(receipt, default=str)
    for garbage in (None, 42, "receipt", [],
                    {"deleted": True, "live_allowed": True}):
        verdict = verify_terminal_health(
            garbage, remaining, index=rebuilt, now=AUDIT_NOW,
            identity_key=KEY)
        assert verdict["status"] == "inconsistent"
        assert verdict["ok"] is False
        json.dumps(verdict, default=str)
    # Garbage supplied verdicts grade inconsistent, not crash.
    receipt = score_terminal_health(
        remaining, index=rebuilt, now=AUDIT_NOW,
        policy=HOURLY, identity_key=KEY,
        continuity_receipt=42, archive_verdict="verdict")
    assert receipt["status"] == "inconsistent"
    assert "continuity_receipt_not_object" in \
        receipt["inconsistent_findings"]
    assert "archive_verdict_not_object" in \
        receipt["inconsistent_findings"]


def test_mutation_fuzz_no_crash_no_raw_identity_echo():
    import random
    rng = random.Random(20261226)
    (bundles, plan, before_index, remaining, rebuilt, audit,
     continuity, archive, good) = explained_chain()
    assert good["status"] == "complete"
    for _ in range(150):
        plan_m = copy.deepcopy(plan)
        audit_m = copy.deepcopy(audit)
        before_m = copy.deepcopy(bundles)
        current_m = copy.deepcopy(remaining)
        index_m = copy.deepcopy(rebuilt)
        continuity_m = copy.deepcopy(continuity)
        archive_m = copy.deepcopy(archive)
        receipt_m = copy.deepcopy(good)
        target = rng.choice([
            plan_m, audit_m, audit_m["counts"],
            before_m[0]["manifest"], current_m[0]["receipt"],
            index_m, index_m["entries"][0], continuity_m,
            continuity_m["cadence"], archive_m, receipt_m,
            receipt_m["components"][0],
            receipt_m["consumed_verdicts"]["continuity"]])
        key = rng.choice(list(target))
        target[key] = rng.choice(
            [None, 0, "x", [], {}, float("nan"), True])
        receipt = score_terminal_health(
            current_m, index=index_m, retention_plan=plan_m,
            retention_audit=audit_m, before_bundles=before_m,
            before_index=before_index,
            continuity_receipt=continuity_m,
            archive_verdict=archive_m,
            now=AUDIT_NOW, policy=CHAIN_POLICY, identity_key=KEY)
        assert receipt["status"] in (
            "complete", "blocked", "inconsistent")
        assert receipt["health_grade"] in HEALTH_GRADES
        assert [c["name"] for c in receipt["components"]] == \
            list(COMPONENT_NAMES)
        assert all(c["grade"] in HEALTH_GRADES
                   for c in receipt["components"])
        assert receipt["score_bps"] is None or \
            0 <= receipt["score_bps"] <= 10000
        assert receipt["deleted"] is False
        assert receipt["execution"]["sent"] is False
        assert receipt["live_allowed"] is False
        assert receipt["promotion_authorized"] is False
        json.dumps(receipt, default=str)
        assert "123456" not in repr(receipt["findings"])
        assert "Broker" not in repr(receipt["findings"])
        verdict = verify_terminal_health(
            receipt_m, remaining, index=rebuilt,
            retention_plan=plan, retention_audit=audit,
            before_bundles=bundles, before_index=before_index,
            continuity_receipt=continuity,
            archive_verdict=archive,
            now=AUDIT_NOW + DAY, identity_key=KEY)
        assert verdict["status"] in (
            "complete", "blocked", "inconsistent")
        assert verdict["deleted"] is False
        assert verdict["sent"] is False
        json.dumps(verdict, default=str)


def test_breaker_garbage_json_and_policy_cap(tmp_path=None):
    """PR21 Breaker breaks 1+3: deep/bigint JSON named exit 2,
    policy seconds capped, forged huge-policy receipt
    inconsistent (never OverflowError/traceback)."""
    import tempfile
    from goldenswing.execution.terminal_health import (
        MAX_POLICY_SECONDS)
    tmp = Path(tmp_path or tempfile.mkdtemp())
    deep = tmp / "deep.json"
    deep.write_text("[" * 100000 + "]" * 100000)
    run = _cli("score", "--current-bundle", str(deep))
    assert run.returncode == 2, run.stderr
    assert "malformed_json" in run.stderr
    assert "Traceback" not in run.stderr
    big = tmp / "bigint.json"
    big.write_text('{"manifest": ' + "1" * 100000 + "}")
    run = _cli("score", "--current-bundle", str(big))
    assert run.returncode == 2, run.stderr
    assert "malformed_json" in run.stderr
    assert "Traceback" not in run.stderr
    # Policy cap: at cap accepted, over cap refused by name
    # for every seconds bound, huge values included.
    merged = normalize_health_policy({
        "expected_cadence_seconds": MAX_POLICY_SECONDS,
        "max_gap_seconds": MAX_POLICY_SECONDS,
        "stale_after_seconds": MAX_POLICY_SECONDS})
    assert merged["stale_after_seconds"] == MAX_POLICY_SECONDS
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds"):
        for value in (MAX_POLICY_SECONDS + 1, 10 ** 18,
                      10 ** 100):
            try:
                normalize_health_policy({name: value})
            except ValueError as exc:
                assert "exceeds_max_seconds" in str(exc)
            else:
                raise AssertionError(
                    f"over-cap policy accepted: {name}={value}")
    # CLI huge cadence flags: usage exit 2, no traceback.
    bundle = tmp / "bundle.json"
    bundle.write_text(json.dumps({"manifest": {}}))
    run = _cli("score", "--current-bundle", str(bundle),
               "--expected-cadence-seconds", str(10 ** 18),
               "--max-gap-seconds", str(10 ** 18),
               "--stale-after-seconds", str(10 ** 18))
    assert run.returncode == 2, run.stderr
    assert "exceeds_max_seconds" in run.stderr
    assert "Traceback" not in run.stderr
    # Forged receipt carrying a huge policy verifies
    # inconsistent by name instead of crashing verify.
    (bundles, plan, before_index, remaining, rebuilt, audit,
     continuity, archive, good) = explained_chain()
    forged = copy.deepcopy(good)
    forged["policy"] = dict(
        forged["policy"],
        expected_cadence_seconds=10 ** 18,
        max_gap_seconds=10 ** 18,
        stale_after_seconds=10 ** 18)
    verdict = verify_terminal_health(
        _rehash_health(forged), remaining, index=rebuilt,
        retention_plan=plan, retention_audit=audit,
        before_bundles=bundles, before_index=before_index,
        continuity_receipt=continuity,
        archive_verdict=archive, now=AUDIT_NOW + DAY,
        identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert verdict["ok"] is False
    assert any("receipt_policy_invalid" in finding
               and "exceeds_max_seconds" in finding
               for finding in verdict["findings"]), \
        verdict["findings"]
    assert verdict["deleted"] is False
    assert verdict["sent"] is False
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False


def test_breaker_out_never_destroys_input(tmp_path=None):
    """PR21 Breaker break 2: --out resolving to any input is
    refused (input byte-identical after), and a planted
    predictable .tmp symlink is never followed."""
    import tempfile
    tmp = Path(tmp_path or tempfile.mkdtemp())
    bundle = tmp / "bundle.json"
    bundle.write_text(json.dumps({"manifest": {}}))
    original = bundle.read_bytes()
    # --out == explicit bundle input.
    run = _cli("score", "--current-bundle", str(bundle),
               "--out", str(bundle))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_input" in run.stderr
    assert bundle.read_bytes() == original
    # --out == index input.
    index = tmp / "index.json"
    index.write_text(json.dumps({"entries": []}))
    index_original = index.read_bytes()
    run = _cli("score", "--current-bundle", str(bundle),
               "--index", str(index), "--out", str(index))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_input" in run.stderr
    assert index.read_bytes() == index_original
    # --out symlink resolving to the bundle.
    link = tmp / "out-link.json"
    try:
        link.symlink_to(bundle)
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        run = _cli("score", "--current-bundle", str(bundle),
                   "--out", str(link))
        assert run.returncode == 2, run.stderr
        assert "out_is_symlink" in run.stderr
        assert bundle.read_bytes() == original
    # --out inside current dir naming an existing bundle.
    current_dir = tmp / "current"
    current_dir.mkdir()
    kept = current_dir / "a.json"
    kept.write_text(json.dumps({"manifest": {}}))
    kept_original = kept.read_bytes()
    run = _cli("score", "--current-dir", str(current_dir),
               "--out", str(kept))
    assert run.returncode == 2, run.stderr
    assert "out_resolves_to_existing_non_report" in run.stderr
    assert kept.read_bytes() == kept_original
    # Planted <out>.tmp symlink: victim untouched, output
    # written as a regular file, invariants still False.
    victim = tmp / "victim.txt"
    victim.write_text("VICTIM")
    out = tmp / "health.json"
    planted = tmp / "health.json.tmp"
    try:
        planted.symlink_to(victim)
    except (OSError, NotImplementedError):
        planted = None
    run = _cli("score", "--current-bundle", str(bundle),
               "--out", str(out))
    assert run.returncode == 3, run.stderr  # blocked evidence
    assert victim.read_text() == "VICTIM"
    assert out.is_file() and not out.is_symlink()
    receipt = json.loads(out.read_text())
    assert receipt["deleted"] is False
    assert receipt["execution"]["sent"] is False
    assert receipt["execution"]["external_send"] is False
    assert receipt["live_allowed"] is False
    assert receipt["promotion_authorized"] is False
    assert bundle.read_bytes() == original
    if planted is not None:
        assert planted.is_symlink()


def test_owed_and_claim_scope_consumed_not_silently_healthy():
    """New verdict fields consumed honestly (#15-#17 carry).

    Labelled index completes only with labels; a supplied
    verdict claiming capture authenticity / sent / an upgraded
    claim scope is inconsistent by name even re-hashed; a
    re-hashed health receipt claiming authenticity likewise.
    """
    bundles = hourly_bundles()
    names = ["a-demo.json", "b-demo.json", "c-real.json"]
    index = build_archive_index(
        bundles, created_at=NOW + 3 * HOUR, identity_key=KEY,
        bundle_paths=names)
    unlabelled = score(bundles, index=index)
    assert unlabelled["status"] == "inconsistent"
    assert any("bundle_path_mismatch" in f
               for f in unlabelled["inconsistent_findings"])
    labelled = score(bundles, index=index, bundle_paths=names)
    assert labelled["status"] == "complete", labelled["findings"]
    assert labelled["health_grade"] == "degraded"
    assert labelled["capture_authenticity_proven"] is False
    demo = component(labelled, "demo_real_chronology")
    assert demo["basis"]["checks"][
        "demo_bound_and_unexpired"] is True
    assert demo["basis"]["demo_age_seconds"] == 3600
    assert demo["basis"]["max_demo_age_seconds"] == 604800
    continuity, archive = verdicts_at(
        bundles, index, NOW + 3 * HOUR)
    # verdicts_at builds continuity without labels: rebuild
    # labelled so only the forged claim differs.
    continuity = monitor_continuity(
        bundles, index=index, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY, bundle_paths=names)
    archive = audit_archive(
        bundles, index=index, now=NOW + 3 * HOUR,
        identity_key=KEY, bundle_paths=names)
    for mutate, finding in (
            (lambda v: v.update(
                capture_authenticity_proven=True),
             "continuity_receipt_capture_authenticity_claimed"),
            (lambda v: v.update(
                claim_scope="capture_authenticity_proven"),
             "continuity_receipt_claim_scope_mismatch")):
        forged = copy.deepcopy(continuity)
        mutate(forged)
        forged["continuity_hash"] = _hash(
            {k: v for k, v in forged.items()
             if k != "continuity_hash"})
        receipt = score_terminal_health(
            bundles, index=index, now=NOW + 3 * HOUR,
            policy=HOURLY, identity_key=KEY,
            continuity_receipt=forged, archive_verdict=archive,
            bundle_paths=names)
        assert receipt["status"] == "inconsistent", finding
        assert finding in receipt["inconsistent_findings"]
    forged_archive = copy.deepcopy(archive)
    forged_archive["sent"] = True
    forged_archive["verdict_hash"] = _hash(
        {k: v for k, v in forged_archive.items()
         if k != "verdict_hash"})
    receipt = score_terminal_health(
        bundles, index=index, now=NOW + 3 * HOUR, policy=HOURLY,
        identity_key=KEY, archive_verdict=forged_archive,
        bundle_paths=names)
    assert receipt["status"] == "inconsistent"
    assert "archive_verdict_sent_claimed" in \
        receipt["inconsistent_findings"]
    forged = copy.deepcopy(labelled)
    forged["capture_authenticity_proven"] = True
    verdict = verify_terminal_health(
        _rehash_health(forged), bundles, index=index,
        now=NOW + DAY, identity_key=KEY, bundle_paths=names)
    assert verdict["status"] == "inconsistent"
    assert "receipt_capture_authenticity_claimed" in \
        verdict["inconsistent_findings"]
    assert verdict["sent"] is False
    assert verdict["external_send"] is False
    assert verdict["deleted"] is False
    assert verdict["live_allowed"] is False
    assert verdict["promotion_authorized"] is False


def test_legacy_policy_health_blocked_and_continuity_consume():
    bundles = hourly_bundles()
    index = indexed_archive(
        bundles, NOW + 2 * HOUR + timedelta(minutes=30))
    receipt = score(bundles, index=index)
    assert receipt["status"] == "complete", receipt["findings"]
    # Faithful pre-allow-key health mint: policy key absent,
    # embedded continuity hash computed under old shape.
    continuity = monitor_continuity(
        bundles, index=index, now=NOW + 3 * HOUR,
        policy=HOURLY, identity_key=KEY)
    legacy_continuity = copy.deepcopy(continuity)
    del legacy_continuity["policy"][
        "allow_demo_identity_change"]
    legacy_continuity["continuity_hash"] = _hash({
        k: v for k, v in legacy_continuity.items()
        if k != "continuity_hash"})
    legacy = copy.deepcopy(receipt)
    del legacy["policy"]["allow_demo_identity_change"]
    legacy["continuity"]["continuity_hash"] = \
        legacy_continuity["continuity_hash"]
    legacy["consumed_verdicts"]["continuity"][
        "recomputed_hash"] = legacy_continuity[
            "continuity_hash"]
    legacy = _rehash_health(legacy)
    verdict = verify_terminal_health(
        legacy, bundles, index=index, identity_key=KEY)
    assert verdict["status"] == "blocked", verdict
    assert verdict["ok"] is False
    assert verdict["blocked_findings"] == [
        "receipt_legacy_policy_allow_demo_identity_change_"
        "unbound"]
    assert verdict["inconsistent_findings"] == []
    assert verdict["live_allowed"] is False
    # New score consuming the legacy continuity receipt:
    # blocked by name, agrees False, never tamper-class.
    scored = score(
        bundles, index=index,
        continuity_receipt=legacy_continuity)
    assert scored["status"] == "blocked", scored["findings"]
    assert "receipt_legacy_policy_allow_demo_identity_" \
        "change_unbound" in scored["blocked_findings"]
    assert "continuity_receipt_remint_owed" in scored["owed"]
    assert scored["consumed_verdicts"]["continuity"][
        "agrees"] is False
    assert not any("mismatch_recomputed" in f
                   for f in scored["inconsistent_findings"])
