"""Terminal health alert delivery/ack audit proof.

Fixture delivery is not live delivery, an acknowledgement is
not a fix, and a forged record can claim delivered -- the
stated honesty bounds, tested here so nobody upgrades them.
Nothing is ever sent by this organ; dispatch is an
owner-injected sender only.  Live proof remains the host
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
from goldenswing.execution.terminal_health_alert_delivery import (
    CHANNELS, DELIVERY_STATES, OUTCOMES,
    TRANSPORT_SOURCES, audit_health_alert_delivery,
    build_delivery_record, dispatch_via_injected_sender,
    normalize_delivery_policy,
    verify_health_alert_delivery)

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
                 "receipt_binding_hmac")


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
    manifest["manifest_hash"] = _hash(
        {k: v for k, v in manifest.items() if k != "manifest_hash"})
    receipt["manifest_hash"] = manifest["manifest_hash"]
    receipt["manifest_binding_hash"] = _hash({
        "receipt_hash": receipt["receipt_hash"],
        "manifest_hash": manifest["manifest_hash"]})
    receipt["receipt_binding_hmac"] = hmac.new(
        KEY.encode(),
        f"receipt:{receipt['receipt_hash']}"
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



# --- Delivery/ack audit over the alert decision. ---

SENDER = "b" * 64
ACTOR = "a" * 64
DECIDED = NOW + timedelta(hours=3, minutes=5)


def notify_scenario():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles, (180,))
    decided = evaluate(receipts, bundles)
    assert decided["action"] == "notify_owner"
    assert decided["status"] == "complete"
    return bundles, receipts, decided


def page_scenario():
    bundles = [forged_live(NOW, 0),
               forged_live(NOW + timedelta(hours=5), 2)]
    first = score(bundles, now=NOW + timedelta(minutes=330))
    second = score(bundles, now=NOW + timedelta(minutes=360))
    decided = evaluate([first, second], bundles,
                       now=NOW + timedelta(minutes=365))
    assert decided["action"] == "page_owner"
    assert decided["escalation_level"] == 3
    return bundles, [first, second], decided


def audit(decided, receipts, bundles, records=None,
          acks=None, now=None, **kw):
    index = kw.pop("index", None)
    if index is None and bundles:
        last = max(
            datetime.fromisoformat(
                b["manifest"]["captured_at"].replace(
                    "Z", "+00:00")) for b in bundles)
        index = indexed_archive(bundles, last + timedelta(
            minutes=30))
    return audit_health_alert_delivery(
        decided, receipts, bundles, records, acks,
        index=index,
        now=now or DECIDED + timedelta(minutes=10),
        identity_key=KEY, **kw)


def record(decided, outcome="delivered", minutes=2,
           channel="owner_chat", source="owner_declared",
           provider="c" * 64, sender=SENDER, at=None):
    return build_delivery_record(
        decided, channel=channel, sender_digest=sender,
        outcome=outcome,
        attempted_at=at or DECIDED + timedelta(minutes=minutes),
        provider_message_digest=provider,
        transport_source=source)


def ack_for(decided, acked_minutes=4, expires_minutes=124,
            actor=ACTOR, base=DECIDED):
    return {
        "fingerprint": decided["current"]["fingerprint"],
        "acked_at": (base + timedelta(
            minutes=acked_minutes)).isoformat(),
        "expires_at": (base + timedelta(
            minutes=expires_minutes)).isoformat(),
        "actor_digest": actor}


def _rehash_record(rec):
    rec = copy.deepcopy(rec)
    rec["record_hash"] = _hash(
        {k: v for k, v in rec.items() if k != "record_hash"})
    return rec


def _rehash_audit_receipt(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["delivery_audit_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "delivery_audit_hash"})
    return receipt


def test_delivered_notify_complete_ack_is_not_fixed():
    bundles, receipts, decided = notify_scenario()
    result = audit(decided, receipts, bundles,
                   [record(decided)], [ack_for(decided)])
    assert result["status"] == "complete" and result["ok"]
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["required"] is True
    assert result["delivery"]["delivery_delay_seconds"] == 120
    assert result["delivery"]["delivery_proven"] is False
    assert result["delivery"]["trust"] == \
        "hash_bound_declared_not_proven"
    ack = result["acknowledgement"]
    assert ack["present"] and ack["active"]
    assert ack["condition_fixed"] is False
    assert ack["ack_is_not_fixed"] is True
    assert "fresh_health_score_to_prove_recovery" in \
        result["owed"]
    assert "acknowledgement_is_not_recovery" in \
        result["reasons"]
    assert result["sent"] is False
    assert result["external_send"] is False
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert result["execution"]["refusal"].endswith(
        "never_sends")
    verdict = verify_health_alert_delivery(
        result, decided, receipts, bundles,
        [record(decided)], [ack_for(decided)],
        index=indexed_archive(
            bundles, NOW + timedelta(hours=2, minutes=30)),
        now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["delivery_state"] == "delivered_declared"
    assert verdict["recomputed_delivery_audit_hash"] == \
        result["delivery_audit_hash"]


def test_undelivered_required_alert_blocked_owed():
    bundles, receipts, decided = notify_scenario()
    for records in (None, []):
        result = audit(decided, receipts, bundles, records)
        assert result["status"] == "blocked"
        assert result["ok"] is False
        assert result["delivery"]["state"] == "undelivered"
        assert "required_delivery_missing" in \
            result["blocked_findings"]
        assert "owner_transport_delivery" in result["owed"]


def test_fixture_delivery_is_not_live_delivery():
    bundles, receipts, decided = notify_scenario()
    fixture = record(decided, channel="fixture",
                     source="fixture")
    result = audit(decided, receipts, bundles, [fixture])
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "fixture_only"
    assert result["delivery"]["fixture_record_count"] == 1
    assert result["delivery"]["delivered_count"] == 0
    assert "fixture_delivery_is_not_live_delivery" in \
        result["blocked_findings"]
    assert "owner_transport_delivery" in result["owed"]
    # Fixture beside a real declared delivery is a warning,
    # never counted.
    both = audit(decided, receipts, bundles,
                 [fixture, record(decided, provider="d" * 64)])
    assert both["status"] == "complete"
    assert both["delivery"]["state"] == "delivered_declared"
    assert "fixture_records_present_not_counted" in \
        both["warnings"]


def test_failed_then_delivered_and_failed_only():
    bundles, receipts, decided = notify_scenario()
    failed = record(decided, outcome="failed", minutes=1,
                    provider=None)
    bounced = record(decided, outcome="bounced", minutes=2,
                     provider="e" * 64)
    result = audit(decided, receipts, bundles,
                   [failed, bounced])
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "failed"
    assert result["delivery"]["failed_count"] == 2
    assert "owner_transport_retry" in result["owed"]
    recovered = audit(
        decided, receipts, bundles,
        [failed, record(decided, minutes=3,
                        provider="f" * 64)])
    assert recovered["status"] == "complete"
    assert recovered["delivery"]["failed_count"] == 1
    assert recovered["delivery"]["delivered_count"] == 1


def test_accepted_is_not_delivered_unless_policy():
    bundles, receipts, decided = notify_scenario()
    accepted = record(decided, outcome="accepted")
    result = audit(decided, receipts, bundles, [accepted])
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == \
        "accepted_unconfirmed"
    assert "delivery_confirmation" in result["owed"]
    unknown = record(decided, outcome="unknown",
                     provider="1" * 64)
    assert audit(decided, receipts, bundles,
                 [unknown])["status"] == "blocked"
    allowed = audit(
        decided, receipts, bundles, [accepted],
        policy={"allow_accepted_as_delivered": True})
    assert allowed["status"] == "complete"
    assert allowed["delivery"]["state"] == \
        "accepted_unconfirmed"
    assert "accepted_counted_as_delivered_by_policy" in \
        allowed["warnings"]


def test_late_delivery_warns_but_completes():
    bundles, receipts, decided = notify_scenario()
    late = record(decided, minutes=40)
    result = audit(decided, receipts, bundles, [late],
                   now=DECIDED + timedelta(minutes=45))
    assert result["status"] == "complete"
    assert result["delivery"]["delivery_delay_seconds"] == \
        40 * 60
    assert "delivery_exceeded_sla" in result["warnings"]
    strict = audit(
        decided, receipts, bundles, [record(decided)],
        policy={"max_delivery_delay_seconds": 60})
    assert "delivery_exceeded_sla" in strict["warnings"]


def test_delivery_for_suppressed_decision_inconsistent():
    bundles, receipts, first = notify_scenario()
    duplicate = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=35),
        prior_alert=first)
    assert duplicate["action"] == "suppressed_duplicate"
    decided_at = NOW + timedelta(hours=3, minutes=35)
    sent = record(duplicate, at=decided_at + timedelta(
        minutes=2))
    result = audit(duplicate, receipts, bundles, [sent],
                   now=decided_at + timedelta(minutes=10),
                   prior_alert=first)
    assert result["status"] == "inconsistent"
    assert "delivery_sent_when_not_required" in \
        result["inconsistent_findings"]
    quiet = audit(duplicate, receipts, bundles, [],
                  now=decided_at + timedelta(minutes=10),
                  prior_alert=first)
    assert quiet["status"] == "complete"
    assert quiet["delivery"]["state"] == "suppressed_not_sent"
    fixture = record(duplicate, channel="fixture",
                     source="fixture",
                     at=decided_at + timedelta(minutes=2))
    fixture_result = audit(
        duplicate, receipts, bundles, [fixture],
        now=decided_at + timedelta(minutes=10),
        prior_alert=first)
    assert fixture_result["status"] == "complete"
    assert "fixture_delivery_for_not_required_decision" in \
        fixture_result["warnings"]


def test_tampered_decision_cannot_be_satisfied():
    bundles, receipts, decided = notify_scenario()
    forged = copy.deepcopy(decided)
    forged["action"] = "no_action"
    forged["escalation_level"] = 0
    forged = _rehash_alert(forged)
    result = audit(forged, receipts, bundles,
                   [record(decided)])
    assert result["status"] == "inconsistent"
    assert result["delivery"]["state"] == "inconsistent"
    assert "alert_decision_inconsistent" in \
        result["inconsistent_findings"]
    # Truth comes from recomputation, not the forged claim.
    assert result["alert"]["action"] == "notify_owner"
    assert result["alert"]["recomputed_alert_hash"] == \
        decided["alert_hash"]


def test_invalid_records_named_and_excluded():
    bundles, receipts, decided = notify_scenario()
    good = record(decided)
    cases = []
    tampered = copy.deepcopy(good)
    tampered["outcome"] = "delivered"
    tampered["channel"] = "owner_sms"  # hash now broken
    cases.append((tampered, "hash_mismatch"))
    wrong_alert = _rehash_record(
        dict(good, alert_hash="9" * 64))
    cases.append((wrong_alert, "alert_hash_mismatch"))
    wrong_fp = _rehash_record(
        dict(good, fingerprint="8" * 64))
    cases.append((wrong_fp, "fingerprint_mismatch"))
    early = record(decided, minutes=-5)
    cases.append((early, "attempted_before_decision"))
    future = record(decided, minutes=600)
    cases.append((future, "attempted_in_future"))
    raw_sender = _rehash_record(
        dict(good, sender_digest="owner@example.com"))
    cases.append((raw_sender, "sender_must_be_digest"))
    fixture_pose = _rehash_record(dict(
        good, channel="fixture",
        transport_source="owner_declared"))
    cases.append((fixture_pose, "fixture_channel_source"))
    proven = _rehash_record(dict(good, delivery_proven=True))
    cases.append((proven, "delivery_proven_claimed"))
    live = _rehash_record(dict(good, live_allowed=True))
    cases.append((live, "live_allowed_claimed"))
    extra = _rehash_record(dict(good, note="hi"))
    cases.append((extra, "keys_mismatch"))
    for bad, fragment in cases:
        result = audit(decided, receipts, bundles, [bad])
        assert result["status"] == "inconsistent", fragment
        assert result["delivery"]["valid_record_count"] == 0
        assert any(fragment in f for f in
                   result["inconsistent_findings"]), fragment
        assert "owner@example.com" not in repr(result)
    duplicate = audit(decided, receipts, bundles,
                      [good, copy.deepcopy(good)])
    assert duplicate["status"] == "inconsistent"
    assert any("duplicate" in f for f in
               duplicate["inconsistent_findings"])


def test_ack_without_delivery_is_evidence_conflict():
    bundles, receipts, decided = notify_scenario()
    result = audit(decided, receipts, bundles, [],
                   [ack_for(decided)])
    assert result["status"] == "inconsistent"
    assert "acknowledgement_without_delivery" in \
        result["inconsistent_findings"]
    fixture = record(decided, channel="fixture",
                     source="fixture")
    fixture_result = audit(decided, receipts, bundles,
                           [fixture], [ack_for(decided)])
    assert fixture_result["status"] == "inconsistent"
    assert "acknowledgement_without_delivery" in \
        fixture_result["inconsistent_findings"]


def test_expired_and_invalid_ack_named():
    bundles, receipts, decided = notify_scenario()
    expired_ack = ack_for(decided, acked_minutes=4,
                          expires_minutes=30)
    result = audit(decided, receipts, bundles,
                   [record(decided)], [expired_ack],
                   now=DECIDED + timedelta(minutes=45))
    assert result["status"] == "complete"
    assert result["acknowledgement"]["expired"] is True
    assert result["acknowledgement"]["active"] is False
    assert "acknowledgement_expired" in result["warnings"]
    assert "owner_renotification_decision" in result["owed"]
    raw = ack_for(decided, actor="owner@example.com")
    invalid = audit(decided, receipts, bundles,
                    [record(decided)], [raw])
    assert invalid["status"] == "inconsistent"
    assert any("actor_must_be_digest" in f for f in
               invalid["inconsistent_findings"])
    assert "owner@example.com" not in repr(invalid)
    early = ack_for(decided, acked_minutes=-10,
                    expires_minutes=60)
    early_result = audit(decided, receipts, bundles,
                         [record(decided)], [early])
    assert early_result["status"] == "inconsistent"
    assert any("before_decision" in f for f in
               early_result["inconsistent_findings"])


def test_page_ack_sla_overdue_late_and_in_time():
    bundles, receipts, decided = page_scenario()
    base = NOW + timedelta(minutes=365)
    delivered = record(decided,
                       at=base + timedelta(minutes=2))
    in_time = audit(
        decided, receipts, bundles, [delivered],
        [ack_for(decided, base=base)],
        now=base + timedelta(minutes=10))
    assert in_time["status"] == "complete", in_time
    assert in_time["delivery"]["state"] == \
        "delivered_declared"
    # Authentic blocked decision named, not propagated.
    assert "alert_decision_blocked_authentic" in \
        in_time["warnings"]
    overdue = audit(decided, receipts, bundles, [delivered],
                    [], now=base + timedelta(minutes=45))
    assert overdue["status"] == "blocked"
    assert "acknowledgement_overdue" in \
        overdue["blocked_findings"]
    assert "owner_acknowledgement" in overdue["owed"]
    pending = audit(decided, receipts, bundles, [delivered],
                    [], now=base + timedelta(minutes=10))
    assert pending["status"] == "complete"
    late_ack = ack_for(decided, acked_minutes=40,
                       expires_minutes=160, base=base)
    late = audit(decided, receipts, bundles, [delivered],
                 [late_ack], now=base + timedelta(minutes=45))
    assert late["status"] == "complete"
    assert "acknowledgement_exceeded_sla" in late["warnings"]


def test_escalate_ack_sla_only_when_policy_requires():
    bundles = hourly_bundles()
    receipts = degraded_receipts(bundles)
    decided = evaluate(receipts, bundles)
    assert decided["action"] == "escalate_owner"
    delivered = record(decided)
    result = audit(decided, receipts, bundles, [delivered],
                   [], now=DECIDED + timedelta(hours=2))
    assert result["status"] == "complete"
    required = audit(
        decided, receipts, bundles, [delivered], [],
        now=DECIDED + timedelta(hours=2),
        policy={"require_ack_for_escalate": True})
    assert required["status"] == "blocked"
    assert "acknowledgement_overdue" in \
        required["blocked_findings"]


def test_injected_sender_digest_only_payload():
    bundles, receipts, decided = notify_scenario()
    seen = []

    def sender(payload):
        seen.append(payload)
        return {"outcome": "delivered",
                "provider_message_digest": "7" * 64}

    rec = dispatch_via_injected_sender(
        decided, sender, channel="owner_push",
        sender_digest=SENDER,
        now=DECIDED + timedelta(minutes=2))
    assert len(seen) == 1
    payload = seen[0]
    assert payload["alert_hash"] == decided["alert_hash"]
    assert payload["action"] == "notify_owner"
    assert len(payload["payload_digest"]) == 64
    assert "Broker" not in repr(payload)
    assert "example.com" not in repr(payload)
    assert rec["outcome"] == "delivered"
    assert rec["sender_return_valid"] is True
    result = audit(decided, receipts, bundles, [rec])
    assert result["status"] == "complete"
    assert result["sent"] is False
    assert result["external_send"] is False


def test_injected_sender_failure_and_malformed_return():
    bundles, receipts, decided = notify_scenario()

    def boom(payload):
        raise RuntimeError("secret transport detail")

    failed = dispatch_via_injected_sender(
        decided, boom, channel="owner_email",
        sender_digest=SENDER,
        now=DECIDED + timedelta(minutes=2))
    assert failed["outcome"] == "failed"
    assert failed["sender_return_valid"] is False
    assert "secret transport detail" not in repr(failed)
    result = audit(decided, receipts, bundles, [failed])
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "failed"

    def malformed(payload):
        return {"sent": True, "to": "owner@example.com"}

    unknown = dispatch_via_injected_sender(
        decided, malformed, channel="owner_email",
        sender_digest=SENDER,
        now=DECIDED + timedelta(minutes=2))
    assert unknown["outcome"] == "unknown"
    assert unknown["sender_return_valid"] is False
    assert "owner@example.com" not in repr(unknown)


def test_dispatch_refused_when_not_required_or_no_sender():
    bundles, receipts, first = notify_scenario()
    duplicate = evaluate(
        receipts, bundles,
        now=NOW + timedelta(hours=3, minutes=35),
        prior_alert=first)
    calls = []
    for bad_decision in (duplicate,):
        try:
            dispatch_via_injected_sender(
                bad_decision,
                lambda payload: calls.append(payload),
                channel="owner_chat", sender_digest=SENDER)
        except ValueError as exc:
            assert "delivery_not_required" in str(exc)
        else:
            raise AssertionError("dispatch not refused")
    assert calls == []
    try:
        dispatch_via_injected_sender(
            first, None, channel="owner_chat",
            sender_digest=SENDER)
    except ValueError as exc:
        assert "injected_callable" in str(exc)
    else:
        raise AssertionError("missing sender not refused")
    try:
        build_delivery_record(
            first, channel="fixture", sender_digest=SENDER,
            outcome="delivered", attempted_at=DECIDED,
            transport_source="owner_declared")
    except ValueError as exc:
        assert "fixture" in str(exc)
    else:
        raise AssertionError("fixture pose not refused")


def test_policy_validation_refuses():
    assert normalize_delivery_policy()["page_ack_sla_seconds"] \
        == 1800
    for bad in ({"nope": 1},
                {"max_delivery_delay_seconds": 0},
                {"max_delivery_delay_seconds": True},
                {"require_ack_for_escalate": "yes"},
                "not-a-dict"):
        try:
            normalize_delivery_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"policy accepted: {bad!r}")
    bundles, receipts, decided = notify_scenario()
    try:
        audit(decided, receipts, bundles, [],
              policy={"page_ack_sla_seconds": 1})
    except ValueError:
        pass
    else:
        raise AssertionError("bad audit policy accepted")


def test_verify_forged_delivered_ack_fixed_send_claims():
    bundles, receipts, decided = notify_scenario()
    blocked = audit(decided, receipts, bundles, [])
    assert blocked["status"] == "blocked"
    forged = copy.deepcopy(blocked)
    forged["status"] = "complete"
    forged["ok"] = True
    forged["delivery"]["state"] = "delivered_declared"
    forged["acknowledgement"]["active"] = True
    forged["acknowledgement"]["condition_fixed"] = True
    forged = _rehash_audit_receipt(forged)
    index = indexed_archive(
        bundles, NOW + timedelta(hours=2, minutes=30))
    verdict = verify_health_alert_delivery(
        forged, decided, receipts, bundles, [], None,
        index=index, now=NOW + DAY, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert any("forged_delivered" in f for f in
               verdict["inconsistent_findings"])
    assert "acknowledgement_forged" in \
        verdict["inconsistent_findings"]
    assert "receipt_condition_fixed_claimed" in \
        verdict["inconsistent_findings"]
    sent_claim = _rehash_audit_receipt(
        dict(blocked, sent=True, live_allowed=True))
    verdict2 = verify_health_alert_delivery(
        sent_claim, decided, receipts, bundles, [], None,
        index=index, now=NOW + DAY, identity_key=KEY)
    assert verdict2["status"] == "inconsistent"
    assert "receipt_send_claimed" in \
        verdict2["inconsistent_findings"]
    assert "receipt_live_allowed_claimed" in \
        verdict2["inconsistent_findings"]
    # Authentic blocked verifies as exactly blocked.
    honest = verify_health_alert_delivery(
        blocked, decided, receipts, bundles, [], None,
        index=index, now=NOW + DAY, identity_key=KEY)
    assert honest["status"] == "blocked"
    assert honest["delivery_state"] == "undelivered"


def test_forged_chain_owed_notify_and_forged_record_bound():
    (bundles, index, plan, audit_receipt, continuity,
     archive, receipt) = healthy_chain()
    chain_kw = dict(retention_plan=plan,
                    retention_audit=audit_receipt,
                    before_bundles=bundles,
                    before_index=index,
                    continuity_receipt=continuity,
                    archive_verdict=archive)
    decided = evaluate_health_alert(
        [receipt], bundles, index=index,
        now=NOW + timedelta(hours=2, minutes=35),
        identity_key=KEY, **chain_kw)
    assert decided["action"] == "notify_owner"
    result = audit_health_alert_delivery(
        decided, [receipt], bundles, [], None,
        index=index, now=NOW + timedelta(hours=2, minutes=40),
        identity_key=KEY, **chain_kw)
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "undelivered"
    assert result["live_allowed"] is False
    assert "forged" in result["honesty_bound"]
    # And a forged owner-declared record can claim delivered
    # for a real notify decision: declared, never proven.
    bundles2, receipts2, decided2 = notify_scenario()
    forged_record = record(decided2)
    claimed = audit(decided2, receipts2, bundles2,
                    [forged_record])
    assert claimed["delivery"]["state"] == \
        "delivered_declared"
    assert claimed["delivery"]["delivery_proven"] is False


def test_garbage_and_fuzz_no_raw_echo():
    bundles, receipts, decided = notify_scenario()
    secret = "owner-secret-value-12345"
    for records, acks in (
            ("nope", None), ([None, 42, "x"], None),
            ([{"api_key": secret}], None),
            (None, "nope"), (None, [{"actor_digest": secret}]),
            ([{"outcome": float("nan")}], None)):
        result = audit(decided, receipts, bundles,
                       records, acks)
        assert result["status"] == "inconsistent"
        assert secret not in repr(result)
    result = audit_health_alert_delivery(
        None, None, None, None, None, now=DECIDED,
        identity_key=KEY)
    assert result["status"] == "inconsistent"
    assert result["delivery"]["state"] == "inconsistent"
    assert result["sent"] is False
    assert set(CHANNELS) and set(OUTCOMES)
    assert set(TRANSPORT_SOURCES) and set(DELIVERY_STATES)


def test_cli_audit_verify_exits_and_refusals(tmp_path=None):
    import tempfile
    root = Path(tempfile.mkdtemp()) if tmp_path is None \
        else Path(tmp_path)
    # Wall-relative past scenario: the CLI audits at wall
    # clock, so the decision must not be future-dated.
    base = datetime.now(timezone.utc).replace(
        microsecond=0) - timedelta(hours=6)
    bundles = [forged_live(base, 0),
               forged_live(base + HOUR, 0),
               forged_live(base + 2 * HOUR, 2)]
    labels = ["external:bundle0.json", "external:bundle1.json", "external:bundle2.json"]
    index0 = indexed_archive(bundles, base + timedelta(hours=2, minutes=30), bundle_paths=labels)
    receipts = [score(bundles, index=index0, now=base + 3 * HOUR, bundle_paths=labels)]
    decided = evaluate(receipts, bundles, index=index0, now=base + timedelta(hours=3, minutes=5), bundle_paths=labels)
    assert decided["action"] in (
        "notify_owner", "escalate_owner", "page_owner")
    index = indexed_archive(
        bundles, base + timedelta(hours=2, minutes=30),
        bundle_paths=["external:bundle0.json", "external:bundle1.json", "external:bundle2.json"])
    paths = {}
    for name, payload in (
            ("bundle0", bundles[0]), ("bundle1", bundles[1]),
            ("bundle2", bundles[2]), ("index", index),
            ("health", receipts[0]), ("alert", decided),
            ("delivery", record(
                decided,
                at=base + timedelta(hours=3, minutes=7))),
            ("ack", ack_for(
                decided,
                base=base + timedelta(hours=3, minutes=5)))):
        path = root / f"{name}.json"
        path.write_text(json.dumps(payload))
        paths[name] = path
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(ROOT / "scripts" /
                 "terminal_health_alert_delivery.py")
    common = ["--alert-receipt", str(paths["alert"]),
              "--health-receipt", str(paths["health"]),
              "--current-bundle", str(paths["bundle0"]),
              "--current-bundle", str(paths["bundle1"]),
              "--current-bundle", str(paths["bundle2"]),
              "--index", str(paths["index"])]
    # No health/alert policy flags: the audit recomputes
    # under the policies the decision itself declares.
    # No delivery record: blocked, exit 3.
    undelivered = subprocess.run(
        [sys.executable, script, "audit", *common],
        capture_output=True, text=True, env=env)
    assert undelivered.returncode == 3, undelivered.stderr
    assert json.loads(undelivered.stdout)["delivery"][
        "state"] == "undelivered"
    # Declared delivery + ack: complete, exit 0.  The ack is
    # historical by wall clock, so it reads expired -- still
    # complete for a notify, with renotification owed.
    out = root / "delivery-audit.json"
    run = subprocess.run(
        [sys.executable, script, "audit", *common,
         "--delivery-record", str(paths["delivery"]),
         "--ack", str(paths["ack"]),
         "--out", str(out)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    result = json.loads(out.read_text())
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["acknowledgement"]["condition_fixed"] \
        is False
    assert result["sent"] is False
    assert result["live_allowed"] is False
    verify = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out), *common,
         "--delivery-record", str(paths["delivery"]),
         "--ack", str(paths["ack"])],
        capture_output=True, text=True, env=env)
    assert verify.returncode == 0, verify.stderr
    verdict = json.loads(verify.stdout)
    assert verdict["recomputed_delivery_audit_hash"] == \
        result["delivery_audit_hash"]
    for forbidden in ("--send", "--notify", "--page",
                      "--delete", "--rotate", "--ack-now",
                      "--identity-key", "--webhook"):
        refused = subprocess.run(
            [sys.executable, script, "audit", *common,
             forbidden, "x"],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, forbidden
    dup = root / "dup.json"
    dup.write_text('{"a": 1, "a": 2}')
    nan = root / "nan.json"
    nan.write_text('{"a": NaN}')
    link = root / "link.json"
    try:
        link.symlink_to(paths["delivery"])
    except OSError:
        link = None
    for bad in (dup, nan, link):
        if bad is None:
            continue
        refused = subprocess.run(
            [sys.executable, script, "audit", *common,
             "--delivery-record", str(bad)],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, bad
    # Inputs untouched on disk.
    assert json.loads(paths["alert"].read_text()) == decided
    assert json.loads(paths["delivery"].read_text())[
        "alert_hash"] == decided["alert_hash"]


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
    script = ROOT / "scripts" / "terminal_health_alert_delivery.py"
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
        "goldenswing.execution.terminal_health_alert_delivery")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
