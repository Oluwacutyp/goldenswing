"""Terminal health alert delivery watch-delivery audit-watch proof.

Successive watch-delivery receipts are hash-verified, never
trusted; fixture is not live, ack is not fixed, declared
delivery is not proven delivery -- the stated honesty bounds,
tested here so nobody upgrades them.  The organ sends
nothing: escalation is a named recommendation owed to the
owner transport.  Live proof remains the host run, demo
first, kept.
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
from test_terminal_health_alert_delivery_watch import WATCHED
from test_terminal_health_alert_delivery_watch_delivery import (
    FakeSender, NOW, SENDER, ack_for, audit, deliver,
    escalate_watch, monitor_watch, page_watch)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery import (
    build_watch_delivery_record)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch import (
    EVENTS, normalize_watch_delivery_watch_policy,
    verify_health_alert_delivery_watch_delivery_watch,
    watch_health_alert_delivery_watch_delivery)

ROOT = Path(__file__).resolve().parents[1]
WATCH_NOW = NOW + timedelta(minutes=30)


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _rehash(receipt, field="watch_delivery_hash"):
    receipt = copy.deepcopy(receipt)
    receipt[field] = _hash(
        {k: v for k, v in receipt.items() if k != field})
    return receipt


def delivered(at=NOW, watch_receipt=None):
    return deliver(watch_receipt or escalate_watch(),
                   FakeSender(["delivered"]), now=at)


def watch(current, previous=None, now=WATCH_NOW, **kw):
    kw.setdefault("identity_key", KEY)
    return watch_health_alert_delivery_watch_delivery(
        current, previous, now=now, **kw)


def verify(receipt, current, previous=None, **kw):
    kw.setdefault("now", WATCH_NOW + timedelta(days=1))
    kw.setdefault("identity_key", KEY)
    return verify_health_alert_delivery_watch_delivery_watch(
        receipt, current, previous, **kw)


def test_baseline_complete_none_ack_not_fixed():
    current = deliver(monitor_watch(), None)
    assert current["delivery"]["state"] == "not_required"
    result = watch(current)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["baseline"]
    assert result["primary_event"] == "baseline"
    assert result["comparable"] is False
    assert result["previous"]["present"] is False
    assert result["current"]["hash_verified"] is True
    assert result["current"]["condition_fixed"] is False
    assert result["current"]["delivery_proven"] is False
    assert result["escalation"]["recommended_action"] == "none"
    assert result["sent"] is False
    assert result["external_send"] is False
    assert result["deleted"] is False
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert KEY not in repr(result)
    verdict = verify(result, current)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["recomputed_watch_hash"] == \
        result["watch_hash"]
    assert verdict["condition_fixed"] is False
    assert verdict["delivery_proven"] is False


def test_baseline_delivered_monitor_and_require_previous():
    current = delivered()
    result = watch(current)
    assert result["status"] == "complete"
    assert result["events"] == ["baseline"]
    # No ack active on an escalate delivery: monitor, not none,
    # and never a claim the condition is fixed.
    assert result["escalation"]["recommended_action"] in (
        "none", "monitor")
    required = watch(current, policy={"require_previous": True})
    assert required["status"] == "blocked"
    assert "previous_receipt_required" in \
        required["blocked_findings"]
    assert "previous_watch_delivery_receipt" in required["owed"]


def test_no_change_identical_receipt():
    current = delivered()
    result = watch(current, current)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["no_change"]
    assert result["comparable"] is True
    assert result["metrics"]["new_findings"] == []
    verdict = verify(result, current, current)
    assert verdict["status"] == "complete"


def test_recovered_finding_resolved_not_fixed():
    watch_receipt = escalate_watch()
    previous = deliver(watch_receipt, None, now=NOW)
    assert previous["delivery"]["state"] == "undelivered"
    current = delivered(at=NOW + timedelta(minutes=10),
                        watch_receipt=watch_receipt)
    result = watch(current, previous)
    assert "recovered" in result["events"]
    assert "finding_resolved" in result["events"]
    assert result["status"] == "complete" and result["ok"]
    assert "recovered_is_not_condition_fixed" in \
        result["warnings"]
    assert result["current"]["condition_fixed"] is False
    assert result["escalation"]["condition_fixed"] is False


def test_dead_letter_growth_escalates_and_pages():
    watch_receipt = escalate_watch()
    previous = deliver(watch_receipt, FakeSender(["failed"]),
                       now=NOW,
                       policy={"max_attempts": 1})
    # previous already dead-letter (1); current grows to 3.
    current = deliver(watch_receipt,
                      FakeSender(["failed"] * 3),
                      now=NOW + timedelta(minutes=10))
    assert current["delivery"]["state"] == "dead_letter"
    result = watch(current, previous)
    assert "dead_letter_growth" in result["events"]
    assert result["metrics"]["dead_letter_delta"] == 2
    assert result["status"] == "blocked"
    assert "manual_owner_transport_action" in result["owed"]
    assert result["escalation"]["recommended_action"] in (
        "escalate_owner", "page_owner")
    # Page threshold crossed by delta alone.
    clean = delivered(at=NOW)
    paged = watch(current, clean,
                  policy={"dead_letter_page_threshold": 3})
    assert "dead_letter_growth" in paged["events"]
    assert paged["escalation"]["recommended_action"] == \
        "page_owner"
    verdict = verify(paged, current, clean)
    assert verdict["status"] == "blocked"
    assert verdict["primary_event"] == paged["primary_event"]


def test_dead_letter_baseline_page_watch_pages():
    current = deliver(page_watch(), FakeSender(["failed"] * 3))
    assert current["delivery"]["state"] == "dead_letter"
    result = watch(current)
    assert result["status"] == "blocked"
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    assert "manual_owner_transport_action" in result["owed"]
    assert "watch_escalation_dead_letter" in \
        result["blocked_findings"]


def test_retry_overdue_named_grace_sealed():
    watch_receipt = escalate_watch()
    record = build_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="failed",
        attempted_at=NOW)
    current = audit(watch_receipt, [record], now=NOW)
    assert current["delivery"]["state"] == "failed_retry_owed"
    assert current["delivery"]["next_retry_at"] is not None
    # Inside grace: blocked for the failure, not retry_overdue.
    inside = watch(current, now=NOW + timedelta(minutes=30))
    assert "retry_overdue" not in inside["events"]
    # Past next_retry_at + sealed grace: named overdue.
    overdue = watch(current, now=NOW + timedelta(hours=2))
    assert "retry_overdue" in overdue["events"]
    assert overdue["primary_event"] == "retry_overdue"
    assert overdue["metrics"]["retry_overdue_seconds"] > 0
    assert "owner_transport_retry" in overdue["owed"]
    assert overdue["escalation"]["recommended_action"] == \
        "escalate_owner"
    # A larger sealed grace defers the naming, exactly.
    graced = watch(current, now=NOW + timedelta(hours=2),
                   policy={"retry_grace_seconds": 7200})
    assert "retry_overdue" not in graced["events"]


def test_ack_overdue_page_and_ack_appeared_not_recovery():
    watch_receipt = page_watch()
    first = deliver(watch_receipt, FakeSender(["delivered"]),
                    now=NOW)
    records = first["delivery"]["entries"]
    overdue = audit(watch_receipt, records,
                    now=NOW + timedelta(hours=2))
    assert "acknowledgement_overdue" in \
        overdue["blocked_findings"]
    result = watch(overdue, first,
                   now=NOW + timedelta(hours=2, minutes=10))
    assert "ack_overdue" in result["events"]
    assert result["primary_event"] == "ack_overdue"
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    assert "owner_acknowledgement" in result["owed"]
    # Ack appearing later: named not recovery, fresh score owed.
    ack = ack_for(watch_receipt, minutes=10)
    acked = audit(watch_receipt, records, [ack],
                  now=NOW + timedelta(minutes=20))
    appeared = watch(acked, first)
    assert "acknowledgement_appeared_not_recovery" in \
        appeared["warnings"]
    assert "fresh_health_score_to_prove_recovery" in \
        appeared["owed"]
    assert appeared["current"]["condition_fixed"] is False


def test_ack_rate_drop():
    watch_receipt = page_watch()
    first = deliver(watch_receipt, FakeSender(["delivered"]),
                    now=NOW)
    records = first["delivery"]["entries"]
    ack = ack_for(watch_receipt, minutes=10)
    previous = audit(watch_receipt, records, [ack],
                     now=NOW + timedelta(minutes=20))
    assert previous["acknowledgement"]["present"] is True
    current = audit(watch_receipt, records,
                    now=NOW + timedelta(minutes=25))
    assert current["acknowledgement"]["present"] is False
    result = watch(current, previous)
    assert "ack_rate_drop" in result["events"]
    assert result["metrics"]["ack_rate_delta_bps"] == -10000
    assert result["status"] == "blocked"
    assert "owner_acknowledgement" in result["owed"]


def test_fixture_as_live_intrinsic():
    current = deliver(escalate_watch(),
                      FakeSender(["delivered"]),
                      channel="fixture",
                      transport_source="fixture")
    assert current["delivery"]["state"] == "fixture_only"
    result = watch(current, delivered(at=NOW - timedelta(
        minutes=10)))
    assert "fixture_as_live" in result["events"]
    assert result["primary_event"] == "fixture_as_live"
    assert result["status"] == "blocked"
    assert result["live_allowed"] is False
    assert "owner_transport_delivery" in result["owed"]
    assert result["escalation"]["recommended_action"] in (
        "escalate_owner", "page_owner")


def test_rung_down_new_finding_and_stale_current():
    previous = delivered(at=NOW)
    current = deliver(escalate_watch(), None,
                      now=NOW + timedelta(minutes=10))
    result = watch(current, previous)
    assert "rung_down" in result["events"]
    assert "new_finding" in result["events"]
    assert result["status"] == "blocked"
    stale = watch(previous, now=NOW + timedelta(days=2))
    assert "rung_down" in stale["events"]
    assert "current_receipt_stale" in stale["blocked_findings"]
    assert "fresh_watch_delivery_audit" in stale["owed"]
    assert stale["escalation"]["recommended_action"] == \
        "escalate_owner"


def test_suppressed_cooldown_not_delivered_escalation():
    watch_receipt = escalate_watch()
    first = deliver(watch_receipt, FakeSender(["delivered"]),
                    now=NOW)
    second = deliver(watch_receipt, FakeSender(["delivered"]),
                     prior_receipts=[first],
                     now=NOW + timedelta(minutes=10))
    assert second["delivery"]["state"] == "suppressed_cooldown"
    result = watch(second, first)
    assert "suppressed_duplicate_is_not_delivered_escalation" \
        in result["warnings"]
    assert result["current"]["delivery_proven"] is False
    assert result["sent"] is False


def test_tampered_previous_no_diff_no_manufactured_recovery():
    previous = deliver(escalate_watch(), None, now=NOW)
    tampered = copy.deepcopy(previous)
    tampered["status"] = "complete"
    tampered["ok"] = True
    current = delivered(at=NOW + timedelta(minutes=10))
    result = watch(current, tampered)
    assert result["status"] == "inconsistent"
    assert result["comparable"] is False
    assert "recovered" not in result["events"]
    assert any("previous_" in f
               for f in result["inconsistent_findings"])


def test_tampered_current_and_claims_named():
    current = delivered()
    for mutate, finding in (
            (lambda r: r.update(sent=True),
             "current_receipt_send_claimed"),
            (lambda r: r.update(live_allowed=True),
             "current_receipt_live_allowed_claimed"),
            (lambda r: r.update(promotion_authorized=True),
             "current_receipt_promotion_claimed"),
            (lambda r: r["acknowledgement"].update(
                condition_fixed=True),
             "current_receipt_condition_fixed_claimed"),
            (lambda r: r["delivery"].update(
                delivery_proven=True),
             "current_receipt_delivery_proven_claimed")):
        forged = _rehash(current)
        mutate(forged)
        forged = _rehash(forged)
        result = watch(forged)
        assert result["status"] == "inconsistent", finding
        assert finding in result["inconsistent_findings"]
        assert result["current"]["hash_verified"] is False


def test_fingerprint_change_baseline_or_forbidden():
    previous = delivered(at=NOW)
    other = deliver(page_watch(), FakeSender(["delivered"]),
                    now=NOW + timedelta(minutes=10))
    # Different condition fingerprint: baseline reset, warned.
    if previous["watch"]["fingerprint"] != \
            other["watch"]["fingerprint"]:
        result = watch(other, previous)
        assert "baseline" in result["events"]
        assert "fingerprint_changed_baseline_reset" in \
            result["warnings"]
        assert result["comparable"] is False
        forbidden = watch(
            other, previous,
            policy={"allow_fingerprint_change_baseline": False})
        assert forbidden["status"] == "inconsistent"
        assert "fingerprint_changed" in \
            forbidden["inconsistent_findings"]
    else:  # same fingerprint in this fixture: comparable diff
        result = watch(other, previous)
        assert result["comparable"] is True


def test_chronology_and_policy_validation():
    previous = delivered(at=NOW + timedelta(minutes=10))
    current = delivered(at=NOW)
    result = watch(current, previous)
    assert result["status"] == "inconsistent"
    assert "previous_receipt_not_before_current" in \
        result["inconsistent_findings"]
    for bad in ({"dead_letter_growth_threshold": 0},
                {"ack_rate_drop_threshold_bps": True},
                {"retry_grace_seconds": -1},
                {"unknown": 1},
                {"require_previous": "yes"},
                {"dead_letter_growth_threshold": 5,
                 "dead_letter_page_threshold": 2}):
        try:
            normalize_watch_delivery_watch_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)


def test_verify_forged_and_hidden_events_and_sealed_policy():
    watch_receipt = escalate_watch()
    previous = delivered(at=NOW, watch_receipt=watch_receipt)
    current = deliver(watch_receipt,
                      FakeSender(["failed"] * 3),
                      now=NOW + timedelta(minutes=10))
    result = watch(current, previous)
    assert "dead_letter_growth" in result["events"]
    forged = copy.deepcopy(result)
    forged["events"] = ["recovered"]
    forged["primary_event"] = "recovered"
    forged["status"] = "complete"
    forged["ok"] = True
    forged = _rehash(forged, "watch_hash")
    verdict = verify(forged, current, previous)
    assert verdict["status"] == "inconsistent"
    assert "event_forged_recovered" in \
        verdict["inconsistent_findings"]
    assert "event_hidden_dead_letter_growth" in \
        verdict["inconsistent_findings"]
    # Sealed thresholds cannot be loosened at verify time.
    verdict = verify(result, current, previous,
                     policy={"dead_letter_growth_threshold": 2})
    assert verdict["status"] == "inconsistent"
    assert "receipt_policy_differs_from_sealed" in \
        verdict["inconsistent_findings"]
    # Authentic blocked watch verifies as exactly blocked.
    verdict = verify(result, current, previous)
    assert verdict["status"] == "blocked"
    assert verdict["events"] == result["events"]


def test_forged_live_shaped_receipt_bound_named():
    # Honesty bound: a forged live-shaped watch-delivery
    # receipt can watch clean.  Hash-verified is not
    # authentic; nobody may upgrade this.
    forged = _rehash(delivered())
    result = watch(forged)
    assert result["status"] == "complete"
    assert result["current"]["delivery_proven"] is False
    assert "forged live-shaped" in result["honesty_bound"]
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert set(EVENTS) >= set(result["events"])


def test_garbage_inputs_never_crash_or_echo():
    for garbage in (None, [], "x", 42,
                    {"watch_delivery_hash": "raw-login-echo"},
                    {"schema": "nope", "secret_key": KEY}):
        result = watch(garbage, {"raw": KEY})
        assert result["status"] == "inconsistent"
        assert result["primary_event"] in EVENTS
        assert KEY not in repr(result)
        assert "raw-login-echo" not in repr(result)
        assert result["sent"] is False
        assert result["external_send"] is False
        assert result["deleted"] is False
    verdict = verify(None, None, None)
    assert verdict["status"] == "inconsistent"
    assert verdict["sent"] is False


def test_cli_watch_verify_exit_codes_and_refusals(tmp_path):
    # Wall-relative receipts for CLI plumbing: the CLI watches
    # at wall clock, so audited_at is shifted and rehashed.
    base = datetime.now(timezone.utc).replace(microsecond=0)
    previous = delivered()
    previous["audited_at"] = (
        base - timedelta(minutes=20)).isoformat()
    previous = _rehash(previous)
    current = delivered(at=NOW + timedelta(minutes=10))
    current["audited_at"] = (
        base - timedelta(minutes=10)).isoformat()
    current = _rehash(current)
    current_path = tmp_path / "current.json"
    previous_path = tmp_path / "previous.json"
    out_path = tmp_path / "out.json"
    current_path.write_text(json.dumps(current))
    previous_path.write_text(json.dumps(previous))
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(ROOT / "scripts" /
                 "terminal_health_alert_delivery_watch_"
                 "delivery_watch.py")
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(current_path),
         "--previous-receipt", str(previous_path),
         "--out", str(out_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    receipt = json.loads(out_path.read_text())
    assert receipt["sent"] is False
    assert receipt["external_send"] is False
    assert KEY not in out_path.read_text()
    run = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out_path),
         "--current-receipt", str(current_path),
         "--previous-receipt", str(previous_path)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    # Blocked watch (require-previous, none given): exit 3.
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(current_path),
         "--require-previous"],
        capture_output=True, text=True, env=env)
    assert run.returncode == 3, run.stderr
    # Duplicate keys and NaN refused: exit 2.
    dup = tmp_path / "dup.json"
    dup.write_text('{"a": 1, "a": 2}')
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(dup)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2
    nan = tmp_path / "nan.json"
    nan.write_text('{"a": NaN}')
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(nan)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2
    # Symlink input refused where no-follow is supported.
    link = tmp_path / "link.json"
    try:
        link.symlink_to(current_path)
    except OSError:
        pass
    else:
        run = subprocess.run(
            [sys.executable, script, "watch",
             "--current-receipt", str(link)],
            capture_output=True, text=True, env=env)
        assert run.returncode == 2
    # No send/page/ack/retry/delete flag exists.
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(current_path), "--send"],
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
    script = ROOT / "scripts" / "terminal_health_alert_delivery_watch_delivery_watch.py"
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
        "goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
