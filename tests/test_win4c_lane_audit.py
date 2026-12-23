"""Win4 slice C audit: package windows/encoding degenerates.

BOM-tolerant heartbeat/pidfile/marker/journal/state reads,
reserved-device / trailing-dot / ADS / drive-relative path
validation where the package creates files (fail-closed, never
a silent write to CON/NUL), atomic-write tmp cleanup +
temp/run_id name sanitization, surrogate-safe journal records.
All writes under tmp_path (scratch only).
"""
import ast
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOM = b"\xef\xbb\xbf"

DEGENERATE_NAMES = [
    "CON", "con.txt", "PRN", "AUX.md", "NUL", "nul.jsonl",
    "COM1", "com9.log", "LPT1", "LPT9.txt", "CONIN$", "CONOUT$",
    "journal.jsonl.", "journal.jsonl ", "journal .jsonl ",
    "j.jsonl:hidden", "j.jsonl:$DATA", 'quo"te.jsonl',
    "wild?.jsonl", "star*.jsonl", "pipe|.jsonl", "lt<.jsonl",
    "j\x00.jsonl", "j\x1f.jsonl", "a" * 300 + ".jsonl",
]


def test_state_io_refuses_windows_degenerate_paths(tmp_path):
    from goldenswing import state_io
    for name in DEGENERATE_NAMES:
        p = tmp_path / name
        with pytest.raises(ValueError):
            state_io.atomic_write_text(p, "{}")
        with pytest.raises(ValueError):
            state_io.append_jsonl(p, {"a": 1})
        assert name not in os.listdir(tmp_path), name
    # Reserved DIRECTORY component is a device too.
    with pytest.raises(ValueError):
        state_io.atomic_write_text(tmp_path / "CON" / "x.json", "{}")
    with pytest.raises(ValueError):
        state_io.atomic_write_text(tmp_path / "dir." / "x.json", "{}")
    assert not (tmp_path / "CON").exists()
    assert not (tmp_path / "dir.").exists()


def test_state_io_refuses_drive_relative_tilde_envvar(
        tmp_path, monkeypatch):
    from goldenswing import state_io
    monkeypatch.chdir(tmp_path)
    for raw in ("C:journal.jsonl", "c:rel/j.jsonl", "~/j.jsonl",
                "~\\j.jsonl", "%TEMP%/j.jsonl", "%USERPROFILE%\\j.jsonl",
                "", ".", "..", "data/"):
        with pytest.raises(ValueError):
            state_io.atomic_write_text(raw, "{}")
    assert list(tmp_path.iterdir()) == []


def test_validate_state_path_accepts_legit_windows_shapes():
    from goldenswing.state_io import validate_state_path
    for raw in (r"C:\data\j.jsonl", r"\\srv\share\j.jsonl",
                "data/console.json", "com10.json", "auxiliary.txt",
                "my journal (1).jsonl", "caf\u00e9.jsonl",
                "./rel/j.jsonl", "../up/j.jsonl", "a.b.c.json"):
        assert str(validate_state_path(raw))


def test_state_io_legit_paths_still_write(tmp_path):
    from goldenswing import state_io
    p = tmp_path / "my journal (1).jsonl"
    state_io.append_jsonl(p, {"a": 1})
    state_io.atomic_write_json(tmp_path / "console.json", {"b": 2})
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": 1}
    assert json.loads((tmp_path / "console.json").read_text(
        encoding="utf-8")) == {"b": 2}


def test_snapshot_atomic_write_validates_and_cleans_tmp(
        tmp_path, monkeypatch):
    from goldenswing.engine import snapshot
    with pytest.raises(ValueError):
        snapshot.atomic_write(tmp_path / "NUL.json", b"{}")
    assert not (tmp_path / "NUL.json").exists()
    p = tmp_path / "snap.json"
    p.write_bytes(b"old")
    monkeypatch.setattr(
        snapshot, "replace_with_retry",
        lambda *a, **k: (_ for _ in ()).throw(
            PermissionError(32, "locked")))
    with pytest.raises(PermissionError):
        snapshot.atomic_write(p, b"new")
    assert p.read_bytes() == b"old"
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_tmp_cleanup_and_long_name(tmp_path,
                                                monkeypatch):
    from goldenswing import state_io
    p = tmp_path / "risk.json"
    p.write_text("old", encoding="utf-8")
    monkeypatch.setattr(
        state_io, "replace_with_retry",
        lambda *a, **k: (_ for _ in ()).throw(
            PermissionError(32, "locked")))
    with pytest.raises(PermissionError):
        state_io.atomic_write_text(p, "new")
    assert p.read_text(encoding="utf-8") == "old"
    assert list(tmp_path.glob("*.tmp")) == []
    monkeypatch.undo()
    # A near-255-char name: the tmp prefix must not push the
    # temp name past the filesystem component limit.
    long_p = tmp_path / ("a" * 246 + ".json")
    state_io.atomic_write_text(long_p, "{}")
    assert long_p.read_text(encoding="utf-8") == "{}"
    assert list(tmp_path.glob("*.tmp")) == []


def test_surrogate_journal_record_round_trips(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    j = TradeJournal(tmp_path / "j.jsonl")
    rec = j.append({"type": "note", "text": "x \ud800 \U0001f7e2",
                    "k\ud800": "\udfff"})
    raw = (tmp_path / "j.jsonl").read_bytes()
    raw.decode("utf-8")  # strict: no surrogate bytes on disk
    for value in [rec["text"], *rec.keys()]:
        assert not any(0xD800 <= ord(c) <= 0xDFFF for c in value)
    records, bad = j.records_with_health()
    assert bad == 0 and len(records) == 1
    assert not any(0xD800 <= ord(c) <= 0xDFFF
                   for c in records[0]["text"])
    assert j.verify_chain() == (True, 0)
    # Read-back value re-encodes strict (Telegram/console safe).
    records[0]["text"].encode("utf-8")


def test_surrogate_state_text_and_json(tmp_path):
    from goldenswing import state_io
    p = tmp_path / "s.txt"
    state_io.atomic_write_text(p, "a \ud800 b")
    assert "\ud800" not in p.read_text(encoding="utf-8")
    q = tmp_path / "s.json"
    state_io.atomic_write_json(q, {"v": "\ud800"},
                               ensure_ascii=False)
    assert json.loads(q.read_text(encoding="utf-8"))["v"] \
        .encode("utf-8")


def test_journal_bom_first_record_survives(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    p = tmp_path / "j.jsonl"
    p.write_bytes(BOM + b'{"type":"note","text":"one"}\n'
                  b'{"type":"note","text":"two"}\n')
    j = TradeJournal(p)
    records, bad = j.records_with_health()
    assert [r["text"] for r in records] == ["one", "two"]
    assert bad == 0
    assert [r["text"] for r in j.tail_records(2)] == ["one", "two"]
    # Appending after a BOM head keeps the chain verifiable.
    j.append({"type": "note", "text": "three"})
    assert j.verify_chain() == (True, 0)


def test_trade_journal_and_det_journal_refuse_device(tmp_path):
    from goldenswing.execution.learning import TradeJournal
    with pytest.raises(ValueError):
        TradeJournal(tmp_path / "CON.jsonl")
    assert not (tmp_path / "CON.jsonl").exists()
    from goldenswing.engine.journal import DeterministicJournal, FencedAuthority
    auth = FencedAuthority(1, 1, "leader", 1, b"secret")
    with pytest.raises(ValueError):
        DeterministicJournal(str(tmp_path / "NUL"), auth)
    assert not (tmp_path / "NUL").exists()


def test_runner_config_refuses_degenerate_journal_path(tmp_path):
    from goldenswing.execution.mt5_runner import MT5RunnerConfig
    for name in ("CON.jsonl", "j.jsonl.", "j.jsonl:hidden"):
        with pytest.raises(ValueError):
            MT5RunnerConfig(journal_path=tmp_path / name)
    cfg = MT5RunnerConfig(journal_path=tmp_path / "ok.jsonl")
    assert cfg.journal_path.name == "ok.jsonl"


def test_watchdog_heartbeat_and_marker_bom(tmp_path):
    from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig
    hb = tmp_path / "hb"
    hb.write_bytes(BOM + datetime.now(timezone.utc)
                   .isoformat().encode())
    age = FeedWatchdog.heartbeat_age_s(hb)
    assert age is not None and age < 60
    outbox = tmp_path / "outbox.log"
    Path(str(outbox) + ".armed").write_bytes(
        BOM + b"2026-12-15T00:00:00+00:00")
    alerts = []
    wd = FeedWatchdog(WatchdogConfig(deadman_outbox=outbox),
                      on_alert=alerts.append)
    assert wd.check_previous_death() is True
    assert "2026-12-15" in alerts[0]
    assert "\ufeff" not in alerts[0]


def test_watchdog_beat_refuses_device_and_cleans_tmp(
        tmp_path, monkeypatch):
    from goldenswing.execution.watchdog import FeedWatchdog, WatchdogConfig
    wd = FeedWatchdog(WatchdogConfig(
        heartbeat_path=tmp_path / "CON"))
    wd.beat()  # never raises, never writes the device
    assert not (tmp_path / "CON").exists()
    assert list(tmp_path.iterdir()) == []
    wd2 = FeedWatchdog(WatchdogConfig(
        heartbeat_path=tmp_path / "hb.json"))
    wd2.beat()
    assert (tmp_path / "hb.json").exists()
    assert list(tmp_path.glob("*.tmp")) == []
    # Replace failure: tmp cleaned, loop unharmed.  The beat
    # replace is dir_fd-anchored (src+dst same opened dir) so
    # a swapped parent symlink cannot redirect the heartbeat.
    replace_calls = []

    def _replace(*a, **kw):
        replace_calls.append((a, kw))
        raise PermissionError(32, "x")

    monkeypatch.setattr(os, "replace", _replace)
    wd2.beat()
    assert replace_calls, "beat never reached os.replace"
    _args, _kw = replace_calls[0]
    assert isinstance(_kw.get("src_dir_fd"), int)
    assert _kw.get("dst_dir_fd") == _kw["src_dir_fd"]
    assert list(tmp_path.glob("*.tmp")) == []
    # Dead-man arm on a device outbox writes nothing.
    monkeypatch.undo()
    wd3 = FeedWatchdog(WatchdogConfig(
        deadman_outbox=tmp_path / "NUL"))
    wd3.arm_deadman()
    assert list(tmp_path.glob("NUL*")) == []


def test_snapshot_manifest_bom(tmp_path):
    from goldenswing.engine.snapshot import SnapshotStore
    store = SnapshotStore(tmp_path)
    store.write_manifest({"snapshots": [], "cold_ranges": []})
    raw = store.manifest_path.read_bytes()
    store.manifest_path.write_bytes(BOM + raw)
    assert store.read_manifest() == {"snapshots": [],
                                     "cold_ranges": []}


def test_mt5_runner_heartbeat_bom_and_surrogate_run_id(tmp_path):
    from goldenswing.execution.mt5_runner import MT5Runner
    runner = object.__new__(MT5Runner)
    runner.cfg = SimpleNamespace(
        journal_path=tmp_path / "mt5_journal.jsonl")
    hb = tmp_path / "mt5_HEARTBEAT"
    hb.write_bytes(BOM + json.dumps(
        {"pid": 1, "phase": "run", "last_beat_at": 1.0}).encode())
    data = runner._read_process_heartbeat()
    assert data is not None and data["phase"] == "run"
    # Write side: surrogate run_id/phase never crashes, no tmp left.
    runner._run_id = "r\ud800x"
    runner._tg_warmup_step = "step\ud800"
    runner._write_process_heartbeat()
    data = runner._read_process_heartbeat()
    assert data is not None and data["pid"] == os.getpid()
    assert list(tmp_path.glob("*.tmp")) == []
    # Recap marker BOM.
    runner.journal = SimpleNamespace(
        path=tmp_path / "mt5_journal.jsonl")
    (tmp_path / "recap_state.json").write_bytes(
        BOM + b'{"last_daily": "2026-12-14"}')
    assert runner._read_recap_marker() == {
        "last_daily": "2026-12-14"}


def test_source_snapshot_run_id_sanitized(tmp_path):
    from goldenswing.execution.source_snapshot import save_source_snapshot
    sub = tmp_path / "sub"
    snap = {"commit": "abc", "dirty_tree": True,
            "diff_hash": "h", "diff": "diff-body"}
    out = save_source_snapshot(snap, sub, "../../evil:CON ")
    assert out["json"].parent == sub
    assert out["json"].exists()
    assert out["diff"] is not None and out["diff"].exists()
    assert list(tmp_path.glob("evil*")) == []
    assert ":" not in out["json"].name
    out2 = save_source_snapshot(snap, sub, "r\ud800x")
    assert out2["json"].exists()
    out2["json"].name.encode("utf-8")


def test_no_encoding_less_text_io_extended_scan():
    """Extended scope: Path.open/io.open/os.fdopen text calls
    must name an encoding in goldenswing/ (the existing audit
    covers read_text/write_text/builtin open only).  Bare
    .encode()/.decode() default to utf-8, never the locale,
    so they are not part of this seam."""
    offenders = []
    for p in sorted((ROOT / "goldenswing").rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) \
                else getattr(f, "id", "")
            kw = {k.arg for k in n.keywords}
            if name in ("open", "fdopen") and "encoding" not in kw:
                # builtin open(path, mode); Path.open(mode);
                # os.fdopen(fd, mode); io.open(path, mode)
                if isinstance(f, ast.Name) or getattr(f.value, "id", "") in ("os", "io"):
                    mode = n.args[1] if len(n.args) > 1 else None
                else:
                    mode = n.args[0] if n.args else None
                for k in n.keywords:
                    if k.arg == "mode":
                        mode = k.value
                if isinstance(mode, ast.Constant) \
                        and isinstance(mode.value, str) \
                        and "b" not in mode.value:
                    # zipfile member open is binary by contract
                    if mode.value == "w" and isinstance(
                            f, ast.Attribute) \
                            and getattr(f.value, "id", "") == "zf":
                        continue
                    offenders.append(
                        f"{p.name}:{n.lineno} open {mode.value!r}")
    assert offenders == []


def test_console_guard_surrogate_and_preset_env():
    """Already-ok seam, pinned: cp1252 stream + emoji +
    lone surrogate never raises after the guard; child_env
    overrides a hostile preset instead of inheriting it."""
    import io

    from goldenswing.console import child_env, force_utf8_console
    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="cp1252",
                              errors="strict", newline="\n")
    force_utf8_console([stream])
    stream.write("\U0001f7e2 \ud800 end\n")
    stream.flush()
    assert stream.encoding.lower().replace("-", "") == "utf8"
    assert b"end" in buf.getvalue()
    env = child_env({"PYTHONUTF8": "0",
                     "PYTHONIOENCODING": "cp1252:strict"})
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8:replace"
