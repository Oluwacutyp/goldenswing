"""Windows-path audit: defects that only exist on the MT5 box.

Each test pins a Windows-shaped failure reproduced on base:
wmic UTF-16 output parsed as empty, unsigned NTSTATUS unnamed,
directory fsync raising after a successful snapshot replace,
os.replace onto a held-open destination, msvcrt blocking lock
raising after ~10s instead of queueing, signal.SIGKILL absent,
os.kill(pid, 0) as a liveness probe, cp1252 text IO.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import autostart_lib as lib
import autostart_watchdog as wd


def _load_run_mt5():
    path = ROOT / "scripts" / "run_mt5.py"
    spec = importlib.util.spec_from_file_location(
        "run_mt5_windows_lane", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_mt5_windows_lane"] = mod
    spec.loader.exec_module(mod)
    return mod


_CSV = ("Node,CommandLine,CreationDate,ProcessId,SessionId,"
        "ParentProcessId\r\n"
        "BOX,python.exe scripts/run_mt5.py,"
        "20261213010000.000000+000,4242,1,100\r\n")


def test_wmic_utf16_output_decodes_and_parses():
    mod = _load_run_mt5()
    raw = _CSV.encode("utf-16")  # wmic redirected shape (BOM)
    text = mod._decode_proc_output(raw)
    rows = mod._parse_wmic_csv_rows(text)
    assert [r.pid for r in rows] == [4242]
    # BOM-less UTF-16LE and ANSI-mangled shapes parse too.
    rows = mod._parse_wmic_csv_rows(
        mod._decode_proc_output(_CSV.encode("utf-16-le")))
    assert [r.pid for r in rows] == [4242]
    mangled = _CSV.encode("utf-16").decode("cp1252", "replace")
    assert [r.pid for r in mod._parse_wmic_csv_rows(mangled)] == [4242]


def test_decode_proc_output_ansi_and_utf8():
    mod = _load_run_mt5()
    assert mod._decode_proc_output("café".encode("cp1252")) == "café"
    assert mod._decode_proc_output("🟢 ok".encode()) == "🟢 ok"
    assert mod._decode_proc_output(b"") == ""


def test_describe_returncode_unsigned_ntstatus():
    mod = _load_run_mt5()
    assert "STATUS_ACCESS_VIOLATION" in mod._describe_returncode(
        3221225477)
    assert "STATUS_STACK_OVERFLOW" in mod._describe_returncode(
        3221225725)
    assert "STATUS_ACCESS_VIOLATION" in mod._describe_returncode(
        -1073741819)
    assert mod._describe_returncode(0).startswith("exit 0")
    assert mod._describe_returncode(None) == \
        "still running (no exit code)"


def test_snapshot_atomic_write_survives_windows_dir_fsync(
        tmp_path, monkeypatch):
    from goldenswing.engine import snapshot
    real_open = os.open

    def win_open(path, flags, *a, **k):
        if Path(path).is_dir():
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(snapshot.os, "open", win_open)
    p = tmp_path / "snap.json"
    snapshot.atomic_write(p, b"{}")  # raised after replace on base
    assert p.read_bytes() == b"{}"


def test_atomic_replace_rides_out_held_open_destination(
        tmp_path, monkeypatch):
    from goldenswing import state_io
    p = tmp_path / "risk.json"
    p.write_text("{}", encoding="utf-8")
    real_replace = os.replace
    calls = {"n": 0}

    def flaky(src, dst, **kw):
        # state_io.os IS the global os module: an unscoped patch
        # also counts (and refuses) a background thread's
        # unrelated replace under battery load — calls read 4.
        # Only this destination is held open.  battery77: the
        # POSIX publish is dir_fd-pinned (journal11c), so dst
        # may be p's basename inside the pinned parent —
        # identify it by (dir identity, basename), assertion
        # unchanged.
        dir_fd = kw.get("dst_dir_fd")
        if dir_fd is None:
            ours = os.fspath(dst) == os.fspath(p)
        else:
            parent = os.stat(p.parent)
            pinned = os.fstat(dir_fd)
            ours = os.fspath(dst) == p.name and (
                pinned.st_dev, pinned.st_ino) == (
                parent.st_dev, parent.st_ino)
        if not ours:
            return real_replace(src, dst, **kw)
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(32, "being used by another process")
        return real_replace(src, dst, **kw)

    monkeypatch.setattr(state_io.os, "replace", flaky)
    state_io.atomic_write_json(p, {"a": 1})
    assert calls["n"] == 3
    assert p.read_text(encoding="utf-8") == '{"a": 1}'


def test_replace_with_retry_still_raises_when_locked(
        tmp_path, monkeypatch):
    from goldenswing import state_io

    real_replace = os.replace
    target = tmp_path / "b"
    # win6c: replace_with_retry lstat-guards the source (a
    # FIFO/symlink/dir source must never become the state
    # file), so the source must be a real regular file —
    # a missing source now raises FileNotFoundError before
    # the retry loop, which is not the locked-destination
    # path this test pins.
    (tmp_path / "a").write_text("{}", encoding="utf-8")
    calls = {"n": 0}

    def locked(src, dst):
        # Scoped: the patch is global (see above); only this
        # destination is locked, other threads' replaces pass.
        if os.fspath(dst) != os.fspath(target):
            return real_replace(src, dst)
        calls["n"] += 1
        raise PermissionError(32, "locked")

    monkeypatch.setattr(state_io.os, "replace", locked)
    try:
        state_io.replace_with_retry(
            tmp_path / "a", tmp_path / "b", attempts=2,
            _sleep=lambda s: None)
        raise AssertionError("must raise")
    except PermissionError:
        pass
    # Both attempts were spent against the locked destination
    # (retry, then raise loudly) and the source survives.
    assert calls["n"] == 2
    assert (tmp_path / "a").read_text(encoding="utf-8") == "{}"


def test_journal_blocking_lock_queues_past_msvcrt_limit(tmp_path):
    """Fake msvcrt: contested twice, then free. Blocking must
    queue (flock semantics), non-blocking reports False."""
    from goldenswing.live import journal_lock

    class FakeMsvcrt:
        LK_NBLCK = 2
        LK_UNLCK = 0

        def __init__(self, refusals):
            self.refusals = refusals
            self.calls = 0

        def locking(self, fd, mode, n):
            self.calls += 1
            if self.calls <= self.refusals:
                raise OSError(13, "Permission denied")

    with open(tmp_path / "x.lock", "a+",
              encoding="utf-8") as f:
        fake = FakeMsvcrt(refusals=2)
        assert journal_lock._lock_exclusive(
            f, True, _msvcrt=fake) is True
        assert fake.calls == 3
        fake = FakeMsvcrt(refusals=99)
        assert journal_lock._lock_exclusive(
            f, False, _msvcrt=fake) is False
        assert fake.calls == 1


def test_worker_die_path_has_no_sigkill():
    src = (ROOT / "goldenswing" / "execution"
           / "mt5_worker.py").read_text(encoding="utf-8")
    assert "signal.SIGKILL" not in src  # absent on Windows
    assert "os._exit(137)" in src


def test_pid_alive_degenerate_and_windows_probe(monkeypatch):
    calls = []
    assert wd.pid_alive(True, killer=lambda p, s: calls.append(p)) \
        is False
    assert wd.pid_alive("4242") is False
    assert wd.pid_alive(0) is False
    assert wd.pid_alive(-1) is False
    assert calls == []
    # On Windows the probe must never route through os.kill.
    monkeypatch.setattr(wd.os, "name", "nt")
    monkeypatch.setattr(wd, "_pid_alive_windows", lambda pid: True)
    assert wd.pid_alive(4242) is True


def test_run_ps_pins_utf8_and_decodes_bytes(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["kw"] = kw
        return subprocess.CompletedProcess(
            argv, 0, stdout="C:\\Users\\café\\goldenswing\n".encode(),
            stderr=b"")

    monkeypatch.setattr(lib.subprocess, "run", fake_run)
    res = lib.run_ps("Get-ScheduledTask")
    assert "OutputEncoding" in seen["argv"][-1]
    assert "text" not in seen["kw"]
    assert "café" in res.stdout


def test_no_encoding_less_text_io_in_package():
    """Every read_text/write_text/builtin-open text call in
    goldenswing/ names utf-8: locale cp1252 on the box must
    never decide how state/report bytes decode."""
    import ast
    offenders = []
    for p in sorted((ROOT / "goldenswing").rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) \
                else getattr(f, "id", "")
            if "encoding" in {k.arg for k in n.keywords}:
                continue
            if name in ("read_text", "write_text") \
                    and isinstance(f, ast.Attribute):
                offenders.append(f"{p.name}:{n.lineno} {name}")
            elif name == "open" and isinstance(f, ast.Name):
                mode = n.args[1].value if len(n.args) > 1 and \
                    isinstance(n.args[1], ast.Constant) else None
                if mode is None or (isinstance(mode, str)
                                    and "b" not in mode):
                    offenders.append(f"{p.name}:{n.lineno} open")
    assert offenders == []


def test_screenshot_provisioned_cache_windows_path(monkeypatch,
                                                   tmp_path):
    from goldenswing.charts import screenshot
    exe = (tmp_path / "ms-playwright" / "chromium-1"
           / "chrome-win" / "chrome.exe")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cands = screenshot._provisioned_candidates()
    assert str(exe) in cands
    # Non-latin-1 provenance degrades, never drops the stamp.
    # Fixture is a COMPLETE png (CRC-valid IHDR + IEND):
    # corrupt heads and truncated files are returned
    # untouched by design (web3 hardening).
    import struct
    import zlib
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    head = (screenshot.PNG_SIGNATURE
            + struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr
            + struct.pack(
                ">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF)
            + struct.pack(">I", 0) + b"IEND"
            + struct.pack(
                ">I", zlib.crc32(b"IEND") & 0xFFFFFFFF))
    png = screenshot.stamp_png_text(head, {"rung": "🟢"})
    assert b"rung" in png
