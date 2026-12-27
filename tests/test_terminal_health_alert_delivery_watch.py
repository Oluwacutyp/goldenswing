"""Terminal health alert delivery audit-watch proof.

Hash-verified is not authentic and a resolved finding is
not a fixed condition -- the stated honesty bounds, tested
here so nobody upgrades them.  Nothing is ever sent,
paged, acknowledged, or deleted by this organ; escalation
is a named recommendation only.  Live proof remains the
host run, demo first, kept.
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

import test_terminal_health_alert_delivery as delivery_tests
from test_terminal_health_alert_delivery import (
    DECIDED, KEY, ack_for, audit, notify_scenario,
    page_scenario, record)

from goldenswing.execution.terminal_health_alert_delivery_watch import (
    EVENTS, RECOMMENDED_ACTIONS, normalize_watch_policy,
    verify_health_alert_delivery_watch,
    watch_health_alert_delivery)

ROOT = Path(__file__).resolve().parents[1]
WATCHED = DECIDED + timedelta(minutes=30)


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _rehash_delivery(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["delivery_audit_hash"] = _hash(
        {k: v for k, v in receipt.items()
         if k != "delivery_audit_hash"})
    return receipt


def _rehash_watch(receipt):
    receipt = copy.deepcopy(receipt)
    receipt["watch_hash"] = _hash(
        {k: v for k, v in receipt.items() if k != "watch_hash"})
    return receipt


def delivered_receipt(minutes=20, acks=True):
    bundles, receipts, decided = notify_scenario()
    return audit(
        decided, receipts, bundles, [record(decided)],
        [ack_for(decided)] if acks else None,
        now=DECIDED + timedelta(minutes=minutes))


def undelivered_receipt(minutes=10):
    bundles, receipts, decided = notify_scenario()
    return audit(decided, receipts, bundles, None,
                 now=DECIDED + timedelta(minutes=minutes))


def failed_receipt(count, minutes=20):
    bundles, receipts, decided = notify_scenario()
    records = [
        record(decided, outcome="failed", minutes=1 + i,
               provider=f"{i + 1:064x}"[-64:])
        for i in range(count)]
    return audit(decided, receipts, bundles, records,
                 now=DECIDED + timedelta(minutes=minutes))


def watch(current, previous=None, now=None, **kw):
    return watch_health_alert_delivery(
        current, previous, now=now or WATCHED,
        identity_key=KEY, **kw)


def verify(receipt, current, previous=None, **kw):
    return verify_health_alert_delivery_watch(
        receipt, current, previous,
        now=WATCHED + timedelta(days=1), identity_key=KEY, **kw)


def test_baseline_complete_monitor_ack_not_fixed():
    current = delivered_receipt()
    result = watch(current)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["baseline"]
    assert result["primary_event"] == "baseline"
    assert result["comparable"] is False
    assert result["previous"]["present"] is False
    assert result["current"]["hash_verified"] is True
    assert result["current"]["condition_fixed"] is False
    assert result["escalation"]["recommended_action"] == \
        "monitor"
    assert result["escalation"]["condition_fixed"] is False
    assert result["escalation"]["delivery_proven"] is False
    assert "fresh_health_score_to_prove_recovery" in \
        result["owed"]
    assert result["sent"] is False
    assert result["external_send"] is False
    assert result["deleted"] is False
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert result["identity_key_present"] is True
    assert KEY not in repr(result)
    verdict = verify(result, current)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["recomputed_watch_hash"] == \
        result["watch_hash"]


def test_baseline_require_previous_blocked():
    result = watch(delivered_receipt(),
                   policy={"require_previous": True})
    assert result["status"] == "blocked"
    assert result["events"] == ["baseline"]
    assert "previous_receipt_required" in \
        result["blocked_findings"]
    assert "previous_delivery_audit_receipt" in result["owed"]


def test_no_change_identical_and_threshold_quiet():
    previous = delivered_receipt(minutes=10)
    same = watch(previous, previous)
    assert same["status"] == "complete"
    assert same["events"] == ["no_change"]
    assert same["comparable"] is True
    later = delivered_receipt(minutes=20)
    result = watch(later, previous)
    assert result["status"] == "complete"
    assert result["events"] == ["no_change"]
    assert result["metrics"]["receipt_gap_seconds"] == 600
    assert result["metrics"]["dead_letter_delta"] == 0
    assert result["metrics"]["ack_rate_delta_bps"] == 0


def test_recovered_and_finding_resolved():
    previous = undelivered_receipt()
    current = delivered_receipt()
    result = watch(current, previous)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["finding_resolved",
                                "recovered"]
    assert result["primary_event"] == "recovered"
    assert result["metrics"]["resolved_findings"] == [
        "required_delivery_missing"]
    assert result["metrics"]["new_findings"] == []
    verdict = verify(result, current, previous)
    assert verdict["status"] == "complete"


def test_new_finding_and_rung_down():
    previous = delivered_receipt(minutes=10)
    current = undelivered_receipt(minutes=20)
    result = watch(current, previous)
    assert result["status"] == "blocked"
    assert "new_finding" in result["events"]
    assert "rung_down" in result["events"]
    assert result["metrics"]["new_findings"] == [
        "required_delivery_missing"]
    assert result["escalation"]["recommended_action"] == \
        "escalate_owner"
    assert "owner_transport_to_send_escalation" in \
        result["owed"]
    assert result["sent"] is False
    verdict = verify(result, current, previous)
    assert verdict["status"] == "blocked"
    assert verdict["ok"] is False


def test_dead_letter_growth_thresholds_sealed():
    previous = failed_receipt(1, minutes=10)
    current = failed_receipt(3, minutes=20)
    result = watch(current, previous)
    assert result["status"] == "blocked"
    assert "dead_letter_growth" in result["events"]
    assert result["metrics"]["dead_letter_delta"] == 2
    assert "owner_transport_retry" in result["owed"]
    assert result["escalation"]["recommended_action"] == \
        "escalate_owner"
    # Sealed threshold above the growth: no event, but the
    # current audit is still blocked on its own findings.
    quiet = watch(current, previous, policy={
        "dead_letter_growth_threshold": 3,
        "dead_letter_page_threshold": 3})
    assert "dead_letter_growth" not in quiet["events"]
    assert quiet["status"] == "blocked"
    # Page threshold met: recommendation pages, never sends.
    paged = watch(failed_receipt(4, minutes=20), previous)
    assert paged["metrics"]["dead_letter_delta"] == 3
    assert paged["escalation"]["recommended_action"] == \
        "page_owner"
    assert paged["sent"] is False


def test_dead_letter_growth_even_when_eventually_delivered():
    bundles, receipts, decided = notify_scenario()
    previous = audit(
        decided, receipts, bundles,
        [record(decided, outcome="failed", minutes=1,
                provider=None)],
        now=DECIDED + timedelta(minutes=10))
    current = audit(
        decided, receipts, bundles,
        [record(decided, outcome="failed", minutes=1,
                provider=None),
         record(decided, outcome="bounced", minutes=2,
                provider="e" * 64),
         record(decided, minutes=3, provider="f" * 64)],
        [ack_for(decided)],
        now=DECIDED + timedelta(minutes=20))
    assert current["status"] == "complete"
    result = watch(current, previous)
    assert "dead_letter_growth" in result["events"]
    assert "recovered" in result["events"]
    assert result["status"] == "blocked"
    assert result["ok"] is False


def test_ack_rate_drop_and_ack_appeared_not_recovery():
    previous = delivered_receipt(minutes=10, acks=True)
    current = delivered_receipt(minutes=20, acks=False)
    assert current["status"] == "complete"
    result = watch(current, previous)
    assert "ack_rate_drop" in result["events"]
    assert result["metrics"]["ack_rate_delta_bps"] == -10000
    assert result["status"] == "blocked"
    assert "owner_acknowledgement" in result["owed"]
    quiet = watch(current, previous, policy={
        "ack_rate_drop_threshold_bps": 10000})
    assert "ack_rate_drop" in quiet["events"]
    appeared = watch(previous,
                     delivered_receipt(minutes=5, acks=False),
                     now=DECIDED + timedelta(minutes=15))
    assert "acknowledgement_appeared_not_recovery" in \
        appeared["warnings"]
    assert appeared["current"]["condition_fixed"] is False
    assert "recovered" not in appeared["events"]


def test_fixture_as_live_intrinsic_and_escalates():
    bundles, receipts, decided = notify_scenario()
    fixture = record(decided, channel="fixture",
                     source="fixture")
    current = audit(decided, receipts, bundles, [fixture],
                    now=DECIDED + timedelta(minutes=20))
    assert current["delivery"]["state"] == "fixture_only"
    for previous in (None, delivered_receipt(minutes=10)):
        result = watch(current, previous)
        assert "fixture_as_live" in result["events"]
        assert result["primary_event"] == "fixture_as_live"
        assert result["status"] == "blocked"
        assert "owner_transport_delivery" in result["owed"]
        assert result["current"]["delivered_count"] == 0
        assert result["live_allowed"] is False


def test_page_fixture_and_ack_drop_recommend_page():
    bundles, receipts, decided = page_scenario()
    decided_at = delivery_tests.NOW + timedelta(minutes=365)
    fixture = record(
        decided, channel="fixture", source="fixture",
        at=decided_at + timedelta(minutes=2))
    current = audit(
        decided, receipts, bundles, [fixture],
        now=decided_at + timedelta(minutes=10))
    result = watch(current, now=decided_at +
                   timedelta(minutes=15))
    assert "fixture_as_live" in result["events"]
    assert result["current"]["escalation_level"] == 3
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    assert result["sent"] is False


def test_tampered_previous_no_diff_no_forged_recovery():
    previous = undelivered_receipt()
    tampered = copy.deepcopy(previous)
    tampered["status"] = "complete"
    tampered["ok"] = True
    current = delivered_receipt()
    result = watch(current, tampered)
    assert result["status"] == "inconsistent"
    assert result["previous"]["hash_verified"] is False
    assert "previous_delivery_audit_hash_mismatch" in \
        result["inconsistent_findings"]
    assert "recovered" not in result["events"]
    assert "finding_resolved" not in result["events"]
    assert result["comparable"] is False
    assert result["metrics"]["new_findings"] == []


def test_tampered_current_rung_down_inconsistent():
    previous = delivered_receipt(minutes=10)
    tampered = copy.deepcopy(delivered_receipt(minutes=20))
    tampered["delivery"]["delivered_count"] = 99
    result = watch(tampered, previous)
    assert result["status"] == "inconsistent"
    assert "rung_down" in result["events"]
    assert result["current"]["hash_verified"] is False
    assert "current_delivery_audit_hash_mismatch" in \
        result["inconsistent_findings"]


def test_claims_in_receipt_named_even_when_rehashed():
    current = delivered_receipt()
    for mutate, finding in (
            (lambda r: r.update(sent=True),
             "current_receipt_send_claimed"),
            (lambda r: r.update(deleted=True),
             "current_receipt_deleted_claimed"),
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
        forged = copy.deepcopy(current)
        mutate(forged)
        result = watch(_rehash_delivery(forged))
        assert result["status"] == "inconsistent", finding
        assert finding in result["inconsistent_findings"]


def test_chronology_and_fingerprint_change():
    previous = delivered_receipt(minutes=20)
    current = delivered_receipt(minutes=10)
    result = watch(current, previous)
    assert result["status"] == "inconsistent"
    assert "previous_receipt_not_before_current" in \
        result["inconsistent_findings"]
    assert "no_change" not in result["events"]
    other = copy.deepcopy(delivered_receipt(minutes=25))
    other["alert"]["fingerprint"] = "d" * 64
    other = _rehash_delivery(other)
    reset = watch(other, delivered_receipt(minutes=10))
    assert reset["events"] == ["baseline"]
    assert "fingerprint_changed_baseline_reset" in \
        reset["warnings"]
    assert reset["comparable"] is False
    forbidden = watch(other, delivered_receipt(minutes=10),
                      policy={
                          "allow_fingerprint_change_baseline":
                          False})
    assert forbidden["status"] == "inconsistent"
    assert "fingerprint_changed" in \
        forbidden["inconsistent_findings"]


def test_stale_current_blocked_rung_down():
    previous = delivered_receipt(minutes=10)
    current = delivered_receipt(minutes=20)
    result = watch(current, previous,
                   now=DECIDED + timedelta(days=2))
    assert result["status"] == "blocked"
    assert "current_receipt_stale" in result["blocked_findings"]
    assert "rung_down" in result["events"]
    assert "no_change" not in result["events"]
    assert "fresh_delivery_audit" in result["owed"]
    fresh = watch(current, previous,
                  now=DECIDED + timedelta(days=2),
                  policy={"max_current_age_seconds": 7 * 86400})
    assert fresh["status"] == "complete"


def test_current_blocked_or_inconsistent_propagates():
    blocked = watch(undelivered_receipt())
    assert blocked["status"] == "blocked"
    assert "current_delivery_audit_blocked" in \
        blocked["blocked_findings"]
    assert "required_delivery_missing" in \
        blocked["blocked_findings"]
    inconsistent_receipt = copy.deepcopy(undelivered_receipt())
    inconsistent_receipt["status"] = "inconsistent"
    inconsistent_receipt["ok"] = False
    inconsistent_receipt["inconsistent_findings"] = [
        "required_delivery_missing"]
    inconsistent_receipt["blocked_findings"] = []
    inconsistent_receipt = _rehash_delivery(
        inconsistent_receipt)
    result = watch(inconsistent_receipt)
    assert result["status"] == "inconsistent"
    assert "current_delivery_audit_inconsistent" in \
        result["inconsistent_findings"]


def test_policy_validation_refuses():
    for bad in ({"nope": 1},
                {"dead_letter_growth_threshold": 0},
                {"dead_letter_growth_threshold": True},
                {"ack_rate_drop_threshold_bps": 10001},
                {"max_current_age_seconds": 59},
                {"require_previous": "yes"},
                {"dead_letter_growth_threshold": 5,
                 "dead_letter_page_threshold": 3},
                "nope", 42):
        try:
            normalize_watch_policy(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"policy accepted: {bad!r}")
    assert normalize_watch_policy()["dead_letter_growth_threshold"] \
        == 1


def test_verify_forged_events_and_sealed_thresholds():
    previous = delivered_receipt(minutes=10)
    current = undelivered_receipt(minutes=20)
    result = watch(current, previous)
    forged = copy.deepcopy(result)
    forged["events"] = ["recovered", "no_change"]
    forged["primary_event"] = "recovered"
    forged["status"] = "complete"
    forged["ok"] = True
    forged = _rehash_watch(forged)
    verdict = verify(forged, current, previous)
    assert verdict["status"] == "inconsistent"
    assert "event_forged_recovered" in \
        verdict["inconsistent_findings"]
    assert "event_forged_no_change" in \
        verdict["inconsistent_findings"]
    assert "event_hidden_new_finding" in \
        verdict["inconsistent_findings"]
    assert "event_hidden_rung_down" in \
        verdict["inconsistent_findings"]
    # Thresholds are sealed: pinning a looser policy at
    # verify time is a mismatch, not a re-grade.
    sealed = watch(failed_receipt(3, minutes=20),
                   failed_receipt(1, minutes=10))
    verdict = verify(
        sealed, failed_receipt(3, minutes=20),
        failed_receipt(1, minutes=10),
        policy={"dead_letter_growth_threshold": 100,
                "dead_letter_page_threshold": 100})
    assert verdict["status"] == "inconsistent"
    assert "receipt_policy_differs_from_sealed" in \
        verdict["inconsistent_findings"]
    # Claims forged into the watch receipt itself.
    claimed = copy.deepcopy(result)
    claimed["sent"] = True
    claimed["live_allowed"] = True
    claimed["escalation"]["condition_fixed"] = True
    verdict = verify(_rehash_watch(claimed), current, previous)
    assert verdict["status"] == "inconsistent"
    assert "receipt_send_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_live_allowed_claimed" in \
        verdict["inconsistent_findings"]
    assert "receipt_condition_fixed_claimed" in \
        verdict["inconsistent_findings"]


def test_forged_live_shaped_receipt_bound():
    # Honesty bound: a fully rehashed forged delivery
    # receipt watches clean.  Hash-verified is not
    # authentic; only chain recomputation (the delivery
    # organ's verify) and the host run prove more.
    forged = _rehash_delivery(delivered_receipt())
    result = watch(forged, undelivered_receipt())
    assert result["status"] == "complete"
    assert "recovered" in result["events"]
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert "never proven" in result["honesty_bound"]


def test_garbage_and_fuzz_no_raw_echo():
    secret = "s3cr3t-value-do-not-echo"
    current = delivered_receipt()
    for bad_current, bad_previous in (
            (None, None), ("nope", None), (42, []),
            ({"api_key": secret}, None),
            (current, {"api_key": secret}),
            ({"findings": [secret]}, None),
            (dict(current, findings=[secret]), None),
            (dict(current, audited_at=float("nan")), None)):
        result = watch(bad_current, bad_previous)
        assert result["status"] == "inconsistent"
        assert secret not in repr(result)
        assert result["sent"] is False
        assert result["events"]
        assert all(event in EVENTS for event in result["events"])
    verdict = verify_health_alert_delivery_watch(
        None, None, None, now=WATCHED, identity_key=KEY)
    assert verdict["status"] == "inconsistent"
    assert set(EVENTS) and set(RECOMMENDED_ACTIONS)


def _shifted(receipt, audited_at):
    shifted = copy.deepcopy(receipt)
    shifted["audited_at"] = audited_at.isoformat()
    return _rehash_delivery(shifted)


def test_cli_watch_verify_exits_and_refusals(tmp_path=None):
    import tempfile
    root = Path(tempfile.mkdtemp()) if tmp_path is None \
        else Path(tmp_path)
    # Wall-relative receipts for CLI plumbing: the watch
    # hash-verifies receipts and bounds current age against
    # wall clock, so audited_at is shifted and rehashed.
    base = datetime.now(timezone.utc).replace(microsecond=0)
    previous = _shifted(undelivered_receipt(),
                        base - timedelta(minutes=20))
    current = _shifted(delivered_receipt(),
                       base - timedelta(minutes=10))
    paths = {}
    for name, payload in (("previous", previous),
                          ("current", current)):
        path = root / f"{name}.json"
        path.write_text(json.dumps(payload))
        paths[name] = path
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    script = str(ROOT / "scripts" /
                 "terminal_health_alert_delivery_watch.py")
    common = ["--current-receipt", str(paths["current"]),
              "--previous-receipt", str(paths["previous"])]
    out = root / "watch.json"
    run = subprocess.run(
        [sys.executable, script, "watch", *common,
         "--out", str(out)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    result = json.loads(out.read_text())
    assert result["events"] == ["finding_resolved",
                                "recovered"]
    assert result["sent"] is False
    assert result["live_allowed"] is False
    verify_run = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out), *common],
        capture_output=True, text=True, env=env)
    assert verify_run.returncode == 0, verify_run.stderr
    verdict = json.loads(verify_run.stdout)
    assert verdict["recomputed_watch_hash"] == \
        result["watch_hash"]
    # Baseline without previous, and blocked current.
    baseline = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(paths["current"])],
        capture_output=True, text=True, env=env)
    assert baseline.returncode == 0, baseline.stderr
    assert json.loads(baseline.stdout)["events"] == ["baseline"]
    blocked = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(paths["previous"])],
        capture_output=True, text=True, env=env)
    assert blocked.returncode == 3, blocked.stderr
    # Sealed thresholds: verify under different flags fails.
    loosened = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out), *common,
         "--dead-letter-growth-threshold", "100",
         "--dead-letter-page-threshold", "100"],
        capture_output=True, text=True, env=env)
    assert loosened.returncode == 3, loosened.stderr
    for forbidden in ("--send", "--notify", "--page",
                      "--delete", "--rotate", "--ack-now",
                      "--identity-key", "--webhook"):
        refused = subprocess.run(
            [sys.executable, script, "watch", *common,
             forbidden, "x"],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, forbidden
    dup = root / "dup.json"
    dup.write_text('{"a": 1, "a": 2}')
    nan = root / "nan.json"
    nan.write_text('{"a": NaN}')
    big = root / "big.json"
    big.write_text('{"a": "' + "x" * 5_000_001 + '"}')
    link = root / "link.json"
    try:
        link.symlink_to(paths["current"])
    except OSError:
        link = None
    for bad in (dup, nan, big, link):
        if bad is None:
            continue
        refused = subprocess.run(
            [sys.executable, script, "watch",
             "--current-receipt", str(bad)],
            capture_output=True, text=True, env=env)
        assert refused.returncode == 2, bad
    # Inputs untouched on disk; nothing deleted.
    assert json.loads(paths["current"].read_text()) == current
    assert json.loads(paths["previous"].read_text()) == previous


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
    script = ROOT / "scripts" / "terminal_health_alert_delivery_watch.py"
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
        "goldenswing.execution.terminal_health_alert_delivery_watch")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
