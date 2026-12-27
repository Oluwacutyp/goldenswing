"""Terminal health alert delivery audit-watch escalation proof.

Declared/injected-sender delivery of the audit-watch
(PR #48) escalation is hash-bound, never proven; fixture is
not live, ack is not fixed, and a repeating cooldown
suppression is not a delivered escalation -- the stated
honesty bounds, tested here so nobody upgrades them.  The
organ sends nothing externally: dispatch is an
owner-injected sender under strict-bool authorization,
dedupe/cooldown, and bounded retry.  Live proof remains
the real Windows host run, demo first, bundles/receipts
kept; forecast stays blocked, evidence is not promotion.
"""
import copy
import hashlib
import hmac
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_terminal_health_alert_delivery import KEY
from test_terminal_health_alert_delivery_watch_delivery import (
    ACTOR, FakeSender, SENDER)
from test_terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    DELIVER_NOW12, ack_for12, deliver12, escalate_watch12,
    fixture_watch12, none_watch12, page_watch12,
    suppression_watch12)
from test_terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    NOW12, delivered12, suppressed_pair12, watch12)

from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    DELIVERY_STATES,
    audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery,
    build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record,
    deliver_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch,
    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy,
    verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery,
    watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_dedupe_key)

ROOT = Path(__file__).resolve().parents[1]
DELIVER_NOW13 = NOW12 + timedelta(minutes=5)
HASH_FIELD = ("watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash")


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _rehash(receipt, field):
    receipt = copy.deepcopy(receipt)
    receipt[field] = _hash(
        {k: v for k, v in receipt.items() if k != field})
    return receipt


def none_watch13():
    result = watch12(deliver12(none_watch12(), None))
    assert result["escalation"]["recommended_action"] == "none"
    return result


def escalate_watch13():
    current = deliver12(escalate_watch12(), None,
                        now=DELIVER_NOW12 + timedelta(minutes=10))
    result = watch12(current, delivered12())
    assert result["escalation"]["recommended_action"] ==         "escalate_owner"
    assert "rung_down" in result["events"]
    return result


def page_watch13():
    current = deliver12(page_watch12(), FakeSender(["failed"] * 3))
    result = watch12(current)
    assert result["escalation"]["recommended_action"] ==         "page_owner"
    return result


def fixture_watch13():
    current = deliver12(fixture_watch12(),
                        FakeSender(["delivered"]),
                        channel="fixture",
                        transport_source="fixture")
    result = watch12(current, delivered12(
        at=DELIVER_NOW12 - timedelta(minutes=10)))
    assert "fixture_as_live" in result["events"]
    return result


def suppression_watch13():
    current, previous = suppressed_pair12()
    result = watch12(current, previous)
    assert "suppression_repeat" in result["events"]
    assert result["escalation"]["recommended_action"] ==         "escalate_owner"
    return result


def deliver13(watch_receipt, sender=None, **kw):
    kw.setdefault("authorize", True)
    kw.setdefault("sender_digest", SENDER)
    kw.setdefault("now", DELIVER_NOW13)
    kw.setdefault("identity_key", KEY)
    return deliver_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch(
        watch_receipt, sender, **kw)


def audit13(watch_receipt, records=None, acks=None, priors=None,
            **kw):
    kw.setdefault("authorize", True)
    kw.setdefault("now", DELIVER_NOW13)
    kw.setdefault("identity_key", KEY)
    return audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        watch_receipt, records, acks, priors, **kw)


def verify13(receipt, watch_receipt, records=None, acks=None,
             priors=None, **kw):
    kw.setdefault("now", DELIVER_NOW13 + timedelta(days=1))
    kw.setdefault("identity_key", KEY)
    return verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        receipt, watch_receipt, records, acks, priors, **kw)


def ack_for13(watch_receipt, minutes=10, hours=12):
    acked = DELIVER_NOW13 + timedelta(minutes=minutes)
    return {
        "dedupe_key":
            watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_dedupe_key(
                watch_receipt, now=DELIVER_NOW13),
        "acked_at": acked.isoformat(),
        "expires_at": (acked + timedelta(hours=hours))
        .isoformat(),
        "actor_digest": ACTOR,
    }


def test_not_required_sender_never_called():
    sender = FakeSender(["delivered"])
    result = deliver13(none_watch13(), sender)
    assert sender.payloads == []
    assert result["status"] == "complete" and result["ok"]
    assert result["delivery"]["state"] == "not_required"
    assert result["watch"]["current_delivery_state"] == \
        "not_required"
    for field in ("sent", "external_send", "deleted",
                  "live_allowed", "promotion_authorized"):
        assert result[field] is False
    assert result["delivery"]["delivery_proven"] is False
    assert result["acknowledgement"]["condition_fixed"] is False
    assert KEY not in repr(result)
    verdict = verify13(result, none_watch13())
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["recomputed_" + HASH_FIELD] == \
        result[HASH_FIELD]
    assert verdict["condition_fixed"] is False
    assert verdict["delivery_proven"] is False


def test_delivered_via_injected_sender_digest_only_payload():
    sender = FakeSender(["delivered"])
    watch_receipt = escalate_watch13()
    result = deliver13(watch_receipt, sender)
    assert len(sender.payloads) == 1
    payload = sender.payloads[0]
    assert payload["watch_hash"] == watch_receipt["watch_hash"]
    assert payload["dedupe_key"] == result["dedupe_key"]
    assert payload["current_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"] == \
        watch_receipt["current"]["watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"]
    assert payload["events"] == watch_receipt["events"]
    assert KEY not in repr(payload)
    assert "login" not in repr(payload)
    assert "server" not in repr(payload)
    assert result["status"] == "complete" and result["ok"]
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["declared_delivery"] is True
    assert result["delivery"]["delivery_proven"] is False
    assert result["sent"] is False
    assert result["external_send"] is False
    verdict = verify13(result, watch_receipt)
    assert verdict["status"] == "complete"
    assert verdict["state"] == "delivered_declared"


def test_strict_bool_authorize_and_unauthorized_not_sent():
    sender = FakeSender(["delivered"])
    watch_receipt = escalate_watch13()
    for bad in ("yes", 1, None, []):
        try:
            deliver13(watch_receipt, sender, authorize=bad)
        except ValueError as exc:
            assert "strict_bool" in str(exc)
        else:
            raise AssertionError(bad)
    assert sender.payloads == []
    result = deliver13(watch_receipt, sender, authorize=False)
    assert sender.payloads == []
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == \
        "unauthorized_not_sent"
    assert "delivery_not_authorized" in \
        result["blocked_findings"]
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=DELIVER_NOW13)
    forged = audit13(watch_receipt, [record], authorize=False)
    assert forged["status"] == "inconsistent"
    assert "delivery_without_authorization" in \
        forged["inconsistent_findings"]
    assert forged["delivery"]["state"] == "inconsistent"


def test_no_sender_required_escalation_undelivered():
    result = deliver13(escalate_watch13(), None)
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "undelivered"
    assert "required_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_" \
        "undelivered" in result["blocked_findings"]
    assert "owner_transport_delivery" in result["owed"]


def test_bounded_retry_then_delivered_and_dead_letter():
    sender = FakeSender(["failed", "bounced", "delivered"])
    result = deliver13(escalate_watch13(), sender)
    assert len(sender.payloads) == 3
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["dead_letter_count"] == 2
    assert result["status"] == "complete"

    sender = FakeSender(["failed"] * 10)
    watch_receipt = page_watch13()
    result = deliver13(watch_receipt, sender)
    assert len(sender.payloads) == 3  # bounded, never unbounded
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "dead_letter"
    assert "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_dead_letter" in \
        result["blocked_findings"]
    assert "manual_owner_transport_action" in result["owed"]
    verdict = verify13(result, watch_receipt)
    assert verdict["status"] == "blocked"
    assert verdict["state"] == "dead_letter"


def test_failed_retry_owed_names_next_retry():
    watch_receipt = escalate_watch13()
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="failed",
        attempted_at=DELIVER_NOW13)
    result = audit13(watch_receipt, [record])
    assert result["delivery"]["state"] == "failed_retry_owed"
    assert result["delivery"]["next_retry_at"] is not None
    assert "owner_transport_retry" in result["owed"]


def test_sender_raise_and_malformed_never_echoed():
    sender = FakeSender(["raise", "malformed", "delivered"])
    result = deliver13(escalate_watch13(), sender)
    assert result["delivery"]["state"] == "delivered_declared"
    assert "secret transport detail" not in repr(result)
    assert "someone@example.invalid" not in repr(result)
    entries = result["delivery"]["entries"]
    assert entries[0]["outcome"] == "failed"
    assert entries[1]["outcome"] == "unknown"


def test_dedupe_cooldown_suppresses_second_send():
    watch_receipt = escalate_watch13()
    first = deliver13(watch_receipt, FakeSender(["delivered"]))
    sender = FakeSender(["delivered"])
    second = deliver13(watch_receipt, sender,
                      prior_receipts=[first],
                      now=DELIVER_NOW13 + timedelta(minutes=10))
    assert sender.payloads == []
    assert second["delivery"]["state"] == "suppressed_cooldown"
    assert second["status"] == "complete" and second["ok"]
    verdict = verify13(second, watch_receipt, priors=[first])
    assert verdict["status"] == "complete"
    sender = FakeSender(["delivered"])
    third = deliver13(watch_receipt, sender,
                     prior_receipts=[first],
                     now=DELIVER_NOW13 + timedelta(hours=2))
    assert len(sender.payloads) == 1
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=DELIVER_NOW13 + timedelta(minutes=10))
    dup = audit13(watch_receipt, [record], priors=[first],
                 now=DELIVER_NOW13 + timedelta(minutes=10))
    assert dup["status"] == "inconsistent"
    assert "delivery_during_cooldown" in \
        dup["inconsistent_findings"]


def test_dead_letter_cooldown_never_laundered_to_ok():
    watch_receipt = escalate_watch13()
    first = deliver13(watch_receipt, FakeSender(["failed"] * 3))
    sender = FakeSender(["delivered"])
    second = deliver13(watch_receipt, sender,
                      prior_receipts=[first],
                      now=DELIVER_NOW13 + timedelta(minutes=10))
    assert sender.payloads == []
    assert second["status"] == "blocked" and not second["ok"]
    assert "dead_letter_inside_cooldown" in \
        second["blocked_findings"]


def test_tampered_prior_cannot_suppress_send():
    watch_receipt = escalate_watch13()
    first = deliver13(watch_receipt, FakeSender(["delivered"]))
    tampered = copy.deepcopy(first)
    tampered["delivery"]["state"] = "dead_letter"
    sender = FakeSender(["delivered"])
    result = deliver13(watch_receipt, sender,
                      prior_receipts=[tampered],
                      now=DELIVER_NOW13 + timedelta(minutes=10))
    assert len(sender.payloads) == 1
    assert result["status"] == "inconsistent"
    assert any("prior_0" in f
               for f in result["inconsistent_findings"])


def test_cross_layer_ack_prior_and_record_do_not_count():
    # Domain separation: an earlier layer's ack/prior/record
    # never acks, suppresses, or delivers this escalation.
    watch_receipt = page_watch13()
    prior_layer = deliver12(escalate_watch12(),
                           FakeSender(["delivered"]))
    sender = FakeSender(["delivered"])
    result = deliver13(watch_receipt, sender,
                      prior_receipts=[prior_layer],
                      now=DELIVER_NOW13 + timedelta(minutes=10))
    assert len(sender.payloads) == 1
    assert result["status"] == "inconsistent"  # prior named
    records = deliver13(watch_receipt,
                       FakeSender(["delivered"]))[
                           "delivery"]["entries"]
    old_ack = ack_for12(escalate_watch12(), minutes=10)
    old_ack["acked_at"] = (
        DELIVER_NOW13 + timedelta(minutes=10)).isoformat()
    old_ack["expires_at"] = (
        DELIVER_NOW13 + timedelta(hours=12)).isoformat()
    acked = audit13(watch_receipt, records, [old_ack],
                   now=DELIVER_NOW13 + timedelta(minutes=20))
    assert acked["acknowledgement"]["present"] is False
    assert "acknowledgement_dedupe_mismatch_ignored" in \
        acked["warnings"]


def test_fixture_never_live_even_for_fixture_as_live_watch():
    sender = FakeSender(["delivered"])
    result = deliver13(fixture_watch13(), sender,
                      channel="fixture",
                      transport_source="fixture")
    assert len(sender.payloads) == 1
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "fixture_only"
    assert result["delivery"]["declared_delivery"] is False
    assert "fixture_delivery_is_not_live_delivery" in \
        result["blocked_findings"]
    assert result["live_allowed"] is False
    # Owner transport for the same watch can deliver-declared.
    result = deliver13(fixture_watch13(), FakeSender(["delivered"]))
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["delivery_proven"] is False


def test_accepted_unconfirmed_blocked_unless_policy_allows():
    result = deliver13(escalate_watch13(),
                      FakeSender(["accepted"]))
    assert result["delivery"]["state"] == \
        "accepted_unconfirmed"
    assert result["status"] == "blocked"
    allowed = deliver13(
        escalate_watch13(), FakeSender(["accepted"]),
        policy={"allow_accepted_as_delivered": True})
    assert allowed["status"] == "complete"
    assert allowed["delivery"]["delivery_proven"] is False


def test_page_ack_sla_overdue_late_and_on_time():
    watch_receipt = page_watch13()
    delivered13 = deliver13(watch_receipt, FakeSender(["delivered"]))
    records = delivered13["delivery"]["entries"]
    overdue = audit13(watch_receipt, records,
                     now=DELIVER_NOW13 + timedelta(hours=2))
    assert overdue["status"] == "blocked"
    assert "acknowledgement_overdue" in \
        overdue["blocked_findings"]
    assert "owner_acknowledgement" in overdue["owed"]
    ack = ack_for13(watch_receipt, minutes=10)
    acked = audit13(watch_receipt, records, [ack],
                   now=DELIVER_NOW13 + timedelta(minutes=20))
    assert acked["status"] == "complete" and acked["ok"]
    assert acked["acknowledgement"]["active"] is True
    assert acked["acknowledgement"]["condition_fixed"] is False
    assert "acknowledgement_is_not_recovery" in \
        acked["warnings"]
    assert "fresh_health_score_to_prove_recovery" in \
        acked["owed"]
    late_ack = ack_for13(watch_receipt, minutes=90)
    late = audit13(watch_receipt, records, [late_ack],
                  now=DELIVER_NOW13 + timedelta(hours=2))
    assert "acknowledgement_exceeded_sla" in late["warnings"]
    orphan = audit13(watch_receipt, None, [ack],
                    now=DELIVER_NOW13 + timedelta(minutes=20))
    assert orphan["status"] == "inconsistent"
    assert "acknowledgement_without_delivery" in \
        orphan["inconsistent_findings"]


def test_stale_watch_sender_never_called():
    sender = FakeSender(["delivered"])
    result = deliver13(escalate_watch13(), sender,
                      now=NOW12 + timedelta(days=2))
    assert sender.payloads == []
    assert result["delivery"]["state"] == "stale_watch_not_sent"
    assert result["status"] == "blocked"
    assert "fresh_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch" in result["owed"]


def test_unverified_watch_sender_never_called():
    # Tampered escalation (manufactured page) and tampered
    # summary findings (raw echo attempt) both fail hash /
    # closed-vocab verification; sender never touched.
    tampered = copy.deepcopy(escalate_watch13())
    tampered["escalation"]["recommended_action"] = "page_owner"
    sender = FakeSender(["delivered"])
    result = deliver13(tampered, sender)
    assert sender.payloads == []
    assert result["status"] == "inconsistent"
    assert "watch_hash_mismatch" in \
        result["inconsistent_findings"]
    assert result["dedupe_key"] is None

    forged = copy.deepcopy(escalate_watch13())
    forged["current"]["findings"] = ["raw-login-server-echo"]
    forged["current"]["condition_fixed"] = True
    forged = _rehash(forged, "watch_hash")
    sender = FakeSender(["delivered"])
    result = deliver13(forged, sender)
    assert sender.payloads == []
    assert result["status"] == "inconsistent"
    assert "watch_receipt_current_findings_outside_" \
        "closed_vocab" in result["inconsistent_findings"]
    assert "watch_receipt_current_condition_fixed_claimed" \
        in result["inconsistent_findings"]
    assert "raw-login-server-echo" not in repr(result)


def test_forged_states_named_by_verify():
    watch_receipt = escalate_watch13()
    dead = deliver13(watch_receipt, FakeSender(["failed"] * 3))
    forged = copy.deepcopy(dead)
    forged["delivery"]["state"] = "delivered_declared"
    forged["status"] = "complete"
    forged["ok"] = True
    forged = _rehash(forged, HASH_FIELD)
    verdict = verify13(forged, watch_receipt)
    assert verdict["status"] == "inconsistent"
    assert "state_forged_delivered_declared" in \
        verdict["inconsistent_findings"]
    assert "state_hidden_dead_letter" in \
        verdict["inconsistent_findings"]
    verdict = verify13(dead, watch_receipt,
                      policy={"max_attempts": 5})
    assert verdict["status"] == "inconsistent"
    assert "receipt_policy_differs_from_sealed" in \
        verdict["inconsistent_findings"]
    claimed = copy.deepcopy(dead)
    claimed["sent"] = True
    claimed["live_allowed"] = True
    claimed["acknowledgement"]["condition_fixed"] = True
    claimed = _rehash(claimed, HASH_FIELD)
    verdict = verify13(claimed, watch_receipt)
    assert "receipt_send_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_live_allowed_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_condition_fixed_claimed" in \
        verdict["inconsistent_findings"]
    assert verdict["condition_fixed"] is False


def test_forged_live_shaped_chain_bound_named():
    # Honesty bound: a forged live-shaped watch receipt plus
    # forged delivered records audit clean.  Hash-verified is
    # not authentic; nobody may upgrade this.
    forged_watch = _rehash(escalate_watch13(), "watch_hash")
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        forged_watch, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=DELIVER_NOW13)
    result = audit13(forged_watch, [record])
    assert result["status"] == "complete"
    assert result["delivery"]["delivery_proven"] is False
    assert "forged live-shaped" in result["honesty_bound"]
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False


def test_policy_validation_and_record_refusals():
    for bad in ({"max_attempts": 0}, {"max_attempts": True},
                {"cooldown_seconds": -1}, {"unknown": 1},
                {"require_ack_for_escalate": "yes"}):
        try:
            normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    watch_receipt = escalate_watch13()
    for kwargs in (
            {"channel": "raw_email_address"},
            {"sender_digest": "owner@example.invalid"},
            {"outcome": "seen_by_human"},
            {"channel": "fixture"},
            {"attempt_index": 9}):
        args = {"channel": "owner_chat",
                "sender_digest": SENDER,
                "outcome": "delivered",
                "attempted_at": DELIVER_NOW13}
        args.update(kwargs)
        try:
            build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
                watch_receipt, **args)
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)


def test_garbage_inputs_never_crash_or_echo():
    for garbage in (None, [], "x", 42,
                    {"watch_hash": "raw-login-server-echo"},
                    {"schema": "nope", "secret_key": KEY}):
        result = audit13(garbage, [{"raw": KEY}], [{"x": KEY}],
                        [{"y": KEY}])
        assert result["status"] == "inconsistent"
        assert result["delivery"]["state"] in DELIVERY_STATES
        assert KEY not in repr(result)
        assert "raw-login-server-echo" not in repr(result)
        assert result["sent"] is False
        assert result["external_send"] is False
        assert result["deleted"] is False
    verdict = verify13(None, None)
    assert verdict["status"] == "inconsistent"
    assert verdict["sent"] is False


def test_cli_audit_verify_exit_codes_and_refusals(tmp_path):
    base = datetime.now(timezone.utc).replace(microsecond=0)
    watch_receipt = escalate_watch13()
    watch_receipt["watched_at"] = (
        base - timedelta(minutes=10)).isoformat()
    watch_receipt = _rehash(watch_receipt, "watch_hash")
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=base - timedelta(minutes=5))
    watch_path = tmp_path / "watch.json"
    record_path = tmp_path / "record.json"
    out_path = tmp_path / "out.json"
    watch_path.write_text(json.dumps(watch_receipt))
    record_path.write_text(json.dumps(record))
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(
        ROOT / "scripts" /
        "terminal_health_alert_delivery_watch_delivery_"
        "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py")
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(watch_path),
         "--delivery-record", str(record_path),
         "--authorize",
         "--max-watch-age-seconds", str(7 * 86400),
         "--out", str(out_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    receipt = json.loads(out_path.read_text())
    assert receipt["delivery"]["state"] == "delivered_declared"
    assert receipt["sent"] is False
    assert KEY not in out_path.read_text()
    run = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out_path),
         "--watch-receipt", str(watch_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(watch_path),
         "--max-watch-age-seconds", str(7 * 86400)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 3, run.stderr
    dup = tmp_path / "dup.json"
    dup.write_text('{"a": 1, "a": 2}')
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(dup)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2
    nan = tmp_path / "nan.json"
    nan.write_text('{"a": NaN}')
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(nan)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2
    link = tmp_path / "link.json"
    try:
        link.symlink_to(watch_path)
    except OSError:
        pass
    else:
        run = subprocess.run(
            [sys.executable, script, "audit",
             "--watch-receipt", str(link)],
            capture_output=True, text=True, env=env)
        assert run.returncode == 2
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(watch_path), "--send"],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2


def test_suppression_repeat_delivered_but_owner_review_owed():
    watch_receipt = suppression_watch13()
    sender = FakeSender(["delivered"])
    result = deliver13(watch_receipt, sender)
    assert len(sender.payloads) == 1
    assert sender.payloads[0]["primary_event"] == \
        "suppression_repeat"
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["status"] == "complete" and result["ok"]
    assert "suppression_repeat_is_not_delivery" in \
        result["warnings"]
    assert "owner_review_suppression_repeat" in result["owed"]
    assert result["watch"]["suppression_repeat"] is True
    assert result["delivery"]["delivery_proven"] is False
    verdict = verify13(result, watch_receipt)
    assert verdict["status"] == "complete"


def test_suppression_repeat_further_cooldown_blocked():
    watch_receipt = suppression_watch13()
    first = deliver13(watch_receipt, FakeSender(["delivered"]))
    sender = FakeSender(["delivered"])
    second = deliver13(watch_receipt, sender,
                      prior_receipts=[first],
                      now=DELIVER_NOW13 + timedelta(minutes=10))
    assert sender.payloads == []
    assert second["delivery"]["state"] == "suppressed_cooldown"
    assert second["status"] == "blocked" and not second["ok"]
    assert "suppression_repeat_requires_owner_review" in \
        second["blocked_findings"]
    verdict = verify13(second, watch_receipt, priors=[first])
    assert verdict["status"] == "blocked"
    forged = copy.deepcopy(second)
    forged["blocked_findings"] = [
        f for f in forged["blocked_findings"]
        if f != "suppression_repeat_requires_owner_review"]
    forged["findings"] = sorted(set(
        forged["inconsistent_findings"]
        + forged["blocked_findings"]))
    forged = _rehash(forged, HASH_FIELD)
    verdict = verify13(forged, watch_receipt, priors=[first])
    assert verdict["status"] == "inconsistent"
    assert "finding_hidden_suppression_repeat" in \
        verdict["inconsistent_findings"]


def test_dedupe_rotation_and_tampered_metrics_named():
    watch_receipt = escalate_watch13()
    assert watch_receipt["metrics"]["dedupe_changed"] is False
    rotated = copy.deepcopy(watch_receipt)
    rotated["metrics"]["dedupe_changed"] = True
    rotated = _rehash(rotated, "watch_hash")
    result = deliver13(rotated, FakeSender(["delivered"]))
    assert result["delivery"]["state"] == "delivered_declared"
    assert "dedupe_key_changed_same_fingerprint" in \
        result["warnings"]
    assert result["watch"]["dedupe_changed"] is True
    tampered = copy.deepcopy(watch_receipt)
    tampered["metrics"]["attempt_delta"] = "many"
    tampered["metrics"]["dedupe_changed"] = "yes"
    tampered["current"]["watch_suppression_repeat"] = "yes"
    tampered["current"]["watch_dedupe_changed"] = "yes"
    tampered = _rehash(tampered, "watch_hash")
    sender = FakeSender(["delivered"])
    result = deliver13(tampered, sender)
    assert sender.payloads == []
    assert result["status"] == "inconsistent"
    assert "watch_receipt_metrics_attempt_delta_invalid" in \
        result["inconsistent_findings"]
    assert "watch_receipt_metrics_dedupe_changed_invalid" in \
        result["inconsistent_findings"]
    assert "watch_receipt_current_watch_suppression_" \
        "repeat_not_bool" in result["inconsistent_findings"]
    assert "watch_receipt_current_watch_dedupe_changed_" \
        "not_bool" in result["inconsistent_findings"]


def test_dead_letter_growth_present_or_null():
    baseline = audit13(page_watch13())
    assert baseline["watch"]["dead_letter_growth_present"] is None
    for field in ("sent", "external_send", "deleted",
                  "live_allowed", "promotion_authorized"):
        assert baseline[field] is False, field
    assert baseline["watch"]["condition_fixed"] is False
    assert baseline["watch"]["delivery_proven"] is False
    assert baseline["delivery"]["delivery_proven"] is False
    watch = escalate_watch13()
    receipt = deliver13(watch, FakeSender(["delivered"]))
    assert receipt["watch"]["dead_letter_growth_present"] in (
        True, False, None)
    if watch["metrics"]["dead_letter_delta"] is None:
        assert receipt["watch"]["dead_letter_growth_present"] is None
    else:
        assert receipt["watch"]["dead_letter_growth_present"] is (
            watch["metrics"]["dead_letter_delta"] > 0)
    forged = copy.deepcopy(watch)
    forged["metrics"]["dead_letter_delta"] = 5
    forged = _rehash(forged, "watch_hash")
    sender = FakeSender(["delivered"])
    out = deliver13(forged, sender)
    assert out["status"] == "inconsistent", out
    assert any("dead_letter_growth" in f
               for f in out["inconsistent_findings"]), out
    assert sender.payloads == []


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
    script = ROOT / "scripts" / "terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py"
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
        "goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
