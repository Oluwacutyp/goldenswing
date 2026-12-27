"""Terminal health alert delivery audit-watch over PR #49 proof.

Successive audit-watch escalation delivery receipts are
hash-verified, never trusted; fixture is not live, ack is
not fixed, declared delivery is not proven delivery, and a
repeating cooldown suppression is not a delivered
escalation -- the stated honesty bounds, tested here so
nobody upgrades them.  The organ sends nothing and has no
sender: escalation is a named recommendation owed to the
owner transport.  Live proof remains the real Windows host
run, demo first, bundles and receipts kept; forecast stays
blocked, evidence is not promotion or live.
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
    FakeSender, SENDER)
from test_terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    DELIVER_NOW13, ack_for13, audit13, deliver13,
    escalate_watch13, fixture_watch13, none_watch13,
    page_watch13, suppression_watch13)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record)
from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch import (
    EVENTS,
    normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy,
    verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch,
    watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery)

ROOT = Path(__file__).resolve().parents[1]
NOW13 = DELIVER_NOW13 + timedelta(minutes=30)
HASH_FIELD = "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_hash"


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, default=str).encode()).hexdigest()


def _rehash(receipt, field=HASH_FIELD):
    receipt = copy.deepcopy(receipt)
    receipt[field] = _hash(
        {k: v for k, v in receipt.items() if k != field})
    return receipt


def delivered13(at=DELIVER_NOW13, watch_receipt=None):
    return deliver13(watch_receipt or escalate_watch13(),
                     FakeSender(["delivered"]), now=at)


def watch13(current, previous=None, now=NOW13, **kw):
    kw.setdefault("identity_key", KEY)
    return watch_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
        current, previous, now=now, **kw)


def verify13(receipt, current, previous=None, **kw):
    kw.setdefault("now", NOW13 + timedelta(days=1))
    kw.setdefault("identity_key", KEY)
    return verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch(
        receipt, current, previous, **kw)


def suppressed_pair13():
    watch_receipt = suppression_watch13()
    first = delivered13(watch_receipt=watch_receipt)
    prev = deliver13(watch_receipt, FakeSender(["delivered"]),
                     prior_receipts=[first],
                     now=DELIVER_NOW13 + timedelta(minutes=10))
    cur = deliver13(watch_receipt, FakeSender(["delivered"]),
                    prior_receipts=[first],
                    now=DELIVER_NOW13 + timedelta(minutes=20))
    assert prev["delivery"]["state"] == "suppressed_cooldown"
    assert cur["delivery"]["state"] == "suppressed_cooldown"
    assert "suppression_repeat_requires_owner_review" in \
        cur["blocked_findings"]
    return cur, prev


def test_baseline_complete_none_ack_not_fixed():
    current = deliver13(none_watch13(), None)
    assert current["delivery"]["state"] == "not_required"
    result = watch13(current)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["baseline"]
    assert result["primary_event"] == "baseline"
    assert result["comparable"] is False
    assert result["previous"]["present"] is False
    assert result["current"]["hash_verified"] is True
    assert result["current"]["condition_fixed"] is False
    assert result["current"]["delivery_proven"] is False
    assert result["current"]["current_delivery_state"] == \
        "not_required"
    assert result["escalation"]["recommended_action"] == "none"
    for field in ("sent", "external_send", "deleted",
                  "live_allowed", "promotion_authorized"):
        assert result[field] is False
    assert KEY not in repr(result)
    verdict = verify13(result, current)
    assert verdict["status"] == "complete" and verdict["ok"]
    assert verdict["recomputed_watch_hash"] == \
        result["watch_hash"]
    assert verdict["condition_fixed"] is False
    assert verdict["delivery_proven"] is False


def test_baseline_delivered_and_require_previous():
    current = delivered13()
    result = watch13(current)
    assert result["status"] == "complete"
    assert result["events"] == ["baseline"]
    assert result["escalation"]["recommended_action"] in (
        "none", "monitor")
    required = watch13(current, policy={"require_previous": True})
    assert required["status"] == "blocked"
    assert "previous_receipt_required" in \
        required["blocked_findings"]
    assert any("previous_" in owed
               for owed in required["owed"])


def test_no_change_identical_receipt():
    current = delivered13()
    result = watch13(current, current)
    assert result["status"] == "complete" and result["ok"]
    assert result["events"] == ["no_change"]
    assert result["comparable"] is True
    assert result["metrics"]["new_findings"] == []
    assert result["metrics"]["dedupe_changed"] is None
    verdict = verify13(result, current, current)
    assert verdict["status"] == "complete"


def test_recovered_finding_resolved_not_fixed():
    watch_receipt = escalate_watch13()
    previous = deliver13(watch_receipt, None, now=DELIVER_NOW13)
    assert previous["delivery"]["state"] == "undelivered"
    current = delivered13(at=DELIVER_NOW13 + timedelta(minutes=10),
                         watch_receipt=watch_receipt)
    result = watch13(current, previous)
    assert "recovered" in result["events"]
    assert "finding_resolved" in result["events"]
    assert result["status"] == "complete" and result["ok"]
    assert "recovered_is_not_condition_fixed" in \
        result["warnings"]
    assert result["current"]["condition_fixed"] is False
    assert result["metrics"]["attempt_delta"] == 1
    assert result["metrics"]["fixture_delta"] == 0
    assert result["metrics"]["dedupe_changed"] is False


def test_dead_letter_growth_escalates_and_pages():
    watch_receipt = escalate_watch13()
    previous = deliver13(watch_receipt, FakeSender(["failed"]),
                        now=DELIVER_NOW13,
                        policy={"max_attempts": 1})
    current = deliver13(watch_receipt,
                       FakeSender(["failed"] * 3),
                       now=DELIVER_NOW13 + timedelta(minutes=10))
    assert current["delivery"]["state"] == "dead_letter"
    result = watch13(current, previous)
    assert "dead_letter_growth" in result["events"]
    assert result["metrics"]["dead_letter_delta"] == 2
    assert result["status"] == "blocked"
    assert "manual_owner_transport_action" in result["owed"]
    clean = delivered13()
    paged = watch13(current, clean,
                   policy={"dead_letter_page_threshold": 3})
    assert paged["escalation"]["recommended_action"] == \
        "page_owner"
    verdict = verify13(paged, current, clean)
    assert verdict["status"] == "blocked"


def test_dead_letter_baseline_page_pages():
    current = deliver13(page_watch13(),
                       FakeSender(["failed"] * 3))
    result = watch13(current)
    assert result["status"] == "blocked"
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    assert "manual_owner_transport_action" in result["owed"]
    assert "watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_escalation_dead_letter" in \
        result["blocked_findings"]


def test_retry_overdue_named_grace_sealed():
    watch_receipt = escalate_watch13()
    record = build_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_record(
        watch_receipt, channel="owner_chat",
        sender_digest=SENDER, outcome="failed",
        attempted_at=DELIVER_NOW13)
    current = audit13(watch_receipt, [record])
    assert current["delivery"]["state"] == "failed_retry_owed"
    inside = watch13(current, now=DELIVER_NOW13
                    + timedelta(minutes=30))
    assert "retry_overdue" not in inside["events"]
    overdue = watch13(current, now=DELIVER_NOW13
                     + timedelta(hours=2))
    assert "retry_overdue" in overdue["events"]
    assert overdue["primary_event"] == "retry_overdue"
    assert overdue["metrics"]["retry_overdue_seconds"] > 0
    assert "owner_transport_retry" in overdue["owed"]
    deferred = watch13(
        current, now=DELIVER_NOW13 + timedelta(hours=2),
        policy={"retry_grace_seconds": 7200})
    assert "retry_overdue" not in deferred["events"]


def test_fixture_as_live_never_laundered():
    current = deliver13(fixture_watch13(),
                       FakeSender(["delivered"]),
                       channel="fixture",
                       transport_source="fixture")
    assert current["delivery"]["state"] == "fixture_only"
    result = watch13(current, delivered13(
        at=DELIVER_NOW13 - timedelta(minutes=10)))
    assert "fixture_as_live" in result["events"]
    assert result["status"] == "blocked"
    assert result["live_allowed"] is False
    assert result["current"]["delivery_proven"] is False
    assert result["metrics"]["fixture_delta"] == 1
    assert "fixture_record_count_grew" in result["warnings"]


def test_ack_overdue_and_ack_rate_drop():
    watch_receipt = page_watch13()
    delivered = deliver13(watch_receipt,
                         FakeSender(["delivered"]))
    records = delivered["delivery"]["entries"]
    overdue = audit13(watch_receipt, records,
                     now=DELIVER_NOW13 + timedelta(hours=2))
    result = watch13(overdue, now=DELIVER_NOW13
                    + timedelta(hours=2, minutes=5))
    assert "ack_overdue" in result["events"]
    assert result["escalation"]["recommended_action"] == \
        "page_owner"
    assert "owner_acknowledgement" in result["owed"]
    ack = ack_for13(watch_receipt, minutes=10)
    acked = audit13(watch_receipt, records, [ack],
                   now=DELIVER_NOW13 + timedelta(minutes=20))
    dropped = watch13(overdue, acked,
                     now=DELIVER_NOW13 + timedelta(hours=2,
                                                 minutes=5))
    assert "ack_rate_drop" in dropped["events"]
    assert dropped["metrics"]["ack_rate_delta_bps"] == -10000
    appeared = watch13(acked, delivered)
    assert "acknowledgement_appeared_not_recovery" in \
        appeared["warnings"]
    assert appeared["current"]["condition_fixed"] is False


def test_suppression_repeat_escalates_not_quiet():
    current, previous = suppressed_pair13()
    result = watch13(current, previous)
    assert "suppression_repeat" in result["events"]
    assert result["status"] == "blocked"
    assert "suppression_repeat" in result["blocked_findings"]
    assert "owner_review_suppression_repeat" in result["owed"]
    assert result["escalation"]["recommended_action"] == \
        "escalate_owner"
    assert result["delivery_proven"] if "delivery_proven" \
        in result else True
    assert result["current"]["delivery_proven"] is False
    # A single further suppression of a suppression_repeat
    # watch already carries the delivery organ's
    # owner-review block: intrinsic event, never quiet
    # dedupe working as intended.
    single = watch13(current, delivered13())
    assert "suppression_repeat" in single["events"]
    assert single["status"] == "blocked"
    assert single["current"]["watch_suppression_repeat"] \
        is True
    verdict = verify13(result, current, previous)
    assert verdict["status"] == "blocked"
    assert verdict["primary_event"] == result["primary_event"]


def test_tampered_current_and_previous_no_diff():
    current = delivered13(at=DELIVER_NOW13
                         + timedelta(minutes=10))
    previous = delivered13()
    tampered_prev = copy.deepcopy(previous)
    tampered_prev["delivery"]["dead_letter_count"] = 9
    result = watch13(current, tampered_prev)
    assert result["status"] == "inconsistent"
    assert result["comparable"] is False
    assert any("hash_mismatch" in f
               for f in result["inconsistent_findings"])
    assert "recovered" not in result["events"]
    tampered_cur = copy.deepcopy(current)
    tampered_cur["status"] = "complete"
    tampered_cur["findings"] = ["raw-login-server-echo"]
    result = watch13(_rehash(tampered_cur), previous)
    assert result["status"] == "inconsistent"
    assert "raw-login-server-echo" not in repr(result)


def test_forged_live_shaped_receipt_watches_clean_bound():
    # Honesty bound: unkeyed hashes -- a forged live-shaped
    # receipt can watch clean; never delivery_proven/live.
    forged = delivered13()
    result = watch13(forged, delivered13(
        at=DELIVER_NOW13 - timedelta(minutes=10)))
    assert result["current"]["delivery_proven"] is False
    assert result["live_allowed"] is False
    assert result["promotion_authorized"] is False
    assert "never" in result["honesty_bound"]


def test_claims_named_inconsistent():
    current = delivered13()
    for mutate in (
            lambda r: r.update(sent=True),
            lambda r: r.update(live_allowed=True),
            lambda r: r.update(promotion_authorized=True),
            lambda r: r.update(deleted=True),
            lambda r: r["delivery"].update(
                delivery_proven=True),
            lambda r: r["acknowledgement"].update(
                condition_fixed=True),
            lambda r: r["watch"].update(comparable="yes"),
            lambda r: r["watch"].update(
                current_delivery_state="teleported"),
            lambda r: r["watch"].update(
                suppression_repeat="yes"),
            lambda r: r["watch"].update(
                suppression_repeat=True),
            lambda r: r["watch"].update(
                dedupe_changed="yes")):
        forged = copy.deepcopy(current)
        mutate(forged)
        result = watch13(_rehash(forged))
        assert result["status"] == "inconsistent", result
        assert result["current"]["hash_verified"] is False


def test_fingerprint_change_baseline_and_forbidden():
    previous = delivered13()
    current = delivered13(at=DELIVER_NOW13
                         + timedelta(minutes=10))
    current["watch"]["fingerprint"] = "f" * 64
    current = _rehash(current)
    result = watch13(current, previous)
    assert "baseline" in result["events"]
    assert "fingerprint_changed_baseline_reset" in \
        result["warnings"]
    forbidden = watch13(
        current, previous,
        policy={"allow_fingerprint_change_baseline": False})
    assert forbidden["status"] == "inconsistent"
    assert "fingerprint_changed" in \
        forbidden["inconsistent_findings"]


def test_chronology_and_stale_current():
    previous = delivered13(at=DELIVER_NOW13
                          + timedelta(minutes=20))
    current = delivered13(at=DELIVER_NOW13
                         + timedelta(minutes=10))
    result = watch13(current, previous)
    assert result["status"] == "inconsistent"
    assert "previous_receipt_not_before_current" in \
        result["inconsistent_findings"]
    stale = watch13(delivered13(), now=DELIVER_NOW13
                   + timedelta(days=2))
    assert stale["status"] == "blocked"
    assert "current_receipt_stale" in stale["blocked_findings"]
    assert "rung_down" in stale["events"]


def test_policy_strict_and_sealed_in_verify():
    for bad in ({"nope": 1}, {"require_previous": 1},
                {"dead_letter_growth_threshold": True},
                {"dead_letter_growth_threshold": 0},
                {"dead_letter_page_threshold": 1,
                 "dead_letter_growth_threshold": 2},
                {"retry_grace_seconds": -1}):
        try:
            normalize_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_policy(
                bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    current, previous = suppressed_pair13()
    result = watch13(current, previous)
    loosened = verify13(result, current, previous,
                       policy={"retry_grace_seconds": 9999})
    assert loosened["status"] == "inconsistent"
    assert "receipt_policy_differs_from_sealed" in \
        loosened["inconsistent_findings"]


def test_verify_forged_recovered_and_hidden_suppression():
    current, previous = suppressed_pair13()
    result = watch13(current, previous)
    forged = copy.deepcopy(result)
    forged["events"] = ["recovered"]
    forged["primary_event"] = "recovered"
    forged["status"] = "complete"
    forged["ok"] = True
    forged = _rehash(forged, "watch_hash")
    verdict = verify13(forged, current, previous)
    assert verdict["status"] == "inconsistent"
    assert "event_forged_recovered" in \
        verdict["inconsistent_findings"]
    assert "event_hidden_suppression_repeat" in \
        verdict["inconsistent_findings"]
    claimed = copy.deepcopy(result)
    claimed["sent"] = True
    claimed = _rehash(claimed, "watch_hash")
    verdict = verify13(claimed, current, previous)
    assert verdict["status"] == "inconsistent"
    assert "receipt_send_claimed" in \
        verdict["inconsistent_findings"]


def test_garbage_inputs_never_crash_or_echo():
    for garbage in (None, [], "x", 3, {"login": "raw-secret"}):
        result = watch13(garbage, garbage)
        assert result["status"] == "inconsistent"
        assert "raw-secret" not in repr(result)
        assert result["sent"] is False
    assert set(EVENTS) >= {"suppression_repeat", "baseline"}


def test_cli_watch_verify_exit_codes_and_refusals(tmp_path):
    current, previous = suppressed_pair13()
    base = datetime.now(timezone.utc).replace(microsecond=0)
    for receipt, minutes in ((previous, 20), (current, 10)):
        receipt["audited_at"] = (
            base - timedelta(minutes=minutes)).isoformat()
    previous = _rehash(previous)
    current = _rehash(current)
    cur = tmp_path / "cur.json"
    prev = tmp_path / "prev.json"
    out = tmp_path / "watch.json"
    cur.write_text(json.dumps(current))
    prev.write_text(json.dumps(previous))
    script = str(ROOT / "scripts" /
                 "terminal_health_alert_delivery_watch_"
                 "delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py")
    env = dict(os.environ, GS_TERMINAL_IDENTITY_KEY=KEY)
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(cur),
         "--previous-receipt", str(prev),
         "--out", str(out)],
        capture_output=True, text=True, env=env)
    # Suppression repeat is blocked: exit 3, never sent.
    assert run.returncode == 3, run.stderr
    receipt = json.loads(out.read_text())
    assert "suppression_repeat" in receipt["events"]
    assert receipt["sent"] is False
    assert KEY not in out.read_text()
    run = subprocess.run(
        [sys.executable, script, "verify",
         "--receipt", str(out),
         "--current-receipt", str(cur),
         "--previous-receipt", str(prev)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 3, run.stderr
    clean = tmp_path / "clean.json"
    clean_receipt = deliver13(none_watch13(), None)
    clean_receipt["audited_at"] = (
        base - timedelta(minutes=5)).isoformat()
    clean.write_text(json.dumps(_rehash(clean_receipt)))
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(clean)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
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
    run = subprocess.run(
        [sys.executable, script, "watch",
         "--current-receipt", str(tmp_path / "missing.json")],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2
    # No send/ack/retry/delete mode exists.
    run = subprocess.run(
        [sys.executable, script, "send",
         "--current-receipt", str(clean)],
        capture_output=True, text=True, env=env)
    assert run.returncode == 2


def test_suppression_watch_delivered_still_owes_review():
    # Delivering this layer does not retroactively deliver
    # the suppressed escalation: complete, but owner review
    # owed by name and no suppression_repeat event invented.
    current = delivered13(watch_receipt=suppression_watch13())
    assert current["status"] == "complete"
    result = watch13(current)
    assert result["status"] == "complete" and result["ok"]
    assert "suppression_repeat" not in result["events"]
    assert result["current"]["watch_suppression_repeat"] \
        is True
    assert "suppression_repeat_is_not_delivery" in \
        result["warnings"]
    assert "owner_review_suppression_repeat" in result["owed"]
    assert result["current"]["delivery_proven"] is False
    assert result["current"]["condition_fixed"] is False
    verdict = verify13(result, current)
    assert verdict["status"] == "complete" and verdict["ok"]


def test_hidden_suppression_block_named_by_verify():
    current, previous = suppressed_pair13()
    result = watch13(current, previous)
    forged = copy.deepcopy(result)
    forged["events"] = ["no_change"]
    forged["primary_event"] = "no_change"
    forged["blocked_findings"] = [
        f for f in forged["blocked_findings"]
        if f != "suppression_repeat"]
    forged["findings"] = sorted(set(
        forged["inconsistent_findings"]
        + forged["blocked_findings"]))
    forged = _rehash(forged, "watch_hash")
    verdict = verify13(forged, current, previous)
    assert verdict["status"] == "inconsistent"
    assert "event_hidden_suppression_repeat" in \
        verdict["inconsistent_findings"]
    assert "event_forged_no_change" in \
        verdict["inconsistent_findings"]


def test_bound_dead_letter_growth_present_or_null():
    # Null: no comparable delta in the embedded watch.
    current = deliver13(page_watch13(),
                        FakeSender(["failed"] * 3))
    assert current["watch"][
        "dead_letter_growth_present"] is None
    result = watch13(current)
    assert result["current"][
        "watch_dead_letter_growth_present"] is None
    assert result["metrics"][
        "watch_dead_letter_growth_present"] is None
    # True: bound growth owes owner review, never quiet.
    forged = copy.deepcopy(delivered13())
    forged["watch"]["dead_letter_growth_present"] = True
    if "dead_letter_growth" not in forged["watch"]["events"]:
        forged["watch"]["events"] = sorted(
            set(forged["watch"]["events"])
            | {"dead_letter_growth"},
            key=lambda e: (
                "baseline no_change new_finding "
                "finding_resolved dead_letter_growth "
                "ack_rate_drop ack_overdue retry_overdue "
                "fixture_as_live suppression_repeat "
                "recovered rung_down").split().index(e)
            if e in (
                "baseline no_change new_finding "
                "finding_resolved dead_letter_growth "
                "ack_rate_drop ack_overdue retry_overdue "
                "fixture_as_live suppression_repeat "
                "recovered rung_down").split() else 99)
    forged = _rehash(forged)
    result = watch13(forged)
    assert result["current"][
        "watch_dead_letter_growth_present"] is True
    assert result["metrics"][
        "watch_dead_letter_growth_present"] is True
    assert "watch_dead_letter_growth_requires_owner_review" \
        in result["warnings"]
    assert "owner_review_watch_dead_letter_growth" \
        in result["owed"]
    for field in ("sent", "external_send", "deleted",
                  "live_allowed", "promotion_authorized"):
        assert result[field] is False
    assert result["escalation"]["condition_fixed"] is False
    assert result["escalation"]["delivery_proven"] is False
    verdict = verify13(result, forged)
    assert verdict["ok"], verdict
    # Malformed: named inconsistent, never zero-filled.
    bad = copy.deepcopy(delivered13())
    bad["watch"]["dead_letter_growth_present"] = "yes"
    bad = _rehash(bad)
    result = watch13(bad)
    assert result["status"] == "inconsistent"
    assert any("dead_letter_growth_present_not_bool_or_null"
               in f for f in result["inconsistent_findings"])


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
    script = ROOT / "scripts" / "terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch.py"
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
        "goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch")
    assert own.CLAIM_SCOPE == \
        "consistency_only_not_capture_authenticity"
