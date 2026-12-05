"""GS live defect 2026-12-05: OANDA line + duplicate engine (e9f2944a).

Owner screenshot 09:32 MST: the fresh e9f2944a engine (PID 5652)
yielded getUpdates to a newer duplicate (PID 5844) whose code is
unknown — and the tap test proved NEITHER answers (5844 holds the
poll but is deaf). The same ping carried an OANDA line on an MT5-only
live system ("Now what is oanda doing in an mt5 engine system").
The R2 watchdog also claimed "commands still answer" for an engine
that had yielded.

A test changes only when factually wrong about the intended
behaviour, reason named in its comment.
"""
import json
import os
import time
from datetime import datetime, timezone

from goldenswing.execution.sole_poller import (
    _parse_cim_datetime,
    claim_sole_poller,
)
from tests.test_gs_race_selfheal import (
    _ENGINE_CMD,
    FakeRun,
    _cim_row,
    _poll_group,
)
from tests.test_mt5_telegram_control import (
    FakeApi,
    FakeSender,
    _runner,
)

GROUP = "-1004381594376"
OWNER_INT = 5478650254


def _claim_outcome(*, yield_to=None, takeover=None, consumers=None,
                   note=""):
    return {"killed": [], "still_present": [], "checked": 1,
            "takeover": list(takeover or []),
            "takeover_failed": [],
            "yield_to": list(yield_to or []),
            "consumers": list(consumers or []),
            "note": note or "sole-poller check: this is the only "
                            "engine process"}


def _wmi_now(dt):
    return dt.strftime("%Y%m%d%H%M%S") + ".000000+000"


def _wmi_ts(ts):
    return _wmi_now(datetime.fromtimestamp(ts, tz=timezone.utc))


def _heartbeat(tmp_path, pid, *, code="e9f2944a", age_s=5,
               started_age_s=3600):
    now = datetime.now(timezone.utc)
    data = {"pid": pid, "code": code,
            "started_at": datetime.fromtimestamp(
                now.timestamp() - started_age_s,
                tz=timezone.utc).isoformat(),
            "last_poll_at": datetime.fromtimestamp(
                now.timestamp() - age_s, tz=timezone.utc).isoformat(),
            "polls": 42}
    (tmp_path / f"mt5_poll_{pid}.json").write_text(json.dumps(data))
    return data


# ------------------------------------------------------- OANDA: gone


def test_startup_claim_message_has_no_oanda(tmp_path, monkeypatch):
    """Live is MT5 ONLY (owner correction 2026-12-03, re-ruled
    2026-12-05): the engine's startup claim message must never
    mention OANDA or GS_TELEGRAM_POLL. On base the OANDA line rides
    the message (UNKNOWN when the var is unset)."""
    import goldenswing.execution.sole_poller as _sp

    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: _claim_outcome(
            note="sole-poller check: this is the only engine "
                 "process"))
    monkeypatch.delenv("GS_TELEGRAM_POLL", raising=False)
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._claim_getupdates_ownership()
    text = "\n".join(runner.senders[0].texts)
    assert "sole-poller:" in text
    assert "OANDA" not in text
    assert "GS_TELEGRAM_POLL" not in text


def test_dry_poll_alarm_names_no_oanda(tmp_path):
    """The dry-poll theft alarm is a LIVE-engine message: it must
    name the duplicate engine only, never the OANDA loop. On base
    it blames "the OANDA loop with GS_TELEGRAM_POLL unset"."""
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_dry_polls = 240
    runner._tg_last_fresh_tick_ts = time.time()
    runner._tg_dry_alarm_sent = False
    runner._check_dry_poll_alarm()
    text = "\n".join(runner.senders[0].texts)
    assert text, "the alarm must fire"
    assert "OANDA" not in text
    assert "GS_TELEGRAM_POLL" not in text
    assert "duplicate" in text.lower()


# ------------------------------------------------------- start times


def test_claim_parses_powershell_date_format():
    """PowerShell's ConvertTo-Json serializes CIM DateTime as
    "/Date(<ms>)/" — the old parser only accepted the WMI
    "YYYYMMDDHHMMSS" shape, so EVERY process showed "start time
    unknown" on the live box (2026-12-05 screenshot: both engines
    dateless). On base this parses to None."""
    ms = 1796483280000
    got = _parse_cim_datetime(f"/Date({ms})/")
    assert got == datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    # The WMI shape still parses.
    assert _parse_cim_datetime("20261203120000.000000+000") == \
        datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def test_claim_report_names_real_start_times(tmp_path):
    """Consumer rows must carry a REAL start time once the
    /Date(...)/ shape parses — "start time unknown" is only honest
    when neither a heartbeat nor a CreationDate exists. On base
    both rows are dateless."""
    rows = [
        _cim_row(2222, "/Date(1796482800000)/", _ENGINE_CMD),
        _cim_row(3333, "/Date(1796483100000)/", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake,
                            heartbeat_dir=str(tmp_path))
    by_pid = {c["pid"]: c for c in out["consumers"]}
    assert by_pid[3333]["created"] == datetime.fromtimestamp(
        1796483100, tz=timezone.utc)
    assert "start time unknown" not in out["note"]


# ------------------------------------------------------- takeover


def test_claim_takeover_kills_deaf_newer_duplicate(tmp_path):
    """A newer duplicate with NO poll heartbeat that started long
    ago is DEAF: the fresh engine must TAKE OVER (terminate it),
    not step aside for it — a polling-but-deaf duplicate is worse
    than no duplicate (2026-12-05: 5844 held the poll, nobody
    answered). On base the claim only ever kills OLDER processes,
    so this newer one is yielded to instead."""
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203123000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert out["takeover"] == [3333]
    assert out["yield_to"] == []
    assert fake.taskkills == [3333]
    assert set(fake.live) == {2222}
    assert "3333" in out["note"] and "deaf" in out["note"].lower()


def test_claim_yields_to_newer_duplicate_with_fresh_heartbeat(
        tmp_path):
    """A newer duplicate PROVEN answering (fresh poll heartbeat)
    is yielded to, not killed — it is the newest live code. The
    report must name its code version. On base there is no
    heartbeat evidence at all, so the code is unnamed."""
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203123000.000000+000", _ENGINE_CMD),
    ]
    _heartbeat(tmp_path, 3333, code="e9f2944a", age_s=5)
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert out["takeover"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []
    by_pid = {c["pid"]: c for c in out["consumers"]}
    assert by_pid[3333]["code"] == "e9f2944a"
    assert by_pid[3333]["answering"] is True
    assert "e9f2944a" in out["note"]


def test_claim_yields_to_newborn_duplicate_without_heartbeat(
        tmp_path):
    """A newer duplicate that started seconds ago has had no time
    to write a heartbeat yet: provisional yield (the standby watch
    decides once the grace elapses), never an immediate kill. On
    base the claim has no heartbeat_dir parameter at all."""
    now = datetime.now(timezone.utc)
    rows = [
        _cim_row(2222, _wmi_ts(now.timestamp() - 300), _ENGINE_CMD),
        _cim_row(3333, _wmi_ts(now.timestamp() - 30), _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake,
                            heartbeat_dir=str(tmp_path))
    assert out["takeover"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


def test_claim_without_heartbeat_dir_keeps_old_rules(tmp_path):
    """No heartbeat evidence (no dir passed) means the claim
    cannot tell a live newer engine from a deaf one: the old
    rules stand (yield to newer, kill older only). This pins the
    no-evidence path so the old claim tests keep passing."""
    rows = [
        _cim_row(2222, "20261203120000.000000+000", _ENGINE_CMD),
        _cim_row(3333, "20261203123000.000000+000", _ENGINE_CMD),
    ]
    fake = FakeRun(rows)
    out = claim_sole_poller(own_pid=2222, run=fake)
    assert out["takeover"] == []
    assert out["yield_to"] == [3333]
    assert fake.taskkills == []


# ------------------------------------------------------- heartbeat


def test_heartbeat_written_on_poll_and_removed_on_yield(tmp_path):
    """A polling engine leaves a heartbeat file (pid, code, start,
    last poll) so the next starter can verify it answers; a
    yielded engine removes it so it never looks like a poller.
    On base no heartbeat file exists at all."""
    runner = _runner(tmp_path)
    api = FakeApi([])
    _poll_group(runner, api, synced=True)
    hb = tmp_path / f"mt5_poll_{os.getpid()}.json"
    assert hb.exists(), "a successful poll must leave a heartbeat"
    data = json.loads(hb.read_text())
    assert data["pid"] == os.getpid()
    assert data["code"]
    from datetime import datetime as _dt

    assert _dt.fromisoformat(data["last_poll_at"]).tzinfo is not None
    assert _dt.fromisoformat(data["started_at"]).tzinfo is not None
    runner._yield_getupdates_to([3333], announce=False)
    assert not hb.exists(), "a yielded engine must not look live"


# ------------------------------------------------------- watchdog truth


def test_watchdog_stuck_warning_tells_truth_when_yielded(tmp_path):
    """The warmup-stuck page must never claim "commands still
    answer" for an engine that yielded getUpdates (2026-12-05:
    the stuck warning said commands answer while 5652 had
    yielded to deaf 5844). It must name the holder instead.
    On base the message always claims commands answer."""
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_warmup_step = "qm_m5"
    runner._tg_warmup_step_since = time.monotonic() - 301
    runner._tg_warmup_step_paged = False
    runner._tg_yielded = True
    runner._tg_yielded_to = [5844]
    runner._tg_yielded_holders = {
        5844: {"code": "9821724c",
               "started": "2026-12-05 09:28 UTC"}}
    runner._watchdog_check()
    text = "\n".join(runner.senders[0].texts)
    assert "qm_m5" in text
    assert "commands still answer" not in text
    assert "5844" in text and "9821724c" in text
    assert "does not answer" in text.lower()


def test_watchdog_stuck_warning_keeps_live_claim_when_polling(
        tmp_path):
    """Control: an engine that still polls DOES answer, and the
    stuck page may say so."""
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_warmup_step = "qm_m5"
    runner._tg_warmup_step_since = time.monotonic() - 301
    runner._tg_warmup_step_paged = False
    runner._tg_yielded = False
    runner._watchdog_check()
    text = "\n".join(runner.senders[0].texts)
    assert "qm_m5" in text
    assert "commands still answer" in text


# ------------------------------------------------------- standby watch


def test_yielded_recheck_takes_over_from_deaf_holder(
        tmp_path, monkeypatch):
    """A yielded engine is a STANDBY, not a corpse: once the grace
    has elapsed it re-runs the claim, and a takeover outcome
    resumes polling. On base _poll_loop returns on yield and no
    re-check exists, so a yielded engine never comes back."""
    import goldenswing.execution.sole_poller as _sp

    seen = {}

    def _claim(*a, **k):
        seen.update(k)
        return _claim_outcome(
            takeover=[3333],
            note="sole-poller check: took over from deaf duplicate "
                 "engine process 3333 (no poll heartbeat) — "
                 "terminated")

    monkeypatch.setattr(_sp, "claim_sole_poller", _claim)
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_yielded = True
    runner._tg_yielded_to = [3333]
    runner._tg_yielded_since = time.monotonic() - 200
    runner._tg_yielded_recheck_ts = 0.0
    runner._yielded_recheck({})
    assert seen.get("grace_elapsed") is True
    assert getattr(runner, "_tg_yielded", True) is False
    text = "\n".join(runner.senders[0].texts)
    assert "3333" in text


def test_yielded_recheck_takes_over_on_stale_unanswered_update(
        tmp_path, monkeypatch):
    """A holder that POLLS but never answers is still deaf: if a
    peek at getUpdates finds an update older than the stale
    window sitting unanswered, the standby terminates the holder
    and takes over. A fresh update alone proves nothing (the
    holder may take it on its next poll). On base there is no
    re-check at all."""
    import goldenswing.execution.sole_poller as _sp

    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: _claim_outcome(
            yield_to=[3333],
            note="sole-poller check: newer duplicate engine "
                 "process 3333 already polling"))
    killed = {}

    def _terminate(pids, run=None):
        killed["pids"] = list(pids)
        return (list(pids), [])

    monkeypatch.setattr(_sp, "terminate_processes", _terminate)
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_yielded = True
    runner._tg_yielded_to = [3333]
    runner._tg_yielded_since = time.monotonic() - 200
    runner._tg_yielded_recheck_ts = 0.0
    stale = {"update_id": 7,
             "message": {"message_id": 1,
                         "date": int(time.time()) - 300,
                         "chat": {"id": int(GROUP)},
                         "from": {"id": OWNER_INT},
                         "text": "/status"}}
    runner._tg_api = FakeApi([stale])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert killed.get("pids") == [3333]
    assert getattr(runner, "_tg_yielded", True) is False


def test_yielded_recheck_leaves_live_holder_alone(
        tmp_path, monkeypatch):
    """Control: a holder with a fresh heartbeat and no stale
    update stays the poller — the standby keeps watching and
    does not flap. On base there is no re-check at all."""
    import goldenswing.execution.sole_poller as _sp

    monkeypatch.setattr(
        _sp, "claim_sole_poller",
        lambda *a, **k: _claim_outcome(
            yield_to=[3333],
            note="sole-poller check: newer duplicate engine "
                 "process 3333 already polling"))
    runner = _runner(tmp_path)
    runner.senders = [FakeSender()]
    runner._tg_yielded = True
    runner._tg_yielded_to = [3333]
    runner._tg_yielded_since = time.monotonic() - 200
    runner._tg_yielded_recheck_ts = 0.0
    runner._tg_api = FakeApi([])
    runner._tg_offset = 0
    runner._yielded_recheck({})
    assert getattr(runner, "_tg_yielded", False) is True
