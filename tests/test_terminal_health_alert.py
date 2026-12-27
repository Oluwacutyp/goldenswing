"""Terminal health alert/escalation proof: decide, never send.

A forged live-shaped chain can grade healthy and decide
no_action -- the stated honesty bound, tested here so nobody
upgrades the claim.  Nothing is ever sent; live proof remains
the host run, demo first, kept.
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
from goldenswing.execution.terminal_health_alert import (
    ACTIONS, SEVERITIES, evaluate_health_alert,
    normalize_alert_policy, verify_health_alert)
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


def indexed_archive(bundles, created_at, bundle_paths=None):
    return build_archive_index(
        bundles, created_at=created_at, identity_key=KEY,
        bundle_paths=bundle_paths)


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
    """Forged-live no-candidate chain grading healthy.

    The honesty bound in one fixture: every bundle is forged
    live-shaped, yet archive+plan+audit+continuity+archive
    verdict all recompute-agree and the grade is healthy.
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




# --- Alert/escalation layer over the health scorecard. ---

def degraded_receipts(bundles, minutes=(150, 165, 180)):
    return [score(bundles, now=NOW + timedelta(minutes=m))
            for m in minutes]


def evaluate(receipts, bundles, now=None, **kw):
    index = kw.pop("index", None)
    if index is None and bundles:
        last = max(
            datetime.fromisoformat(
                b["manifest"]["captured_at"].replace(
                    "Z", "+00:00")) for b in bundles)
        index = indexed_archive(bundles, last + timedelta(
            minutes=30))
    return evaluate_health_alert(
        receipts, bundles, index=index,
        now=now or NOW + timedelta(hours=3, minutes=5),
        identity_key=KEY, **kw)


def _rehash_alert(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["alert_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "alert_hash"})
    return receipt


def test_forged_chain_degraded_by_owed_notifies_bound():
    (bundles, index, plan, audit, continuity, archive,
     receipt) = healthy_chain()
    chain_kw = dict(retention_plan=plan, retention_audit=audit,
                    before_bundles=bundles,
                    before_index=index,
                    continuity_receipt=continuity,
                    archive_verdict=archive)
    decided = evaluate_health_alert(
        [receipt], bundles, index=index,
        now=NOW + timedelta(hours=2, minutes=35),
        identity_key=KEY, **chain_kw)
    # Every bundle is forged live-shaped and the chain scores
    # complete, but named owed degrades health, so the alert
    # notifies instead of silently deciding no_action.
    assert receipt["health_grade"] == "degraded"
    assert "external_index_anchor_owed" in receipt["owed"]
    assert decided["status"] == "complete" and decided["ok"]
    assert decided["severity"] == "warning"
    assert decided["escalation_level"] == 1
    assert decided["action"] == "notify_owner"
    assert decided["claim_scope"] ==         "consistency_only_not_capture_authenticity"
    assert decided["capture_authenticity_proven"] is False
    assert decided["sent"] is False
    assert decided["external_send"] is False
    assert decided["execution"]["refusal"] == \
        "terminal_health_alert_decides_never_sends"
    assert decided["live_allowed"] is False
    assert decided["promotion_authorized"] is False
    assert "forged" in decided["honesty_bound"]
    assert "Broker" not in repr(decided)
    verdict = verify_health_alert(
        decided, [receipt], bundles, index=index,
        now=NOW + DAY, identity_key=KEY, **chain_kw)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["action"] == "notify_owner"
    assert verdict["recomputed_alert_hash"] == \
        decided["alert_hash"]


def test_single_degraded_notifies_level1():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    assert receipts[0]["health_grade"] == "degraded"
    decided = evaluate(receipts, bundles)
    assert decided["status"] == "complete" and decided["ok"]
    assert decided["severity"] == "warning"
    assert decided["escalation_level"] == 1
    assert decided["action"] == "notify_owner"
    assert decided["history"]["trailing_consecutive"][
        "degraded"] == 1
    assert "owner_transport_to_send_decision" in \
        decided["owed"]
    assert decided["sent"] is False


def test_degraded_persistence_escalates_level2():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles)
    decided = evaluate(receipts, bundles)
    assert decided["escalation_level"] == 2
    assert decided["severity"] == "critical"
    assert decided["action"] == "escalate_owner"
    assert "degraded_persistence_escalates" in \
        decided["reasons"]
    assert decided["history"]["trailing_consecutive"][
        "degraded"] == 3
    assert decided["history"]["valid_prior_count"] == 2
    assert decided["history"]["trust"] == \
        "hash_bound_declared_not_recomputed"


def test_critical_then_persistence_pages():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(hours=5), 2)]
    first = score(bundles, now=NOW + timedelta(minutes=330))
    assert first["health_grade"] == "critical"
    decided = evaluate([first], bundles,
                       now=NOW + timedelta(minutes=335))
    assert decided["status"] == "blocked"
    assert decided["ok"] is False
    assert decided["escalation_level"] == 2
    assert decided["action"] == "escalate_owner"
    second = score(bundles, now=NOW + timedelta(minutes=360))
    decided2 = evaluate([first, second], bundles,
                        now=NOW + timedelta(minutes=365))
    assert decided2["escalation_level"] == 3
    assert decided2["action"] == "page_owner"
    assert "critical_persistence_pages" in decided2["reasons"]
    # Authentic blocked/paging verifies as exactly that.
    index = indexed_archive(
        bundles, NOW + timedelta(hours=5, minutes=30))
    verdict = verify_health_alert(
        decided2, [first, second], bundles, index=index,
        now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "blocked"
    assert verdict["action"] == "page_owner"
    assert verdict["escalation_level"] == 3


def test_unknown_escalates_then_pages():
    first = score_terminal_health(
        [], now=NOW, policy=HOURLY, identity_key=KEY)
    assert first["health_grade"] == "unknown"
    decided = evaluate_health_alert(
        [first], [], now=NOW + timedelta(minutes=5),
        identity_key=KEY)
    assert decided["escalation_level"] == 2
    assert decided["action"] == "escalate_owner"
    second = score_terminal_health(
        [], now=NOW + timedelta(minutes=30), policy=HOURLY,
        identity_key=KEY)
    decided2 = evaluate_health_alert(
        [first, second], [],
        now=NOW + timedelta(minutes=35), identity_key=KEY)
    assert decided2["escalation_level"] == 3
    assert decided2["action"] == "page_owner"


def test_tampered_current_receipt_pages_inconsistent():
    bundles = hourly_bundles()
    receipt = degraded_receipts(bundles, (180,))[0]
    forged = copy.deepcopy(receipt)
    forged["health_grade"] = "healthy"
    forged["status"] = "complete"
    forged = _rehash_health(forged)
    decided = evaluate([forged], bundles)
    assert decided["status"] == "inconsistent"
    assert decided["escalation_level"] == 3
    assert decided["action"] == "page_owner"
    assert decided["current"]["health_grade"] == "degraded"
    assert "current_health_receipt_inconsistent" in \
        decided["inconsistent_findings"]
    # A forged healthy prior cannot silence a critical now.
    crit_bundles = [forged_live(NOW, 0),
                    forged_live(NOW + timedelta(hours=5), 2)]
    crit = score(crit_bundles,
                 now=NOW + timedelta(minutes=360))
    healthy_prior = degraded_receipts(bundles, (150,))[0]
    healthy_prior = copy.deepcopy(healthy_prior)
    healthy_prior["health_grade"] = "healthy"
    healthy_prior["score_bps"] = 0
    healthy_prior = _rehash_health(healthy_prior)
    decided2 = evaluate([healthy_prior, crit], crit_bundles,
                        now=NOW + timedelta(minutes=365))
    assert decided2["escalation_level"] == 2
    assert decided2["action"] == "escalate_owner"


def test_stale_current_receipt_blocked_escalates():
    bundles = hourly_bundles()
    receipt = degraded_receipts(bundles, (180,))[0]
    decided = evaluate(
        [receipt], bundles, now=NOW + timedelta(days=2),
        policy={"max_current_receipt_age_seconds": 3600})
    assert decided["status"] == "blocked"
    assert "current_health_receipt_stale" in \
        decided["blocked_findings"]
    assert "fresh_health_score" in decided["owed"]
    assert decided["escalation_level"] >= 2


def test_duplicate_suppression_and_renotify():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    first = evaluate(receipts, bundles)
    assert first["action"] == "notify_owner"
    later_receipt = score(
        bundles, now=NOW + timedelta(minutes=190))
    # Same grade/weakest/findings shape may differ by
    # staleness; use the same receipt re-evaluated instead.
    duplicate = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=35),
        prior_alert=first)
    assert duplicate["action"] == "suppressed_duplicate"
    assert duplicate["severity"] == "warning"
    assert duplicate["escalation_level"] == 1
    assert duplicate["notification"]["suppressed"] is True
    assert duplicate["notification"]["next_renotify_at"]
    renotified = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=5, minutes=10),
        prior_alert=first)
    assert renotified["action"] == "notify_owner"
    assert "renotify_window_elapsed" in renotified["reasons"]
    # Level increase breaks through the window.
    persistent = degraded_receipts(bundles)
    escalated = evaluate(
        persistent, bundles,
        now=NOW + timedelta(hours=3, minutes=35),
        prior_alert=first)
    assert escalated["escalation_level"] == 2
    assert escalated["action"] == "escalate_owner"
    assert later_receipt["health_grade"] == "degraded"


def test_ack_suppresses_notify_never_severity_or_page():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    first = evaluate(receipts, bundles)
    fingerprint = first["current"]["fingerprint"]
    ack = {"fingerprint": fingerprint,
           "acked_at": (NOW + timedelta(
               hours=3, minutes=6)).isoformat(),
           "expires_at": (NOW + timedelta(
               hours=5, minutes=6)).isoformat(),
           "actor_digest": "a" * 64}
    decided = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=10),
        acknowledgements=[ack])
    assert decided["action"] == "acknowledged_suppressed"
    assert decided["severity"] == "warning"
    assert decided["escalation_level"] == 1
    expired = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=6),
        acknowledgements=[ack])
    assert expired["action"] == "notify_owner"
    assert "acknowledgement_expired" in expired["warnings"]
    # Ack cannot suppress a page by default.
    crit_bundles = [forged_live(NOW, 0),
                    forged_live(NOW + timedelta(hours=5), 2)]
    crit1 = score(crit_bundles,
                  now=NOW + timedelta(minutes=330))
    crit2 = score(crit_bundles,
                  now=NOW + timedelta(minutes=360))
    paging = evaluate([crit1, crit2], crit_bundles,
                      now=NOW + timedelta(minutes=365))
    page_ack = dict(
        ack, fingerprint=paging["current"]["fingerprint"],
        acked_at=(NOW + timedelta(minutes=366)).isoformat(),
        expires_at=(NOW + timedelta(minutes=426)).isoformat())
    still = evaluate([crit1, crit2], crit_bundles,
                     now=NOW + timedelta(minutes=370),
                     acknowledgements=[page_ack])
    assert still["action"] == "page_owner"
    assert "page_breaks_through_ack" in still["reasons"]
    allowed = evaluate(
        [crit1, crit2], crit_bundles,
        now=NOW + timedelta(minutes=370),
        acknowledgements=[page_ack],
        policy={"ack_can_suppress_page": True})
    assert allowed["action"] == "acknowledged_suppressed"
    assert allowed["escalation_level"] == 3


def test_invalid_ack_and_prior_alert_page_not_suppress():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    first = evaluate(receipts, bundles)
    raw_ack = {"fingerprint": first["current"]["fingerprint"],
               "acked_at": (NOW + timedelta(
                   hours=3, minutes=6)).isoformat(),
               "expires_at": (NOW + timedelta(
                   hours=5)).isoformat(),
               "actor_digest": "owner@example.com"}
    decided = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=10),
        acknowledgements=[raw_ack])
    assert decided["status"] == "inconsistent"
    assert decided["action"] == "page_owner"
    assert any("actor_must_be_digest" in f
               for f in decided["inconsistent_findings"])
    forged_prior = copy.deepcopy(first)
    forged_prior["escalation_level"] = 3
    forged_prior = _rehash_alert(forged_prior)
    # Re-hashed prior is hash-valid declared input; a prior
    # with a broken hash is invalid and pages.
    broken_prior = copy.deepcopy(first)
    broken_prior["escalation_level"] = 3
    decided2 = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=35),
        prior_alert=broken_prior)
    assert decided2["status"] == "inconsistent"
    assert decided2["action"] == "page_owner"
    assert decided2["notification"]["suppressed"] is False
    assert forged_prior["alert_hash"] != first["alert_hash"]


def test_invalid_history_excluded_from_persistence():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles)
    broken = copy.deepcopy(receipts[0])
    broken["score_bps"] = 1  # hash now broken
    decided = evaluate([broken, receipts[1], receipts[2]],
                       bundles)
    assert decided["status"] == "inconsistent"
    assert decided["history"]["valid_prior_count"] == 1
    assert decided["history"]["trailing_consecutive"][
        "degraded"] == 2
    out_of_order = evaluate(
        [receipts[1], receipts[0], receipts[2]], bundles)
    assert out_of_order["status"] == "inconsistent"
    assert any("not_increasing" in f for f in
               out_of_order["inconsistent_findings"])
    duplicate = evaluate(
        [receipts[0], receipts[0], receipts[2]], bundles)
    assert duplicate["status"] == "inconsistent"
    live_claim = copy.deepcopy(receipts[0])
    live_claim["live_allowed"] = True
    live_claim = _rehash_health(live_claim)
    decided3 = evaluate([live_claim, receipts[2]], bundles)
    assert decided3["status"] == "inconsistent"
    assert any("live_allowed_claimed" in f for f in
               decided3["inconsistent_findings"])


def test_no_recovery_while_owed_outstanding():
    (bundles, index, plan, audit, continuity, archive,
     receipt) = healthy_chain()
    prior = score(
        bundles,
        index=indexed_archive(
            bundles, NOW + timedelta(minutes=125)),
        now=NOW + timedelta(minutes=140))
    assert prior["health_grade"] == "degraded"
    chain_kw = dict(retention_plan=plan, retention_audit=audit,
                    before_bundles=bundles,
                    before_index=index,
                    continuity_receipt=continuity,
                    archive_verdict=archive)
    decided = evaluate_health_alert(
        [prior, receipt], bundles, index=index,
        now=NOW + timedelta(hours=2, minutes=35),
        identity_key=KEY, **chain_kw)
    # Current is still degraded by named owed: no recovery
    # is recorded until owed clears and health is healthy.
    assert decided["recovery"] is False
    assert decided["severity"] == "warning"
    assert decided["action"] == "notify_owner"
    assert decided["escalation_level"] == 1


def test_score_drop_escalates():
    bundles = hourly_bundles()
    prior = score(bundles, now=NOW + timedelta(minutes=180))
    current = score(bundles, now=NOW + timedelta(minutes=210))
    assert prior["score_bps"] == 10000
    assert current["score_bps"] == 5000
    assert current["health_grade"] == "degraded"
    decided = evaluate([prior, current], bundles,
                       now=NOW + timedelta(minutes=215))
    assert decided["history"]["score_delta_bps"] == -5000
    assert decided["escalation_level"] == 2
    assert "score_drop_escalates" in decided["reasons"]


def test_require_history_blocked():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    decided = evaluate(receipts, bundles,
                       policy={"require_history": True})
    assert decided["status"] == "blocked"
    assert "prior_health_history" in decided["owed"]
    assert decided["action"] == "notify_owner"


def test_policy_validation_refuses():
    assert normalize_alert_policy()["degraded_escalate_after"] == 3
    for bad in ({"nope": 1},
                {"degraded_escalate_after": 1},
                {"degraded_escalate_after": True},
                {"renotify_after_seconds": -1},
                {"ack_can_suppress_page": "yes"},
                {"score_drop_escalate_bps": 10001}):
        try:
            normalize_alert_policy(bad)
        except ValueError:
            continue
        raise AssertionError(f"policy accepted: {bad}")


def test_verify_forged_downgrade_suppression_send_claims():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles)
    decided = evaluate(receipts, bundles)
    assert decided["action"] == "escalate_owner"
    index = indexed_archive(
        bundles, NOW + timedelta(hours=2, minutes=30))
    for mutate, needle in (
            (lambda r: r.update(
                escalation_level=0, severity="none",
                action="no_action"),
             "escalation_level_downgraded"),
            (lambda r: r["notification"].update(
                suppressed=True),
             "suppression_forged"),
            (lambda r: r.update(sent=True),
             "receipt_send_claimed"),
            (lambda r: r.update(live_allowed=True),
             "receipt_live_allowed_claimed"),
            (lambda r: r.update(
                promotion_authorized=True),
             "receipt_promotion_claimed"),
            (lambda r: r.update(severity="loud"),
             "outside_closed_vocab")):
        forged = copy.deepcopy(decided)
        mutate(forged)
        forged = _rehash_alert(forged)
        verdict = verify_health_alert(
            forged, receipts, bundles, index=index,
            now=NOW + DAY, identity_key=KEY)
        assert verdict["status"] == "inconsistent", needle
        assert any(needle in f for f in
                   verdict["inconsistent_findings"]), (
            needle, verdict["inconsistent_findings"])
        assert verdict["action"] == "escalate_owner"
        assert verdict["sent"] is False


def test_garbage_and_fuzz_no_raw_echo():
    for receipts, bundles in (
            (None, []), ([], []), (["x"], []),
            ([{"schema": "nope"}], [{"manifest": {}}]),
            ([123, None], "garbage")):
        decided = evaluate_health_alert(
            receipts, bundles, now=NOW, identity_key=KEY)
        assert decided["status"] == "inconsistent"
        assert decided["action"] == "page_owner"
        assert decided["severity"] in SEVERITIES
        assert decided["action"] in ACTIONS
        assert decided["sent"] is False
        assert decided["live_allowed"] is False
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    base = evaluate(receipts, bundles)
    for i in range(150):
        mutated = copy.deepcopy(receipts)
        key = list(mutated[0])[i % len(mutated[0])]
        mutated[0][key] = [None, 0, "x", True, [], {}][i % 6]
        decided = evaluate(mutated, bundles)
        assert decided["severity"] in SEVERITIES
        assert decided["action"] in ACTIONS
        assert 0 <= decided["escalation_level"] <= 3
        assert decided["sent"] is False
        assert "Broker" not in repr(decided)
        assert "123456" not in repr(decided)
    assert base["action"] == "notify_owner"


def test_cli_evaluate_verify_exits_and_refusals(tmp_path=None):
    import tempfile
    root = Path(tempfile.mkdtemp()) if tmp_path is None \
        else Path(tmp_path)
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    index = indexed_archive(
        bundles, NOW + timedelta(hours=2, minutes=30))
    paths = {}
    for name, payload in (
            ("bundle0", bundles[0]), ("bundle1", bundles[1]),
            ("bundle2", bundles[2]), ("index", index),
            ("health", receipts[0])):
        path = root / f"{name}.json"
        path.write_text(json.dumps(payload))
        paths[name] = path
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(ROOT / "scripts" / "terminal_health_alert.py")
    common = ["--health-receipt", str(paths["health"]),
              "--current-bundle", str(paths["bundle0"]),
              "--current-bundle", str(paths["bundle1"]),
              "--current-bundle", str(paths["bundle2"]),
              "--index", str(paths["index"]),
              "--expected-cadence-seconds", "3600",
              "--max-gap-seconds", "7200",
              "--stale-after-seconds", "7200"]
    out = root / "alert.json"
    run = subprocess.run(
        [sys.executable, script, "evaluate", *common,
         "--out", str(out)],
        capture_output=True, text=True, env=env)
    # Current receipt is historical by wall clock: stale-age
    # policy default may block, but owner action is decided.
    assert run.returncode == 3, run.stderr
    decided = json.loads(out.read_text())
    assert decided["action"] in (
        "notify_owner", "escalate_owner", "page_owner")
    assert decided["sent"] is False
    assert decided["live_allowed"] is False
    verify = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out), *common],
        capture_output=True, text=True, env=env)
    assert verify.returncode == 3, verify.stderr
    verdict = json.loads(verify.stdout)
    assert verdict["recomputed_alert_hash"] == \
        decided["alert_hash"]
    for forbidden in ("--send", "--notify", "--page",
                      "--delete", "--rotate", "--ack-now",
                      "--identity-key"):
        refused = subprocess.run(
            [sys.executable, script, "evaluate", *common,
             forbidden, "x"],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, forbidden
    # Duplicate keys and NaN refused; symlink refused.
    dup = root / "dup.json"
    dup.write_text('{"a": 1, "a": 2}')
    nan = root / "nan.json"
    nan.write_text('{"a": NaN}')
    link = root / "link.json"
    try:
        link.symlink_to(paths["health"])
    except OSError:
        link = None
    for bad in (dup, nan, link):
        if bad is None:
            continue
        refused = subprocess.run(
            [sys.executable, script, "evaluate",
             "--health-receipt", str(bad),
             "--current-bundle", str(paths["bundle0"]),
             "--index", str(paths["index"])],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, bad
    # Inputs untouched on disk.
    assert json.loads(paths["health"].read_text()) == \
        receipts[0]


def test_pattern_hardening_read_write_out(tmp_path):
    """Copied-pattern fixes: garbage JSON, --out safety.

    Deeply nested / huge-int / duplicate-key inputs are named
    refusals (never traceback, never key echo); --out over an
    input, --out symlink, and --out over existing non-report
    evidence are refused; a planted predictable .tmp symlink
    is never followed.
    """
    import argparse as _argparse
    import importlib.util as _ilu
    script = ROOT / "scripts" / "terminal_health_alert.py"
    spec = _ilu.spec_from_file_location("pattern_cli", script)
    mod = _ilu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root = Path(tmp_path)
    deep = root / "deep.json"
    deep.write_text("[" * 5000 + "]" * 5000)
    huge = root / "huge.json"
    huge.write_text('{"a": ' + "9" * 6000 + "}")
    dup = root / "dup.json"
    dup.write_text('{"secretkeyname": 1, "secretkeyname": 2}')
    for bad in (deep, huge, dup):
        try:
            mod._read_json(bad)
        except mod.InputRefused as exc:
            assert "secretkeyname" not in str(exc)
        else:
            raise AssertionError(f"accepted garbage {bad}")
    try:
        mod._bounded_int("9" * 100)
    except _argparse.ArgumentTypeError as exc:
        assert "999" not in str(exc)
    else:
        raise AssertionError("unbounded int accepted")
    evidence = root / "evidence.json"
    evidence.write_text('{"schema": "evidence/1"}')
    for out in (evidence, root / "link.json"):
        if out.name == "link.json":
            try:
                out.symlink_to(evidence)
            except OSError:
                continue
        args = _argparse.Namespace(
            out=str(out), current_receipt=str(evidence),
            mode="verify", identity_key_env="GS_X")
        try:
            mod._refuse_out_over_input(args)
        except mod.InputRefused:
            pass
        else:
            raise AssertionError(f"out accepted {out}")
    victim = root / "victim.json"
    victim.write_text("victim")
    out = root / "report.json"
    planted = root / "report.json.tmp"
    try:
        planted.symlink_to(victim)
    except OSError:
        planted = None
    mod._write_atomic(out, {"schema": sorted(mod._REPORT_SCHEMAS)[0],
                             "ok": True})
    assert victim.read_text() == "victim"
    assert json.loads(out.read_text())["ok"] is True
    # Own receipt claim scope is consistency-only.
    import importlib as _imp
    own = _imp.import_module(
        "goldenswing.execution.terminal_health_alert")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"


def test_legacy_policy_current_health_not_quiet():
    bundles = hourly_bundles()
    receipt = score(bundles)
    legacy = copy.deepcopy(receipt)
    del legacy["policy"]["allow_demo_identity_change"]
    legacy["health_hash"] = _hash({
        k: v for k, v in legacy.items()
        if k != "health_hash"})
    decided = evaluate([legacy], bundles)
    assert decided["status"] == "blocked", decided["findings"]
    assert "current_verify:receipt_legacy_policy_allow_demo_" \
        "identity_change_unbound" in decided["blocked_findings"]
    assert "health_receipt_remint_owed" in decided["owed"]
    assert "legacy_policy_receipt_not_quiet" in \
        decided["reasons"]
    assert decided["escalation_level"] >= 1
    assert decided["action"] != "no_action"
    assert decided["live_allowed"] is False


def test_legacy_policy_alert_never_ack_or_dedupe_suppressed():
    bundles = hourly_bundles()
    receipt = score(bundles)
    legacy = copy.deepcopy(receipt)
    del legacy["policy"]["allow_demo_identity_change"]
    legacy["health_hash"] = _hash({
        k: v for k, v in legacy.items()
        if k != "health_hash"})
    decided = evaluate([legacy], bundles)
    fingerprint = decided["current"]["fingerprint"]
    # Fingerprint differs from the unstripped receipt's.
    plain = evaluate([receipt], bundles)
    assert fingerprint != plain["current"]["fingerprint"]
    # Ack against the legacy fingerprint itself: refused.
    now = NOW + timedelta(hours=3, minutes=5)
    ack = {"fingerprint": fingerprint,
           "actor_digest": "a" * 64,
           "acked_at": (now - timedelta(minutes=1)).isoformat(),
           "expires_at": (now + timedelta(hours=1)).isoformat()}
    acked = evaluate([legacy], bundles,
                     acknowledgements=[ack])
    assert acked["action"] != "acknowledged_suppressed"
    assert acked["notification"]["suppressed"] is False
    assert "legacy_policy_breaks_through_ack" in \
        acked["reasons"]
    # Prior duplicate within renotify window: not suppressed.
    again = evaluate([legacy], bundles, prior_alert=decided)
    assert again["action"] != "suppressed_duplicate"
    assert again["notification"]["suppressed"] is False
