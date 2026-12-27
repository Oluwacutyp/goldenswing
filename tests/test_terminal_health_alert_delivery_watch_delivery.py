"""Terminal health alert delivery watch-escalation delivery proof.

Declared/injected-sender delivery is hash-bound, never proven;
fixture is not live and ack is not fixed -- the stated honesty
bounds, tested here so nobody upgrades them.  The organ sends
nothing externally: dispatch is an owner-injected sender under
strict-bool authorization, dedupe/cooldown, and bounded retry.
Live proof remains the host run, demo first, kept.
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
from test_terminal_health_alert_delivery_watch import (
    WATCHED, delivered_receipt, failed_receipt,
    undelivered_receipt, watch)

from goldenswing.execution.terminal_health_alert_delivery_watch_delivery import (
    DELIVERY_STATES, audit_health_alert_delivery_watch_delivery,
    build_watch_delivery_record,
    deliver_health_alert_delivery_watch,
    normalize_watch_delivery_policy,
    verify_health_alert_delivery_watch_delivery,
    watch_dedupe_key)

ROOT = Path(__file__).resolve().parents[1]
NOW = WATCHED + timedelta(minutes=5)
SENDER = "a" * 64
ACTOR = "b" * 64


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _rehash(receipt, field):
    receipt = copy.deepcopy(receipt)
    receipt[field] = _hash(
        {k: v for k, v in receipt.items() if k != field})
    return receipt


def escalate_watch():
    result = watch(undelivered_receipt(minutes=20),
                   delivered_receipt(minutes=10))
    assert result["escalation"]["recommended_action"] == \
        "escalate_owner"
    return result


def page_watch():
    result = watch(failed_receipt(4, minutes=20),
                   failed_receipt(1, minutes=10))
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    return result


def monitor_watch():
    result = watch(delivered_receipt())
    assert result["escalation"]["recommended_action"] == \
        "monitor"
    return result


class FakeSender:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.payloads = []

    def __call__(self, payload):
        self.payloads.append(payload)
        outcome = self.outcomes.pop(0) \
            if self.outcomes else "delivered"
        if outcome == "raise":
            raise RuntimeError("secret transport detail xyz")
        if outcome == "malformed":
            return {"outcome": "delivered",
                    "provider_message_digest": None,
                    "raw_login": "someone@example.invalid"}
        return {"outcome": outcome,
                "provider_message_digest":
                    f"{len(self.payloads):064x}"}


def deliver(watch_receipt, sender=None, **kw):
    kw.setdefault("authorize", True)
    kw.setdefault("sender_digest", SENDER)
    kw.setdefault("now", NOW)
    kw.setdefault("identity_key", KEY)
    return deliver_health_alert_delivery_watch(
        watch_receipt, sender, **kw)


def audit(watch_receipt, records=None, acks=None, priors=None,
          **kw):
    kw.setdefault("authorize", True)
    kw.setdefault("now", NOW)
    kw.setdefault("identity_key", KEY)
    return audit_health_alert_delivery_watch_delivery(
        watch_receipt, records, acks, priors, **kw)


def verify(receipt, watch_receipt, records=None, acks=None,
           priors=None, **kw):
    kw.setdefault("now", NOW + timedelta(days=1))
    kw.setdefault("identity_key", KEY)
    return verify_health_alert_delivery_watch_delivery(
        receipt, watch_receipt, records, acks, priors, **kw)


def ack_for(watch_receipt, minutes=10, hours=12):
    acked = NOW + timedelta(minutes=minutes)
    return {
        "dedupe_key": watch_dedupe_key(watch_receipt, now=NOW),
        "acked_at": acked.isoformat(),
        "expires_at": (acked + timedelta(hours=hours))
        .isoformat(),
        "actor_digest": ACTOR,
    }


def test_not_required_sender_never_called():
    sender = FakeSender(["delivered"])
    result = deliver(monitor_watch(), sender)
    assert sender.payloads == []
    assert result["status"] == "complete" and result["ok"]
    assert result["delivery"]["state"] == "not_required"
    assert result["delivery"]["required"] is False
    assert result["sent"] is False
    assert result["external_send"] is False
    assert result["deleted"] is False
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert result["delivery"]["delivery_proven"] is False
    assert result["acknowledgement"]["condition_fixed"] is False
    assert KEY not in repr(result)
    verdict = verify(result, monitor_watch())
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["recomputed_watch_delivery_hash"] == \
        result["watch_delivery_hash"]


def test_delivered_via_injected_sender_digest_only_payload():
    sender = FakeSender(["delivered"])
    watch_receipt = escalate_watch()
    result = deliver(watch_receipt, sender)
    assert len(sender.payloads) == 1
    payload = sender.payloads[0]
    assert payload["watch_hash"] == watch_receipt["watch_hash"]
    assert payload["dedupe_key"] == result["dedupe_key"]
    assert KEY not in repr(payload)
    assert "login" not in repr(payload)
    assert "server" not in repr(payload)
    assert result["status"] == "complete" and result["ok"]
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["declared_delivery"] is True
    assert result["delivery"]["delivery_proven"] is False
    assert result["sent"] is False
    assert result["external_send"] is False
    verdict = verify(result, watch_receipt)
    assert verdict["status"] == "complete"
    assert verdict["state"] == "delivered_declared"


def test_strict_bool_authorize_and_unauthorized_not_sent():
    sender = FakeSender(["delivered"])
    watch_receipt = escalate_watch()
    for bad in ("yes", 1, None, []):
        try:
            deliver(watch_receipt, sender, authorize=bad)
        except ValueError as exc:
            assert "strict_bool" in str(exc)
        else:
            raise AssertionError(bad)
    assert sender.payloads == []
    result = deliver(watch_receipt, sender, authorize=False)
    assert sender.payloads == []
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == \
        "unauthorized_not_sent"
    assert "delivery_not_authorized" in \
        result["blocked_findings"]
    assert "owner_authorization_to_send_escalation" in \
        result["owed"]
    # Records without authorization are inconsistent.
    record = build_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=NOW)
    forged = audit(watch_receipt, [record], authorize=False)
    assert forged["status"] == "inconsistent"
    assert "delivery_without_authorization" in \
        forged["inconsistent_findings"]
    assert forged["delivery"]["state"] == "inconsistent"


def test_no_sender_required_escalation_undelivered():
    result = deliver(escalate_watch(), None)
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "undelivered"
    assert "required_watch_escalation_undelivered" in \
        result["blocked_findings"]
    assert "owner_transport_delivery" in result["owed"]


def test_bounded_retry_then_delivered_and_dead_letter():
    sender = FakeSender(["failed", "bounced", "delivered"])
    result = deliver(escalate_watch(), sender)
    assert len(sender.payloads) == 3
    assert [p["attempt_index"] for p in sender.payloads] == \
        [1, 2, 3]
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["dead_letter_count"] == 2
    assert "delivered_after_dead_letters" in result["warnings"]
    assert result["status"] == "complete"

    sender = FakeSender(["failed"] * 10)
    result = deliver(escalate_watch(), sender)
    assert len(sender.payloads) == 3  # bounded, never unbounded
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "dead_letter"
    assert "watch_escalation_dead_letter" in \
        result["blocked_findings"]
    assert "manual_owner_transport_action" in result["owed"]
    verdict = verify(result, escalate_watch())
    assert verdict["status"] == "blocked"
    assert verdict["state"] == "dead_letter"

    sender = FakeSender(["failed", "delivered"])
    result = deliver(escalate_watch(), sender,
                     policy={"max_attempts": 1})
    assert len(sender.payloads) == 1
    assert result["delivery"]["state"] == "dead_letter"


def test_failed_retry_owed_names_next_retry():
    record = build_watch_delivery_record(
        escalate_watch(), channel="owner_chat",
        sender_digest=SENDER, outcome="failed",
        attempted_at=NOW)
    result = audit(escalate_watch(), [record])
    assert result["delivery"]["state"] == "failed_retry_owed"
    assert result["delivery"]["next_retry_at"] is not None
    assert "owner_transport_retry" in result["owed"]


def test_sender_raise_and_malformed_never_echoed():
    sender = FakeSender(["raise", "malformed", "delivered"])
    result = deliver(escalate_watch(), sender)
    assert result["delivery"]["state"] == "delivered_declared"
    assert result["delivery"]["attempt_count"] == 3
    assert "secret transport detail" not in repr(result)
    assert "someone@example.invalid" not in repr(result)
    entries = result["delivery"]["entries"]
    assert entries[0]["outcome"] == "failed"
    assert entries[0]["sender_return_valid"] is False
    assert entries[1]["outcome"] == "unknown"
    assert entries[1]["sender_return_valid"] is False


def test_dedupe_cooldown_suppresses_second_send():
    watch_receipt = escalate_watch()
    first = deliver(watch_receipt, FakeSender(["delivered"]))
    sender = FakeSender(["delivered"])
    second = deliver(watch_receipt, sender,
                     prior_receipts=[first],
                     now=NOW + timedelta(minutes=10))
    assert sender.payloads == []
    assert second["delivery"]["state"] == "suppressed_cooldown"
    assert second["status"] == "complete" and second["ok"]
    assert second["delivery"]["cooldown_until"] is not None
    assert "duplicate_escalation_suppressed" in \
        second["warnings"]
    verdict = verify(second, watch_receipt, priors=[first])
    assert verdict["status"] == "complete"
    # After cooldown the sender may be used again.
    sender = FakeSender(["delivered"])
    third = deliver(watch_receipt, sender,
                    prior_receipts=[first],
                    now=NOW + timedelta(hours=2))
    assert len(sender.payloads) == 1
    assert third["delivery"]["state"] == "delivered_declared"
    # Records inside cooldown are a duplicate send.
    record = build_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=NOW + timedelta(minutes=10))
    dup = audit(watch_receipt, [record], priors=[first],
                now=NOW + timedelta(minutes=10))
    assert dup["status"] == "inconsistent"
    assert "delivery_during_cooldown" in \
        dup["inconsistent_findings"]


def test_dead_letter_cooldown_never_laundered_to_ok():
    watch_receipt = escalate_watch()
    first = deliver(watch_receipt, FakeSender(["failed"] * 3))
    assert first["delivery"]["state"] == "dead_letter"
    sender = FakeSender(["delivered"])
    second = deliver(watch_receipt, sender,
                     prior_receipts=[first],
                     now=NOW + timedelta(minutes=10))
    assert sender.payloads == []
    assert second["status"] == "blocked" and not second["ok"]
    assert "dead_letter_inside_cooldown" in \
        second["blocked_findings"]
    assert "manual_owner_transport_action" in second["owed"]


def test_tampered_prior_cannot_suppress_send():
    watch_receipt = escalate_watch()
    first = deliver(watch_receipt, FakeSender(["delivered"]))
    tampered = copy.deepcopy(first)
    tampered["delivery"]["state"] = "dead_letter"
    sender = FakeSender(["delivered"])
    result = deliver(watch_receipt, sender,
                     prior_receipts=[tampered],
                     now=NOW + timedelta(minutes=10))
    assert len(sender.payloads) == 1
    assert result["status"] == "inconsistent"
    assert any("prior_0" in f
               for f in result["inconsistent_findings"])


def test_fixture_never_live():
    sender = FakeSender(["delivered"])
    result = deliver(escalate_watch(), sender,
                     channel="fixture",
                     transport_source="fixture")
    assert len(sender.payloads) == 1
    assert result["status"] == "blocked"
    assert result["delivery"]["state"] == "fixture_only"
    assert result["delivery"]["declared_delivery"] is False
    assert "fixture_delivery_is_not_live_delivery" in \
        result["blocked_findings"]
    assert result["live_allowed"] is False


def test_accepted_unconfirmed_blocked_unless_policy_allows():
    result = deliver(escalate_watch(),
                     FakeSender(["accepted"]))
    assert result["delivery"]["state"] == \
        "accepted_unconfirmed"
    assert result["status"] == "blocked"
    allowed = deliver(
        escalate_watch(), FakeSender(["accepted"]),
        policy={"allow_accepted_as_delivered": True})
    assert allowed["status"] == "complete"
    assert allowed["delivery"]["delivery_proven"] is False


def test_page_ack_sla_overdue_late_and_on_time():
    watch_receipt = page_watch()
    delivered = deliver(watch_receipt, FakeSender(["delivered"]))
    assert delivered["delivery"]["state"] == \
        "delivered_declared"
    # Unacked past the sealed page SLA, audited later from the
    # sealed entries: blocked, ack owed.
    records = delivered["delivery"]["entries"]
    overdue = audit(watch_receipt, records,
                    now=NOW + timedelta(hours=2))
    assert overdue["status"] == "blocked"
    assert "acknowledgement_overdue" in \
        overdue["blocked_findings"]
    assert "owner_acknowledgement" in overdue["owed"]
    # On-time ack: complete, but ack is not fixed.
    ack = ack_for(watch_receipt, minutes=10)
    acked = audit(watch_receipt, records, [ack],
                  now=NOW + timedelta(minutes=20))
    assert acked["status"] == "complete" and acked["ok"]
    assert acked["acknowledgement"]["active"] is True
    assert acked["acknowledgement"]["condition_fixed"] is False
    assert "acknowledgement_is_not_recovery" in \
        acked["warnings"]
    assert "fresh_health_score_to_prove_recovery" in \
        acked["owed"]
    # Late ack is named, never forgiven silently.
    late_ack = ack_for(watch_receipt, minutes=90)
    late = audit(watch_receipt, records, [late_ack],
                 now=NOW + timedelta(hours=2))
    assert "acknowledgement_exceeded_sla" in late["warnings"]
    # Ack without delivery is inconsistent.
    orphan = audit(watch_receipt, None, [ack],
                   now=NOW + timedelta(minutes=20))
    assert orphan["status"] == "inconsistent"
    assert "acknowledgement_without_delivery" in \
        orphan["inconsistent_findings"]


def test_stale_watch_sender_never_called():
    sender = FakeSender(["delivered"])
    result = deliver(escalate_watch(), sender,
                     now=WATCHED + timedelta(days=2))
    assert sender.payloads == []
    assert result["delivery"]["state"] == "stale_watch_not_sent"
    assert result["status"] == "blocked"
    assert "fresh_delivery_watch" in result["owed"]


def test_unverified_watch_sender_never_called():
    tampered = copy.deepcopy(escalate_watch())
    tampered["escalation"]["recommended_action"] = "page_owner"
    sender = FakeSender(["delivered"])
    result = deliver(tampered, sender)
    assert sender.payloads == []
    assert result["status"] == "inconsistent"
    assert result["delivery"]["state"] == "inconsistent"
    assert "watch_hash_mismatch" in \
        result["inconsistent_findings"]
    assert result["dedupe_key"] is None


def test_forged_states_named_by_verify():
    watch_receipt = escalate_watch()
    dead = deliver(watch_receipt, FakeSender(["failed"] * 3))
    forged = copy.deepcopy(dead)
    forged["delivery"]["state"] = "delivered_declared"
    forged["status"] = "complete"
    forged["ok"] = True
    forged = _rehash(forged, "watch_delivery_hash")
    verdict = verify(forged, watch_receipt)
    assert verdict["status"] == "inconsistent"
    assert "state_forged_delivered_declared" in \
        verdict["inconsistent_findings"]
    assert "state_hidden_dead_letter" in \
        verdict["inconsistent_findings"]
    # Sealed policy cannot be loosened at verify time.
    verdict = verify(dead, watch_receipt,
                     policy={"max_attempts": 5})
    assert verdict["status"] == "inconsistent"
    assert "receipt_policy_differs_from_sealed" in \
        verdict["inconsistent_findings"]
    # Claims are inconsistent by name.
    claimed = copy.deepcopy(dead)
    claimed["sent"] = True
    claimed["live_allowed"] = True
    claimed["acknowledgement"]["condition_fixed"] = True
    claimed = _rehash(claimed, "watch_delivery_hash")
    verdict = verify(claimed, watch_receipt)
    assert "receipt_send_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_live_allowed_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_condition_fixed_claimed" in \
        verdict["inconsistent_findings"]


def test_forged_live_shaped_chain_bound_named():
    # Honesty bound: a forged live-shaped watch receipt plus
    # forged delivered records audit clean.  Hash-verified is
    # not authentic; nobody may upgrade this.
    forged_watch = _rehash(escalate_watch(), "watch_hash")
    record = build_watch_delivery_record(
        forged_watch, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=NOW)
    result = audit(forged_watch, [record])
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
            normalize_watch_delivery_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    watch_receipt = escalate_watch()
    for kwargs in (
            {"channel": "raw_email_address"},
            {"sender_digest": "owner@example.invalid"},
            {"outcome": "seen_by_human"},
            {"channel": "fixture"},
            {"attempt_index": 9}):
        args = {"channel": "owner_chat",
                "sender_digest": SENDER,
                "outcome": "delivered", "attempted_at": NOW}
        args.update(kwargs)
        try:
            build_watch_delivery_record(watch_receipt, **args)
        except ValueError:
            pass
        else:
            raise AssertionError(kwargs)


def test_garbage_inputs_never_crash_or_echo():
    for garbage in (None, [], "x", 42,
                    {"watch_hash": "raw-login-server-echo"},
                    {"schema": "nope", "secret_key": KEY}):
        result = audit(garbage, [{"raw": KEY}], [{"x": KEY}],
                       [{"y": KEY}])
        assert result["status"] == "inconsistent"
        assert result["delivery"]["state"] in DELIVERY_STATES
        assert KEY not in repr(result)
        assert "raw-login-server-echo" not in repr(result)
        assert result["sent"] is False
        assert result["external_send"] is False


def test_cli_audit_verify_exit_codes_and_refusals(tmp_path):
    # Wall-relative watch for CLI plumbing: the CLI audits at
    # wall clock, so watched_at is shifted and rehashed.
    base = datetime.now(timezone.utc).replace(microsecond=0)
    watch_receipt = escalate_watch()
    watch_receipt["watched_at"] = (
        base - timedelta(minutes=10)).isoformat()
    watch_receipt = _rehash(watch_receipt, "watch_hash")
    record = build_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="delivered",
        attempted_at=base - timedelta(minutes=5))
    watch_path = tmp_path / "watch.json"
    record_path = tmp_path / "record.json"
    out_path = tmp_path / "out.json"
    watch_path.write_text(json.dumps(watch_receipt))
    record_path.write_text(json.dumps(record))
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(ROOT / "scripts" /
                 "terminal_health_alert_delivery_watch_"
                 "delivery.py")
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
    # Unauthorized audit: blocked exit 3, nothing sent.
    run = subprocess.run(
        [sys.executable, script, "audit",
         "--watch-receipt", str(watch_path),
         "--max-watch-age-seconds", str(7 * 86400)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 3, run.stderr
    # Duplicate keys and NaN refused: exit 2.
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
    # Symlink input refused where no-follow is supported.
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
    script = ROOT / "scripts" / "terminal_health_alert_delivery_watch_delivery.py"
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
        "goldenswing.execution.terminal_health_alert_delivery_watch_delivery")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
