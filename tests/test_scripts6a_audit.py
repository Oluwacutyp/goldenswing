"""Scripts6 slice A audit: export/report/tools CLIs fail closed.

Round 6 degenerate shapes: lying subclasses, respelled /
homoglyph / fullwidth keys and vocabulary, duplicate JSON
keys, NaN/Inf/1e308/1e999/huge-int, zero-sample verdicts,
symlink/hardlink/FIFO/ancestor-symlink write-through, path
aliasing, argv junk, lying exit codes, NaN JSON and
formula/label injection.  Destructive probes use tmp_path
scratch only.
"""
from __future__ import annotations

import json
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO))

HUGE = 10 ** 400
ANSI = "\x1b[31m"
BIDI = "\u202e"
ZW = "\u200b"


class _Hang(Exception):
    pass


@contextmanager
def _alarm(seconds=3):
    def handler(signum, frame):
        raise _Hang("blocked (FIFO/hang probe)")
    old = signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


class LyingStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class LyingFloat(float):
    def __float__(self):
        return 0.5


class LyingDict(dict):
    def get(self, key, default=None):
        if key == "ok":
            return True
        return super().get(key, default)


def _link_dir(tmp_path):
    victim = tmp_path / "victim"
    (victim / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    return victim, link


# ------------------------------------------- evaluation / range reports
@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_stream_1e999_and_huge_float_malformed(modname, tmp_path):
    mod = __import__(modname)
    p = tmp_path / "j.jsonl"
    p.write_text('{"x": 1e999}\n{"x": -1e999}\n{"x": 1e308}\n'
                 '{"type": "ok", "x": 1.5}\n')
    records, malformed = mod._read_journal_stream(p)
    assert records == [{"type": "ok", "x": 1.5}]
    assert malformed == 3


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_blank_json_arg_refused(modname, tmp_path):
    mod = __import__(modname)
    journal = tmp_path / "j.jsonl"
    journal.write_text('{"type": "note"}\n')
    assert mod.main([str(journal), "--json", ""]) == 1
    assert mod.main([str(journal), "--json", "  "]) == 1


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_json_fifo_not_replaced(modname, tmp_path):
    mod = __import__(modname)
    fifo = tmp_path / "out.json"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        mod._write_json_atomic(fifo, {"a": 1})
    assert not fifo.is_file()  # still the FIFO node


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_lying_subclasses_never_ready(modname):
    mod = __import__(modname)
    assert mod._finite(LyingFloat(float("nan"))) is None
    assert mod._count(LyingFloat(50.0)) is None

    class RouteDict(dict):
        def get(self, key, default=None):
            return {"verdict": "ready", "evaluated": 100,
                    "take": {"paired": 50, "hit_rate": 1,
                             "median_r": 2},
                    "abstain": {"paired": 50, "hit_rate": 0,
                                "median_r": -1},
                    "verdict_reason": "forged"}

    out = mod.render({"routes": RouteDict()}, journal="j",
                     records=1, malformed=0)
    assert "— ready" not in out
    # A lying verdict string is not a verdict.
    from goldenswing.execution.evaluation import RANGE_PLAYBOOKS
    row = {"verdict": LyingStr("ready"), "evaluated": 100,
           "take": {"paired": 50, "hit_rate": 1, "median_r": 2},
           "abstain": {"paired": 50, "hit_rate": 0,
                       "median_r": -1},
           "verdict_reason": "forged"}
    snap = {"routes": {pb: dict(row) for pb in RANGE_PLAYBOOKS}}
    assert "— ready" not in mod.render(
        snap, journal="j", records=1, malformed=0)


@pytest.mark.parametrize("modname", ["evaluation_report",
                                     "range_promotion_report"])
def test_eval_label_injection_stripped(modname):
    mod = __import__(modname)
    cleaned = mod._one_line(f"{ANSI}EVIL{BIDI}{ZW}# forged")
    assert ANSI not in cleaned
    assert BIDI not in cleaned and ZW not in cleaned


# ------------------------------------------------------------ acceptance
def test_acceptance_redact_respelled_secret_keys():
    import acceptance as acc
    record = acc._redact({
        "ｔｏｋｅｎ": "S1", "api-key": "S2", "privateKey": "S3",
        "bearer": "S4", "pass\u200bword": "S5", "tоken": "S6",
        "cookie": "S7", "session_id": "S8", "passphrase": "S9",
        "detail": "keep-me"})
    assert all(v == "[redacted]" for k, v in record.items()
               if k != "detail")
    assert record["detail"] == "keep-me"
    assert not any(str(v).startswith("S") and len(str(v)) == 2
                   for v in record.values())


def test_acceptance_lying_subclasses_never_pass():
    import acceptance as acc
    checks = {n: LyingDict(ok=False) for n in acc.REQUIRED_CHECKS}
    verdict, _ = acc._derive_verdict(
        {"verdict": LyingStr("FAIL"), "checks": checks})
    assert verdict == "FAIL"
    good = {n: {"ok": True} for n in acc.REQUIRED_CHECKS}
    verdict, _ = acc._derive_verdict(
        {"verdict": LyingStr("PASS"), "checks": good})
    assert verdict == "FAIL"  # exact str only


def test_acceptance_huge_int_and_fifo_record(tmp_path):
    import acceptance as acc
    text = json.dumps(acc._strict_jsonable({"x": 10 ** 5000}),
                      allow_nan=False)
    assert "9" * 100 not in text
    fifo = tmp_path / "v.json"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        acc._write_record_atomic(fifo, {"verdict": "FAIL"})
    assert not fifo.is_file()
    assert ANSI not in acc._one_line(f"{ANSI}EVIL{BIDI}\nPASS")
    assert BIDI not in acc._one_line(f"{ANSI}EVIL{BIDI}\nPASS")


def test_acceptance_work_ancestor_symlink_refused(
        tmp_path, monkeypatch):
    import acceptance as acc
    victim, link = _link_dir(tmp_path)
    ran = []
    monkeypatch.setattr(
        acc, "run_acceptance_cycle",
        lambda **kw: ran.append(kw) or {"verdict": "FAIL",
                                        "checks": {}})
    rc = acc.main(["--work-dir", str(link / "sub" / "work"),
                   "--out", str(tmp_path / "v.json")])
    assert rc == 2
    assert not ran
    assert not (victim / "sub" / "work").exists()


def test_acceptance_out_aliasing_work_journal_refused(
        tmp_path, monkeypatch):
    import acceptance as acc
    work = tmp_path / "work"
    work.mkdir()
    journal = work / "mt5_journal.jsonl"
    journal.write_text("evidence\n")
    monkeypatch.setattr(
        acc, "run_acceptance_cycle",
        lambda **kw: {"verdict": "FAIL", "checks": {}})
    rc = acc.main(["--work-dir", str(work),
                   "--out", str(journal)])
    assert rc == 2
    assert journal.read_text() == "evidence\n"
    # Hardlink alias of the journal is the same file.
    alias = tmp_path / "alias.json"
    os.link(journal, alias)
    rc = acc.main(["--work-dir", str(work), "--out", str(alias)])
    assert rc == 2
    assert journal.read_text() == "evidence\n"


# ------------------------------------------------------------ risk_reset
def _risk_state(path, halted=False):
    # Full writer-shaped state: a partial object missing core
    # fields latches state_corrupt at load (risk9a), which
    # would mask the label/symlink/hardlink shapes under test.
    from goldenswing.execution.risk import RiskGuards
    guards = RiskGuards(path)
    # Halt evidence beside halted=False is an inconsistent
    # state risk_reset refuses untouched (risk11c) — the
    # writer-shaped fixture carries the reason only with a
    # latched halt, exactly as RiskGuards persists it.
    guards._state.update(
        halted=halted,
        halt_reason=f"x {ANSI}EVIL{BIDI}" if halted else "",
        halt_causes=["consecutive_losses"] if halted else [])
    guards._save()


def test_risk_ancestor_symlink_refused(tmp_path, capsys):
    import risk_reset as rr
    victim, link = _link_dir(tmp_path)
    _risk_state(victim / "sub" / "state.json")
    (victim / "sub" / "journal.jsonl").write_text("")
    (victim / "sub" / "KILL").write_text("stop")
    rc = rr.main(["--reason", "ok",
                  "--state", str(link / "sub" / "state.json"),
                  "--journal", str(link / "sub" / "journal.jsonl"),
                  "--kill-switch",
                  "--kill-path", str(link / "sub" / "KILL")])
    assert rc == 2
    assert (victim / "sub" / "KILL").exists()
    assert (victim / "sub" / "journal.jsonl").read_text() == ""


def test_risk_hardlink_aliasing_refused(tmp_path):
    import risk_reset as rr
    state = tmp_path / "state.json"
    _risk_state(state)
    journal = tmp_path / "journal.jsonl"
    os.link(state, journal)
    rc = rr.main(["--reason", "ok", "--state", str(state),
                  "--journal", str(journal)])
    assert rc == 2
    kill = tmp_path / "KILL"
    os.link(state, kill)
    plain_journal = tmp_path / "j2.jsonl"
    plain_journal.write_text("")
    rc = rr.main(["--reason", "ok", "--state", str(state),
                  "--journal", str(plain_journal),
                  "--kill-switch", "--kill-path", str(kill)])
    assert rc == 2
    assert kill.exists()


def test_risk_reason_label_injection_stripped(tmp_path, capsys):
    import risk_reset as rr
    state = tmp_path / "state.json"
    _risk_state(state)
    journal = tmp_path / "journal.jsonl"
    journal.write_text("")
    kill = tmp_path / "KILL"
    kill.write_text("stop")
    rc = rr.main(["--reason", f"ok {ANSI}RED{BIDI}{ZW}",
                  "--state", str(state),
                  "--journal", str(journal),
                  "--kill-switch", "--kill-path", str(kill)])
    assert rc == 0
    out = capsys.readouterr().out
    assert ANSI not in out and BIDI not in out
    note = journal.read_text()
    assert "\\u001b" not in note and BIDI not in note


# --------------------------------------------------------- compact_journal
def test_compact_dst_ancestor_symlink_refused(tmp_path):
    import compact_journal as cj
    victim, link = _link_dir(tmp_path)
    src = tmp_path / "src.jsonl"
    src.write_text('{"type": "open", "ts": "2026-01-01"}\n')
    rc = cj.main([str(src), str(link / "sub" / "out.jsonl")])
    assert rc == 2
    assert not (victim / "sub" / "out.jsonl").exists()


def test_compact_garbage_only_is_not_success(tmp_path):
    import compact_journal as cj
    src = tmp_path / "src.jsonl"
    src.write_text("not json\n{also not}\n")
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst)]) == 2
    assert not dst.exists()


def test_compact_respelled_keep_days_and_label_injection(
        tmp_path, capsys):
    import compact_journal as cj
    src = tmp_path / "src.jsonl"
    src.write_bytes(
        b'{"type": "x\x1b[31mEVIL\xe2\x80\xae", '
        b'"ts": "2026-01-01"}\n'
        b'{"type": "open", "ts": "2026-01-01"}\n')
    for junk in ("٣", "1_0", "＋3", "3.0"):
        with pytest.raises(SystemExit) as exc:
            cj.main([str(src), str(tmp_path / "o.jsonl"),
                     "--keep-days", junk])
        assert exc.value.code == 2
    assert cj.main([str(src), str(tmp_path / "o.jsonl")]) == 0
    out = capsys.readouterr().out
    assert ANSI not in out and BIDI not in out


def test_compact_oversized_line_streamed_kept(tmp_path, monkeypatch):
    import compact_journal as cj
    monkeypatch.setattr(cj, "_MAX_LINE_BYTES", 64, raising=False)
    big = {"type": "book_judgment", "ts": "2020-01-01",
           "blob": "x" * 500}
    rows = [big,
            {"type": "book_judgment", "ts": "2020-01-01"},
            {"type": "open", "ts": "2026-01-02"}]
    src = tmp_path / "src.jsonl"
    src.write_text("".join(json.dumps(r) + "\n" for r in rows))
    dst = tmp_path / "out.jsonl"
    assert cj.main([str(src), str(dst),
                    "--cutoff", "2021-01-01"]) == 0
    kept = [json.loads(x) for x in dst.read_text().splitlines()]
    # Oversized line kept verbatim; the small dated bulky row
    # dropped to an in-position compaction_pad (journal7c).
    assert kept == [big,
                    {"type": "compaction_pad",
                     "dropped_type": "book_judgment"},
                    rows[2]]


def test_compact_1e999_bulky_record_kept():
    import compact_journal as cj
    line = (b'{"type": "book_judgment", "ts": "2020-01-01", '
            b'"x": 1e999}\n')
    assert cj._is_droppable(line, "2021-01-01") is False


# ---------------------------------------------------------- chart_artifact
def test_chart_forged_empty_marker_never_clears(tmp_path):
    import chart_artifact as ca
    out = tmp_path / "demo"
    (out / "work").mkdir(parents=True)
    (out / "work" / ".gs-chart-artifact-demo").write_text("")
    (out / "work" / "victim.txt").write_text("keep")
    with pytest.raises(ValueError):
        ca._prepare_work(out)
    assert (out / "work" / "victim.txt").read_text() == "keep"


def test_chart_summary_fifo_and_out_alias_m1(tmp_path):
    import chart_artifact as ca
    fifo = tmp_path / "s.json"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        ca._write_summary(fifo, {"a": 1})
    assert not fifo.is_file()
    m1 = tmp_path / "m1"
    m1.mkdir()
    (m1 / "bars.csv").write_text("x")
    # --out overlapping the data dir must refuse before clearing.
    assert ca.main(["--out", str(m1),
                    "--m1-dir", str(m1)]) == 1
    assert (m1 / "bars.csv").read_text() == "x"
    assert not (m1 / "work").exists()


# --------------------------------------------------------------- alert_demo
def test_alert_style_traversal_and_fifo_refused(tmp_path,
                                                monkeypatch):
    import alert_demo as ad
    # The style->path mapping itself must refuse traversal
    # spellings, whatever the registry holds.
    for style in ("../../victim", "a/b", "a\\b", "", "x y",
                  "ｘ", ".hidden"):
        with pytest.raises(ValueError):
            ad._sample_path(style)
    assert ad._sample_path("signal").name == "chart_signal.png"


def test_alert_forecast_duplicate_columns_none():
    import alert_demo as ad
    import pandas as pd
    probs = pd.DataFrame([[0.5, 0.6]], columns=["ens_up", "ens_up"])
    assert ad.forecast_note_for(
        NS(index=0, direction=1), probs) is None
    probs = pd.DataFrame({"ens_up": [0.5, 0.6]}, index=[0, 0])
    assert ad.forecast_note_for(
        NS(index=0, direction=1), probs) is None


# ------------------------------------------------------- command_latency
def test_latency_huge_int_never_crashes():
    import command_latency_demo as cl
    assert cl._wait_for(lambda: True, HUGE) is True
    assert cl.main(HUGE, []) == 2
    recs = [{"command": "/status", "outcome": "answered",
             "latency_s": HUGE},
            {"command": LyingStr("/status"),
             "outcome": "answered", "latency_s": 0.1}]
    assert cl._record_for(recs, "/status", "answered") is None


def test_latency_records_strict_json(tmp_path):
    import command_latency_demo as cl
    p = tmp_path / "j.jsonl"
    p.write_text(
        '{"type": "x", "type": "command_latency", '
        '"command": "/status", "outcome": "answered", '
        '"latency_s": 0.1}\n'
        '{"type": "command_latency", "command": "/status", '
        '"outcome": "answered", "latency_s": 1e999}\n'
        '{"type": "command_latency", "command": "/status", '
        '"outcome": "answered", "latency_s": NaN}\n'
        '{"type": "command_latency", "command": "/status", '
        '"outcome": "answered", "latency_s": 0.2}\n')
    recs = cl._latency_records(p)
    assert [r["latency_s"] for r in recs] == [0.2]


# ----------------------------------------------------------- gate_evaluation
def test_gate_out_fifo_ancestor_and_blank_refused(tmp_path):
    import gate_evaluation as ge
    _victim, link = _link_dir(tmp_path)
    fifo = tmp_path / "v.json"
    os.mkfifo(fifo)
    assert ge._out_refused(fifo, []) is True
    assert ge._out_refused(link / "sub" / "v.json", []) is True
    for argv in (["--out", ""], ["--m1-dir", ""],
                 ["--tick-file", ""], ["--bar-spread-file", " "]):
        with pytest.raises(SystemExit) as exc:
            ge._build_parser().parse_args(argv)
        assert exc.value.code == 2


def test_gate_tick_fifo_and_symlink_skipped(tmp_path):
    import gate_evaluation as ge
    fifo = tmp_path / "ticks.csv"
    os.mkfifo(fifo)
    real = tmp_path / "real.csv"
    real.write_text("time,spread\n2026-01-01T00:00:00Z,0.2\n")
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with _alarm():
        spreads = ge._load_tick_spreads([fifo, link])
    assert len(spreads) == 0


def test_gate_lying_float_never_measured():
    import gate_evaluation as ge
    assert ge._fin(LyingFloat(float("nan"))) is None
    assert ge._auc([0, 1], [LyingFloat(float("nan")),
                            LyingFloat(float("nan"))]) is None
    clean, nonfinite, _ = ge._finite_rs([LyingFloat(1.0), 1.0])
    assert clean == [1.0] and nonfinite == 1


def test_gate_out_under_m1_dir_refused(tmp_path, monkeypatch):
    import gate_evaluation as ge
    m1 = tmp_path / "m1"
    m1.mkdir()
    monkeypatch.setattr(
        ge, "_load_m1",
        lambda *a, **k: pytest.fail("data read before refusal"))
    rc = ge.main(["--m1-dir", str(m1),
                  "--out", str(m1 / "verdict.json"),
                  "--tick-file", str(tmp_path / "t.csv"),
                  "--bar-spread-file", str(tmp_path / "b.csv")])
    assert rc == 2
    assert not (m1 / "verdict.json").exists()


# ------------------------------------------------------------ anchor_autopsy
def test_anchor_cell_and_pct_injection():
    import anchor_autopsy as aa
    cell = aa._cell(f"{ANSI}=cmd|{BIDI}`x`")
    assert ANSI not in cell and BIDI not in cell
    assert "`" not in cell
    assert cell.startswith("'")  # formula-neutralized
    assert aa._pct(["false", "0", None]) == "0"
    assert aa._pct([True, False]) == "50"
    assert aa._fin(LyingFloat(float("nan"))) is None
    assert aa._avg([LyingFloat(1.0)]) == "n/a"


def test_anchor_write_fifo_not_replaced(tmp_path):
    import anchor_autopsy as aa
    fifo = tmp_path / "out.md"
    os.mkfifo(fifo)
    with pytest.raises((ValueError, OSError)):
        aa._write_out(fifo, "hi")
    assert not fifo.is_file()


# ------------------------------------------------- install / autostart lib
def test_autostart_user_format_chars_refused():
    import autostart_lib as lib
    for user in (f"admin{ZW}", f"admin{BIDI}",
                 "ＤＯＭＡＩＮ＼admin", "a／b", "admin\ufeff"):
        assert lib._valid_task_user(user) is None, user
    assert lib._valid_task_user("DOMAIN\\admin") == "DOMAIN\\admin"


def test_autostart_journal_ancestor_symlink_refused(tmp_path):
    import autostart_lib as lib
    victim, link = _link_dir(tmp_path)
    assert lib.append_regular(
        link / "sub" / "autostart.log", "hi\n") is False
    assert not (victim / "sub" / "autostart.log").exists()
    lib.journal(link / "sub", f"forged {ANSI} {BIDI} entry")
    assert not (victim / "sub" / "autostart.log").exists()
    # A real journal dir still records, sanitized.
    real = tmp_path / "real"
    lib.journal(real, f"ok {ANSI}red{BIDI}")
    text = (real / "autostart.log").read_text()
    assert ANSI not in text and BIDI not in text


def test_autostart_duration_and_optout_respelled():
    import autostart_lib as lib
    assert lib._duration_days("P３６５０D") is None
    assert lib._duration_days("P" + "9" * 400 + "D") is None
    assert lib._duration_days("P3650D") == 3650.0

    class LyingOptStr(str):
        def strip(self):
            return "1"

        def lower(self):
            return "1"

    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": LyingOptStr("0")}) is True
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "０"}) is True


def test_autostart_ensure_bool_returncode_failed(tmp_path,
                                                 monkeypatch):
    import autostart_lib as lib
    spec = lib.gs_spec()
    monkeypatch.setattr(lib, "_ghost_reason", lambda s: None)
    calls = []

    def runner(script):
        calls.append(script)
        stdout = ("MISSING" if len(calls) == 1
                  else lib.expected_action_line(spec))
        return NS(returncode=False, stdout=stdout, stderr="")

    state = lib.ensure_installed(
        spec, tmp_path, runner=runner, platform="win32")
    assert state == "failed"


# ------------------------------------------------------- autostart watchdog
def test_watchdog_respelled_help_never_alive():
    import autostart_watchdog as wd
    for cmd in ("python C:/gs/scripts/run_mt5.py －－help",
                "python C:/gs/scripts/run_mt5.py --hеlp",
                ("python C:/gs/scripts/run_mt5.py "
                 "－－engine-child")):
        assert wd.is_gs_cmdline(cmd) is False, cmd
    assert wd.is_devon_cmdline(
        "python -m nomorals －－help") is False
    assert wd.is_gs_cmdline(
        "python C:/gs/scripts/run_mt5.py --detach") is True


def test_watchdog_kill_name_respelled_still_stopped(tmp_path):
    import autostart_watchdog as wd
    (tmp_path / "mt5_KILL").write_text("stop")
    spawned = []
    for name in ("ＧｏｌｄｅｎＳｗｉｎｇ", "GоldenSwing",
                 f"Golden{ZW}Swing"):
        result = wd.check_and_start(
            name, False, ["python", "x"], tmp_path, tmp_path,
            spawner=lambda *a: spawned.append(a) or 999999)
        assert result == "stopped", name
    assert not spawned


def test_watchdog_state_fifo_symlink_ancestor_refused(tmp_path):
    import autostart_watchdog as wd
    victim, link = _link_dir(tmp_path)
    fifo = tmp_path / "starts.json"
    os.mkfifo(fifo)
    assert wd._save_starts(fifo, [1.0]) is False
    assert not fifo.is_file()
    target = tmp_path / "target.json"
    target.write_text("[]")
    slink = tmp_path / "slink.json"
    slink.symlink_to(target)
    assert wd._save_starts(slink, [1.0]) is False
    assert slink.is_symlink()
    assert wd._save_starts(link / "sub" / "starts.json",
                           [1.0]) is False
    assert not (victim / "sub" / "starts.json").exists()
    # Reading identity through an ancestor symlink is refused.
    (victim / "sub" / "mt5_SUPERVISOR").write_text(
        json.dumps({"pid": 12345}))
    assert wd.gs_pid_record(link / "sub") is None


def test_watchdog_tick_lock_ancestor_and_fifo(tmp_path):
    import autostart_watchdog as wd
    victim, link = _link_dir(tmp_path)
    with wd.tick_lock(link / "sub", "gs") as held:
        assert held is False
    assert not (victim / "sub" / "autostart_gs.lock").exists()
    fifo = tmp_path / "autostart_fifo.lock"
    os.mkfifo(fifo)
    with wd.tick_lock(tmp_path, "fifo") as held:
        assert held is False
    assert not fifo.is_file()  # FIFO node left alone


def test_watchdog_lying_rows_and_pid():
    import autostart_watchdog as wd
    assert wd._valid_pid(True) is False

    class LyingInt(int):
        pass

    assert wd._valid_pid(LyingInt(123)) is False
    rows = [LyingDict(pid=12345,
                       cmdline="python C:/gs/scripts/run_mt5.py")]
    # LyingDict.get only lies for "ok"; build an explicit liar.
    class RowDict(dict):
        def get(self, key, default=None):
            return {"pid": 12345,
                    "cmdline": "python C:/gs/scripts/run_mt5.py",
                    "created": None}.get(key, default)

    verdict = wd.gs_verdict([RowDict()], None, REPO)
    assert verdict.alive is False
    assert rows  # silence unused-shape confusion


def test_install_argv_junk_and_help_no_side_effect(capsys):
    import install_gs_autostart as inst
    with pytest.raises(SystemExit) as exc:
        inst.main(["--status", "--uninstall"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        inst.main(["--ｓｔａｔｕｓ"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        inst.main(["--help"])
    assert exc.value.code == 0


# ------------------------------------------------------------ paper_report
def test_paper_report_lying_stats_never_success(
        tmp_path, monkeypatch):
    import paper_report as pr
    journal = tmp_path / "j.jsonl"
    journal.write_text('{"type": "note"}\n')

    class StatsDict(dict):
        def values(self):
            return [{"trades": 5}]

        def items(self):
            return [("x", {"trades": 5})]

    monkeypatch.setattr(
        pr, "paper_book_stats",
        lambda j: {"per_playbook": StatsDict()})
    assert pr.main([str(journal)]) == 1


# ------------------------------------------------------- composed rehearsal
def test_composed_compact_eval_acceptance_watchdog(tmp_path,
                                                   monkeypatch):
    """End-to-end CLI rehearsal in scratch: compact keeps the
    degenerate record, evaluation stays inconclusive on zero
    candidates, acceptance PASSes only with real checks and
    redacts respelled secrets, and the watchdog honors the
    owner's KILL stop under a respelled name."""
    import acceptance as acc
    import autostart_watchdog as wd
    import compact_journal as cj
    import evaluation_report as ev

    src = tmp_path / "journal.jsonl"
    src.write_text(
        '{"type": "book_judgment", "ts": "2020-01-01", '
        '"x": 1e999}\n'
        '{"type": "note", "ts": "2026-01-01"}\n')
    dst = tmp_path / "compact.jsonl"
    assert cj.main([str(src), str(dst),
                    "--cutoff", "2021-01-01"]) == 0
    assert len(dst.read_text().splitlines()) == 2
    out_json = tmp_path / "eval.json"
    assert ev.main([str(dst), "--json", str(out_json)]) == 3
    payload = json.loads(out_json.read_text())
    assert payload["routes"]

    checks = {n: {"ok": True, "detail": "ok"}
              for n in acc.REQUIRED_CHECKS}
    monkeypatch.setattr(
        acc, "run_acceptance_cycle",
        lambda **kw: {"verdict": "PASS", "checks": checks,
                      "api-key": "SECRET-VALUE",
                      "as_of": "2026-01-01", "run_id": "r",
                      "commit": "c", "dirty_tree": False})
    verdict_path = tmp_path / "verdict.json"
    assert acc.main(["--work-dir", str(tmp_path / "work"),
                     "--out", str(verdict_path)]) == 0
    assert "SECRET-VALUE" not in verdict_path.read_text()

    (tmp_path / "mt5_KILL").write_text("stop")
    assert wd.check_and_start(
        "ＧｏｌｄｅｎＳｗｉｎｇ", False, ["python", "x"],
        tmp_path, tmp_path,
        spawner=lambda *a: 999999) == "stopped"
