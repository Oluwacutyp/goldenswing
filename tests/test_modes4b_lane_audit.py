"""Modes4 slice B audit: supervisor identity/markers/argv, runtime, pipeline."""
import importlib.util
import json
import os
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldenswing.engine.pipeline import aggregate_bars, merge_events, transition
from goldenswing.engine.runtime import DeterministicRuntime, load_or_create_secret
from goldenswing.live.anchor import leaf_hash

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "run_mt5.py"
SUP_CMD = f"python.exe {SCRIPT}"
CHILD_CMD = SUP_CMD + " --engine-child"
CREATED = datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc)


def _load():
    spec = importlib.util.spec_from_file_location("run_mt5_modes4b", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load()


class FakeRun:
    """CIM table + taskkill; wmic unavailable."""

    def __init__(self, rows):
        self.live = {r["ProcessId"]: dict(r) for r in rows
                     if isinstance(r.get("ProcessId"), int)}
        self.rows = rows
        self.taskkills = []

    def __call__(self, argv):
        if argv[0] == "powershell":
            if ".Terminate()" in " ".join(argv):
                return SimpleNamespace(returncode=1, stdout="", stderr="")
            rows = [r for r in self.rows
                    if not isinstance(r.get("ProcessId"), int)
                    or r["ProcessId"] in self.live]
            return SimpleNamespace(returncode=0, stdout=json.dumps(rows),
                                   stderr="")
        if argv[0] == "taskkill":
            pid = int(argv[2])
            self.taskkills.append(pid)
            self.live.pop(pid, None)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")


def _row(pid=5780, cmd=SUP_CMD, created="20261206020000.000000+000"):
    return {"ProcessId": pid, "CreationDate": created,
            "CommandLine": cmd, "SessionId": 1, "ParentProcessId": 100}


def _proc_row(pid=5780, cmd=SUP_CMD, created=CREATED, session=1, parent=100):
    return mod._ProcRow(pid=pid, command_line=cmd, created=created,
                        session_id=session, parent_pid=parent)


# --------------------------------------------------------------- datetime
def test_cim_wmic_datetime_offset_applied_and_iso():
    parse = mod._parse_sup_cim_datetime
    # WMI offset is minutes east of UTC: 12:00+120min == 10:00 UTC.
    assert parse("20261203120000.000000+120") == datetime(
        2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    assert parse("20261203120000.500000-300") == datetime(
        2026, 12, 3, 17, 0, 0, 500000, tzinfo=timezone.utc)
    assert parse("2026-12-03T12:00:00+02:00") == datetime(
        2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    assert parse("2026-12-03T12:00:00Z") == datetime(
        2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    assert parse("2026-12-03 12:00:00.250+00:00") == datetime(
        2026, 12, 3, 12, 0, 0, 250000, tzinfo=timezone.utc)
    # /Date(ms)/ is already a UTC epoch; suffix is display offset.
    ms = int(datetime(2026, 12, 3, 12, tzinfo=timezone.utc).timestamp() * 1000)
    assert parse(f"/Date({ms}+0200)/") == datetime(
        2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    assert parse("20261203120000.000000+9999") is None
    assert parse({"x": 1}) is None
    assert parse(True) is None


def test_merge_proc_rows_fieldwise_and_dup_fuller():
    primary = [_proc_row(cmd="", created=None, session=None, parent=None),
               _proc_row(pid=6000, cmd="", created=None, session=None,
                         parent=None),
               _proc_row(pid=6000, cmd=SUP_CMD, created=CREATED)]
    secondary = [_proc_row(cmd=CHILD_CMD, created=CREATED, session=2,
                           parent=200),
                 _proc_row(pid=7000, cmd="", created=None, session=None,
                           parent=None),
                 _proc_row(pid=7000, cmd=CHILD_CMD, created=CREATED)]
    merged = {r.pid: r for r in mod._merge_proc_rows(primary, secondary)}
    # Empty primary fields fill from secondary; present fields win.
    assert merged[5780].command_line == CHILD_CMD
    assert merged[5780].created == CREATED
    assert merged[5780].session_id == 2
    assert merged[5780].parent_pid == 200
    # Duplicate pid within one source: fuller row survives.
    assert merged[6000].command_line == SUP_CMD
    assert merged[6000].created == CREATED
    assert merged[7000].command_line == CHILD_CMD


def test_proc_parsers_reject_junk_pid_and_dict_cmdline():
    rows = mod._parse_cim_json_rows(json.dumps([
        {"ProcessId": True, "CommandLine": SUP_CMD},
        {"ProcessId": 123.0, "CommandLine": SUP_CMD},
        {"ProcessId": -5, "CommandLine": SUP_CMD},
        {"ProcessId": 0, "CommandLine": SUP_CMD},
        {"ProcessId": 42, "CommandLine": {"x": SUP_CMD}},
        {"ProcessId": 43, "CommandLine": [SUP_CMD]},
        _row(44),
    ]))
    assert [r.pid for r in rows] == [44]
    csv_text = ("Node,CommandLine,CreationDate,ProcessId,SessionId,"
                "ParentProcessId\n"
                f"NODE,{SUP_CMD},20261206020000.000000+120,0,1,2\n"
                f"NODE,{SUP_CMD},20261206020000.000000+120,-3,1,2\n"
                f"NODE,{SUP_CMD},20261206020000.000000+120,55,1,2\n")
    rows = mod._parse_wmic_csv_rows(csv_text)
    assert [r.pid for r in rows] == [55]
    assert rows[0].created == datetime(2026, 12, 6, 0, 0,
                                       tzinfo=timezone.utc)


# --------------------------------------------------------------- identity
@pytest.mark.parametrize("expected,cmd,created", [
    (None, SUP_CMD, "20261206020000.000000+000"),
    (_proc_row(created=None), SUP_CMD, "20261206020000.000000+000"),
    (_proc_row(), SUP_CMD, None),
    (_proc_row(cmd=""), SUP_CMD, "20261206020000.000000+000"),
    (_proc_row(), "", "20261206020000.000000+000"),
    (_proc_row(cmd="python.exe C:/other/run_mt5.py"),
     "python.exe C:/other/run_mt5.py", "20261206020000.000000+000"),
    (_proc_row(cmd="notepad.exe " + str(SCRIPT)),
     "notepad.exe " + str(SCRIPT), "20261206020000.000000+000"),
])
def test_identity_gate_never_matches_unproven(expected, cmd, created):
    run = FakeRun([_row(os.getpid()), _row(cmd=cmd, created=created)])
    assert mod._verify_row_identity(5780, run, expected) != "match"
    outcome = mod._terminate_pid_escalated(5780, run, expected=expected)
    if expected is None:
        # No expected row supplied: identity is established from a
        # fresh fully-identified same-copy row, then re-verified.
        assert outcome.dead is True
    else:
        assert outcome.dead is False
        assert run.taskkills == []


def test_identity_gate_match_and_reuse():
    run = FakeRun([_row()])
    assert mod._verify_row_identity(5780, run, _proc_row()) == "match"
    run2 = FakeRun([_row(created="20261206050000.000000+000")])
    assert mod._verify_row_identity(5780, run2, _proc_row()) == "gone"
    run3 = FakeRun([_row(cmd="python.exe other.py")])
    assert mod._verify_row_identity(5780, run3, _proc_row()) == "gone"


def test_row_classification_executed_script_token_only():
    sup = mod._is_supervisor_row
    eng = mod._is_engine_row
    assert sup(_proc_row(cmd=SUP_CMD))
    assert eng(_proc_row(cmd=CHILD_CMD))
    assert sup(_proc_row(cmd=f"python.exe -u {SCRIPT}"))
    assert sup(_proc_row(cmd=f'"C:/Program Files/python.exe" "{SCRIPT}"'))
    # run_mt5.py merely mentioned as an argument: not a kill target.
    for cmd in (f"notepad.exe {SCRIPT}",
                f"python.exe -m pytest {SCRIPT}",
                f"python.exe other.py {SCRIPT}",
                f"python.exe -c pass {SCRIPT}",
                f"code.exe --reuse-window {SCRIPT}"):
        row = _proc_row(cmd=cmd)
        assert not sup(row) and not eng(row), cmd
    # Fate flag only as first token after the script; a
    # later --engine-child is an argv main() rejects at the
    # console — a ghost row, neither fate (modes9a).
    for cmd in (f"{SUP_CMD} --journal x --engine-child",
                f"{SUP_CMD} -- --engine-child",
                f"{SUP_CMD} --symbol --engine-child"):
        row = _proc_row(cmd=cmd)
        assert not sup(row) and not eng(row), cmd


# --------------------------------------------------------------- markers
def test_future_and_empty_markers_not_deliberate(tmp_path):
    now = time.time()
    stopped = tmp_path / "mt5_STOPPED"
    stopped.write_text("clean\n", encoding="utf-8")
    os.utime(stopped, (now + 3600, now + 3600))
    assert mod._deliberate_stop_reason(tmp_path, now - 10) is None
    stopped.write_text("   \n", encoding="utf-8")
    os.utime(stopped, (now, now))
    assert mod._deliberate_stop_reason(tmp_path, now - 10) is None
    death = tmp_path / "mt5_DEATH"
    death.write_text("2026-12-06T00:00:00 KeyboardInterrupt: stop\n",
                     encoding="utf-8")
    os.utime(death, (now + 3600, now + 3600))
    assert mod._deliberate_stop_reason(tmp_path, now - 10) is None
    # Fresh non-empty stopped still deliberate (guard).
    stopped.write_text("clean\n", encoding="utf-8")
    os.utime(stopped, (now, now))
    assert mod._deliberate_stop_reason(tmp_path, now - 10) is not None


# --------------------------------------------------------------- argv/config
def test_poll_and_allow_live_tristate(monkeypatch):
    ap = mod._engine_arg_parser()
    args = ap.parse_args([])
    assert args.poll_commands is None  # env GS_MT5_POLL_COMMANDS decides
    assert args.allow_live is None
    assert ap.parse_args(["--poll-commands"]).poll_commands is True
    assert ap.parse_args(["--no-poll-commands"]).poll_commands is False
    assert ap.parse_args(["--allow-live"]).allow_live is True
    from goldenswing.execution.mt5_runner import MT5RunnerConfig
    monkeypatch.setenv("GS_MT5_POLL_COMMANDS", "0")
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "yes")  # junk: fail-closed
    cfg = MT5RunnerConfig.from_env()
    assert cfg.poll_commands is False
    assert cfg.allow_live is False
    monkeypatch.setenv("GS_MT5_ALLOW_LIVE", "1")
    assert MT5RunnerConfig.from_env().allow_live is True


def test_blank_symbol_non_explicit_and_stripped():
    assert mod._resolve_symbol("   ", {}) == ("XAUUSD", False)
    assert mod._resolve_symbol(None, {"GS_SYMBOL": "  "}) == ("XAUUSD", False)
    assert mod._resolve_symbol(" XAUUSDm ", {}) == ("XAUUSDm", True)
    assert mod._resolve_symbol(None, {"GS_SYMBOL": " XAUUSD.r "}) == (
        "XAUUSD.r", True)
    assert mod._resolve_symbol("", {"GS_SYMBOL": "XAUUSDm"}) == (
        "XAUUSDm", True)


def test_journal_argv_last_wins_no_abbrev_expanduser(monkeypatch, tmp_path):
    assert mod._journal_value_from_argv(
        ["--journal", "/tmp/a.jsonl", "--journal", "/tmp/b.jsonl"]
    ) == "/tmp/b.jsonl"
    assert mod._journal_value_from_argv(
        ["--journal=/tmp/a.jsonl", "--journal="]) is None
    with pytest.raises(SystemExit):
        mod._engine_arg_parser().parse_args(["--journ", "/tmp/a.jsonl"])
    monkeypatch.setenv("HOME", str(tmp_path))
    assert mod._engine_journal_path("~/j.jsonl") == tmp_path / "j.jsonl"
    assert mod._engine_journal_path("   ") is None
    assert mod._journal_dir_from_argv(["--journal", "~/sub/j.jsonl"]) == (
        tmp_path / "sub").resolve()


def test_fate_flag_only_first_argv_token(monkeypatch):
    seen = {}
    monkeypatch.setattr(mod, "_run_engine",
                        lambda argv: seen.update(engine=argv) or 0)
    monkeypatch.setattr(mod, "_supervise",
                        lambda argv: seen.update(sup=argv) or 0)
    monkeypatch.setattr(mod, "_self_install_autostart", lambda d: None)
    assert mod.main(["--engine-child", "--symbol", "XAUUSD"]) == 0
    assert seen["engine"] == ["--symbol", "XAUUSD"]
    # Flag as a later token / after -- / as a value: never engine fate
    # (argparse rejects it in supervisor fate instead).
    for argv in (["--symbol", "XAUUSD", "--engine-child"],
                 ["--", "--engine-child"],
                 ["--journal", "--engine-child"]):
        seen.clear()
        with pytest.raises(SystemExit):
            mod.main(argv)
        assert "engine" not in seen


# --------------------------------------------------------------- supervise
class _Proc:
    def __init__(self, rc=1, pid=7777):
        self._rc = rc
        self.pid = pid

    def poll(self):
        return self._rc

    def terminate(self):
        pass

    def kill(self):
        pass


def _supervise(tmp_path, spawn, **kw):
    kw.setdefault("sleep_fn", lambda s: None)
    kw.setdefault("alert_fn", lambda text: None)
    return mod._supervise([], spawn=spawn, journal_dir=tmp_path, **kw)


def test_spawn_typeerror_inside_spawn_not_retried(tmp_path):
    calls = []

    def spawn(argv, env=None, log_path=None):
        calls.append(argv)
        raise TypeError("boom inside spawn after side effect")

    assert _supervise(tmp_path, spawn, max_attempts=1) == 1
    assert len(calls) == 1  # no second spawn of a second engine


def test_spawn_old_signature_without_log_path(tmp_path):
    calls = []

    def spawn(argv, env=None):
        calls.append(argv)
        return _Proc(1)

    assert _supervise(tmp_path, spawn, max_attempts=1) == 1
    assert len(calls) == 1


@pytest.mark.parametrize("junk", ["2", 2.5, True, float("nan"), -1, [1]])
def test_supervise_max_attempts_junk_sanitized(tmp_path, junk):
    def spawn(argv, env=None, log_path=None):
        (tmp_path / "mt5_STOPPED").write_text("clean\n", encoding="utf-8")
        return _Proc(0)

    assert _supervise(tmp_path, spawn, max_attempts=junk) == 0


def test_supervise_now_fn_junk_second_call(tmp_path):
    values = iter([time.time(), "junk", RuntimeError("x")])

    def now_fn():
        value = next(values, time.time())
        if isinstance(value, Exception):
            raise value
        return value

    spawn = lambda argv, env=None, log_path=None: _Proc(1)
    assert _supervise(tmp_path, spawn, max_attempts=1, now_fn=now_fn) == 1


def test_terminate_pids_junk_bool_dedupe():
    run = FakeRun([_row(5780), _row(1)])
    killed, still = mod._terminate_pids(
        [True, 0, -1, 1.5, "x", None, 5780, 5780], run)
    assert killed == [5780]
    assert still == []
    assert run.taskkills == [5780]  # bool is not pid 1; deduped
    assert mod._terminate_pids(None, run) == ([], [])
    assert mod._terminate_pids("5780", run) == ([], [])
    assert mod._terminate_pids({"pid": 5780}, run) == ([], [])
    assert mod._terminate_pids([object()], run, expected_rows="junk") == (
        [], [])


def test_heartbeat_phase_pid_and_age_checked(tmp_path, capsys):
    def run_case(hb):
        (tmp_path / "mt5_HEARTBEAT").write_text(json.dumps(hb),
                                               encoding="utf-8")
        spawn = lambda argv, env=None, log_path=None: _Proc(1, pid=7777)
        _supervise(tmp_path, spawn, max_attempts=1)
        return capsys.readouterr().out

    now = time.time()
    out = run_case({"pid": 9999, "phase": "warmup:evil",
                    "last_beat_at": now})
    assert "warmup:evil" not in out
    out = run_case({"pid": 7777, "phase": "warmup:stale",
                    "last_beat_at": now - 3600})
    assert "warmup:stale" not in out
    out = run_case({"pid": 7777, "phase": "warmup:future",
                    "last_beat_at": now + 3600})
    assert "warmup:future" not in out
    out = run_case({"pid": 7777, "phase": "warmup:qm_d1",
                    "last_beat_at": time.time()})
    assert "warmup:qm_d1" in out


# --------------------------------------------------------------- runtime
def _runtime(tmp_path, **kw):
    return DeterministicRuntime(tmp_path / "det",
                                secret=b"test-secret-32-bytes-long-xxxx", **kw)


def test_runtime_submit_refused_non_live_and_begin_live_idempotent(tmp_path):
    rt = _runtime(tmp_path)
    refused = rt.submit_intent("k1", {"side": "buy"})
    assert refused["action"] == "refused"
    assert rt.journal.head == 0
    assert rt.reconciler.unresolved() == []
    out = rt.begin_live()
    assert out["phase"] == "LIVE"
    head = rt.journal.head
    again = rt.begin_live()
    assert again["phase"] == "LIVE"
    assert rt.journal.head == head  # idempotent: no second frame
    assert rt.submit_intent("k1", {"side": "buy"})["action"] == "new"


def test_secret_strip_chmod_tighten_and_create(tmp_path, monkeypatch):
    monkeypatch.delenv("GS_ENGINE_SECRET", raising=False)
    path = tmp_path / "secret"
    path.write_bytes(b"  abc123  \n")
    os.chmod(path, 0o644)
    assert load_or_create_secret(path) == b"abc123"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    monkeypatch.setenv("GS_ENGINE_SECRET", "  envsecret  ")
    assert load_or_create_secret(path) == b"envsecret"
    monkeypatch.delenv("GS_ENGINE_SECRET")
    fresh = tmp_path / "sub" / "secret"
    secret = load_or_create_secret(fresh)
    assert fresh.read_bytes() == secret
    assert stat.S_IMODE(fresh.stat().st_mode) == 0o600
    empty = tmp_path / "empty"
    empty.write_bytes(b"   ")
    os.chmod(empty, 0o644)
    regenerated = load_or_create_secret(empty)
    assert regenerated.strip() and empty.read_bytes() == regenerated
    assert stat.S_IMODE(empty.stat().st_mode) == 0o600


def test_anchor_contiguity_gap_and_overlap_halt(tmp_path):
    rt = _runtime(tmp_path, anchor_epoch_frames=100)
    rt.begin_live()  # anchors (1,1)
    for i in range(4):
        rt.journal_event("evt", {"i": i})  # head 5, pending 2..5
    frames = {f["seq"]: f for f in rt.journal.frames()}
    ts = datetime.now(timezone.utc).isoformat()
    leaves = [leaf_hash(s, frames[s]["chain"].hex(), ts) for s in (4, 5)]
    # Append itself now refuses a gap epoch (journal5) — the
    # hole can no longer be written through the live path.
    with pytest.raises(ValueError, match="gap/overlap"):
        rt.anchor_store.append_epoch(leaves, timestamp=ts,
                                     journal_from=4, journal_to=5)
    # A gapped epoch already on disk (legacy/forged log,
    # validly signed) still halts anchoring at restart.
    from goldenswing.live import anchor as _anchor
    gap_store = _anchor.AnchorStore(str(tmp_path / "gap.jsonl"))
    gap_store.append_epoch(leaves, timestamp=ts,
                           journal_from=4, journal_to=5)
    gap_rec = json.loads((tmp_path / "gap.jsonl").read_text())
    prev = rt.anchor_store.last_record()
    gap_rec["anchor_seq"] = 2
    gap_rec["prev_epoch_root"] = prev["epoch_root"]
    gap_rec["epoch_root"] = _anchor.chain_epoch_root(
        prev["epoch_root"], gap_rec["merkle_root"])
    gap_rec["signatures"] = rt.anchor_store.signer.sign(
        _anchor._signing_message(gap_rec))
    with open(rt.anchor_store.log_path, "a") as fh:
        fh.write(json.dumps(gap_rec) + "\n")
    rt2 = _runtime(tmp_path, anchor_epoch_frames=100)
    assert rt2.anchor_status()["halted"] is True
    assert "journal range" in rt2.anchor_status()["error"]


def test_journal_event_bookkeeping_failure_distinguished(tmp_path,
                                                         monkeypatch):
    rt = _runtime(tmp_path)
    rt.begin_live()

    def boom(*a, **k):
        raise RuntimeError("leader bookkeeping down")

    monkeypatch.setattr(rt.leader, "record_chain", boom)
    meta = rt.journal_event("trade_opened", {"ticket": 1})
    assert meta is not None and meta["seq"] == rt.journal.head
    assert "bookkeeping" in meta["bookkeeping_error"]
    # A journal-append failure itself still reads as None (rejection).
    monkeypatch.setattr(rt.journal, "append",
                        lambda **k: (_ for _ in ()).throw(
                            RuntimeError("fenced")))
    assert rt.journal_event("trade_opened", {"ticket": 2}) is None


# --------------------------------------------------------------- pipeline
def test_merge_events_watermark_arrival_and_dup_strict():
    events = [
        {"timestamp": 11.0, "source_id": "b", "source_seq": 1, "kind": "t"},
        {"timestamp": 10.0, "source_id": "a", "source_seq": 1, "kind": "t"},
        {"timestamp": 11.5, "source_id": "a", "source_seq": 2, "kind": "t"},
    ]
    merged = merge_events(events, skew_s=0.0)
    assert [e.source_id for e in merged["ordered"]] == ["b", "a"]
    assert [e.timestamp for e in merged["dropped_late"]] == [10.0]
    assert merged["watermark"] == 11.5
    # Exact duplicate dedups; conflicting duplicate is strict.
    dup = [events[0], dict(events[0])]
    assert len(merge_events(dup, skew_s=0.0)["ordered"]) == 1
    with pytest.raises(ValueError):
        merge_events([events[0], {**events[0], "timestamp": 12.0}])


@pytest.mark.parametrize("bad", [
    {"timestamp": float("nan"), "source_id": "a", "source_seq": 1},
    {"timestamp": float("inf"), "source_id": "a", "source_seq": 1},
    {"timestamp": True, "source_id": "a", "source_seq": 1},
    {"timestamp": "10", "source_id": "a", "source_seq": 1},
    {"source_id": "a", "source_seq": 1},
    {"timestamp": 10.0, "source_id": "a", "source_seq": 1.5},
    {"timestamp": 10.0, "source_id": "a", "source_seq": True},
    {"timestamp": 10.0, "source_id": "a", "source_seq": -1},
    {"timestamp": 10.0, "source_seq": 1},
    {"timestamp": 10.0, "source_id": "", "source_seq": 1},
    {"timestamp": 10.0, "source_id": "a"},
    "junk",
])
def test_merge_events_junk_strict(bad):
    with pytest.raises(ValueError):
        merge_events([bad])
    with pytest.raises(ValueError):
        merge_events([], skew_s=float("nan"))
    with pytest.raises(ValueError):
        merge_events([], skew_s=-1.0)


def test_aggregate_bars_sorted_ohlc_junk_absent_timeframe():
    ticks = [{"timestamp": 30.0, "price": 103.0},
             {"timestamp": 0.0, "price": 100.0},
             {"timestamp": 10.0, "price": 105.0},
             {"timestamp": 20.0, "price": 99.0}]
    bars = aggregate_bars(ticks, timeframe_s=60.0)
    assert bars == [{"open_time": 0.0, "open": 100.0, "high": 105.0,
                     "low": 99.0, "close": 103.0, "count": 4}]
    for bad_ticks, tf in (
            ([{"price": 100.0}], 60.0),
            ([{"timestamp": 0.0}], 60.0),
            ([{"timestamp": 0.0, "price": float("nan")}], 60.0),
            ([{"timestamp": True, "price": 100.0}], 60.0),
            ([{"timestamp": 0.0, "price": -1.0}], 60.0),
            ([{"timestamp": 0.0, "price": 100.0}], 0.0),
            ([{"timestamp": 0.0, "price": 100.0}], float("inf")),
            ([{"timestamp": 0.0, "price": 100.0}], True)):
        with pytest.raises(ValueError):
            aggregate_bars(bad_ticks, timeframe_s=tf)


def test_transition_dup_backwards_refused_deep_copy():
    state = {"bars": [{"open_time": 60.0, "meta": {"x": [1]}}],
             "watermark": 60.0, "bar_count": 1}
    bar = {"open_time": 120.0, "open": 1.0, "high": 2.0, "low": 0.5,
           "close": 1.5, "meta": {"y": [2]}}
    new_state, _effects = transition(state, bar)
    assert new_state["bar_count"] == 2
    new_state["bars"][0]["meta"]["x"].append(9)
    new_state["bars"][1]["meta"]["y"].append(9)
    assert state["bars"][0]["meta"]["x"] == [1]  # deep copy
    assert bar["meta"]["y"] == [2]
    with pytest.raises(ValueError):
        transition(new_state, {"open_time": 120.0})  # duplicate
    with pytest.raises(ValueError):
        transition(new_state, {"open_time": 30.0})  # backwards
    with pytest.raises(ValueError):
        transition({}, {"open_time": float("nan")})
    with pytest.raises(ValueError):
        transition({}, {})  # absent open_time is junk, not bar 0
