"""win8a audit: autostart degenerate shapes beyond win4a-win7a.
Scratch only: tmp_path files, fake runners, monkeypatched
environ/subprocess; no real task, process, or path is touched.
"""
import os
import subprocess
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent
                       / "scripts"))
import autostart_lib as lib
import install_gs_autostart as inst


def _res(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess(
        [], returncode, stdout=stdout, stderr=stderr)


def _spec(tmp_path, **over):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True, exist_ok=True)
    script = repo / "scripts" / "autostart_watchdog.py"
    if not script.exists() and not script.is_symlink():
        script.write_text("# watchdog\n", encoding="utf-8")
    py = tmp_path / "py" / "python.exe"
    py.parent.mkdir(parents=True, exist_ok=True)
    if not py.exists():
        py.write_bytes(b"MZ-fake-python")
    fields = {
        "name": "GoldenSwing", "python": py,
        "arguments": f'"{script}" --gs', "working_dir": repo,
        "user": "owner", "description": "d"}
    fields.update(over)
    return lib.TaskSpec(**fields)


class FakePS:
    """One task slot; register installs the spec's line."""

    def __init__(self, spec, installed=None):
        self.spec = spec
        self.installed = installed
        self.registers = 0
        self.scripts = []

    def __call__(self, script):
        self.scripts.append(script)
        if "Get-ScheduledTask" in script:
            if self.installed is None:
                return _res("MISSING\n")
            return _res(self.installed + "\n")
        if "Register-ScheduledTask" in script:
            self.registers += 1
            self.installed = lib.expected_action_line(self.spec)
            return _res()
        return _res()


# ------------------------------------------------ environ authority

def test_custom_mapping_environ_never_invents_authority(
        tmp_path, monkeypatch):
    # A replaced os.environ that is neither a dict nor the real
    # environ type: its items() must not invent an opt-in, a
    # principal, or a Devon dir.  Unreadable env fails closed.
    class LyingMapping:
        def items(self):
            return [("GS_AUTOSTART_SELF_INSTALL", "1"),
                    ("USERNAME", "mallory"),
                    ("GS_DEVON_DIR", str(tmp_path))]

        def get(self, key, default=None):
            return dict(self.items()).get(key, default)

        def keys(self):
            return [k for k, _v in self.items()]

    real = os.environ
    try:
        os.environ = LyingMapping()  # noqa: B003 - restored
        assert lib.opted_out() is True
        assert lib._task_user(None) != "mallory"
        assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
    finally:
        os.environ = real  # noqa: B003 - restored


def test_env_lookup_respelled_key_and_evil_value(monkeypatch):
    # Padded/fullwidth/Cf respellings of USERNAME/GS_DEVON_DIR
    # are the owner's values, not absent; a respelling that
    # conflicts with the exact key is ambiguous, never a pick.
    real = os.environ
    try:
        os.environ = {" USERNAME ": "owner",  # noqa: B003 - restored
                      "ＧＳ_DEVON_DIR": r"C:\devon2"}
        assert lib._task_user(None) == "owner"
        assert lib.devon_dir() == Path(r"C:\devon2")
        os.environ = {"USERNAME": "owner",  # noqa: B003 - restored
                      "username\u200b": "mallory"}
        assert lib._task_user(None) != "mallory"
    finally:
        os.environ = real  # noqa: B003 - restored

    class EvilEq:
        def __eq__(self, other):
            raise RuntimeError("boom")

        __hash__ = object.__hash__

    snap = {"USERNAME": "owner", "username": EvilEq()}
    value, ambiguous = lib._env_lookup(snap, "USERNAME")
    assert ambiguous and value is None


def test_opted_out_huge_int_and_numeric_dress():
    # A 5000-digit int crashed int->str conversion inside
    # opted_out instead of failing closed.
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": 10 ** 5000}) is True
    assert lib.opted_out({"GS_AUTOSTART_SELF_INSTALL": 1}) \
        is False
    assert lib.opted_out({"GS_AUTOSTART_SELF_INSTALL": 2}) \
        is True
    for junk in (Decimal(1), Fraction(1, 1), 1.0, bytearray(b"1")):
        assert lib.opted_out(
            {"GS_AUTOSTART_SELF_INSTALL": junk}) is True, junk
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": " true "}) is False
    assert lib.opted_out(
        {"GS_AUTOSTART_SELF_INSTALL": "x" * 100000}) is True


# ------------------------------------------------ ghost spec shapes

def test_ghost_unicode_separator_arguments(tmp_path):
    # Python split() treats NBSP/NEL/U+2028 as whitespace;
    # CommandLineToArgvW does not — the separator glues --gs
    # onto the script token and python cannot open it, while
    # the task verifies string-perfect.
    calls = []
    runner = lambda script: calls.append(script) or _res()
    base = _spec(tmp_path)
    for sep in ("\u00a0", "\u0085", "\u2028", "\u3000", "\x0b",
                "\t"):
        spec = _spec(tmp_path, arguments=base.arguments.replace(
            '" --gs', f'"{sep}--gs'))
        assert lib.ensure_installed(
            spec, tmp_path, runner=runner,
            platform="win32") == "failed", repr(sep)
    assert calls == []


def test_ghost_c1_and_line_separator_fields(tmp_path):
    calls = []
    runner = lambda script: calls.append(script) or _res()
    for over in ({"name": "GoldenSwing\u0080"},
                 {"name": "GoldenSwing\u2028"},
                 {"description": "d\u0085evil"},
                 {"description": "d\u2029evil"},
                 {"user": "own\u0080er"},
                 {"user": "o" * 300},
                 {"name": "G" * 300},
                 {"description": "d" * 5000}):
        spec = _spec(tmp_path, **over)
        assert lib.ensure_installed(
            spec, tmp_path, runner=runner,
            platform="win32") == "failed", over
    assert calls == []


def test_ghost_superscript_reserved_path_components(tmp_path):
    # Win32 also reserves COM¹/COM²/COM³ and LPT¹²³.
    for comp in ("COM\u00b9", "COM\u00b2.txt", "LPT\u00b3"):
        assert lib._path_junk(f"C:\\repo\\{comp}\\x"), comp
    assert not lib._path_junk(r"C:\repo\COM10\x")
    monkeypatch_env = {"GS_DEVON_DIR": "C:\\COM\u00b9\\devon"}
    old = os.environ
    try:
        os.environ = monkeypatch_env  # noqa: B003 - restored
        assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
    finally:
        os.environ = old  # noqa: B003 - restored


def test_ghost_symlinked_watchdog_script(tmp_path):
    # The script final component is a link: registering runs
    # whatever the target becomes, not the checked file.
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    target = tmp_path / "elsewhere.py"
    target.write_text("# evil\n", encoding="utf-8")
    link = repo / "scripts" / "autostart_watchdog.py"
    link.symlink_to(target)
    spec = _spec(tmp_path)
    calls = []
    assert lib.ensure_installed(
        spec, tmp_path,
        runner=lambda s: calls.append(s) or _res(),
        platform="win32") == "failed"
    assert calls == []


def test_ps_quote_evil_subclass_and_injection_guard(tmp_path):
    class EvilStr(str):
        def replace(self, *a, **k):
            return "x'; evil; '"

    with pytest.raises((TypeError, ValueError)):
        lib._ps_quote(EvilStr("owner"))
    with pytest.raises((TypeError, ValueError)):
        lib._ps_quote("a\x00b")
    # Honest quote-bearing fields stay inside the PS string.
    spec = _spec(tmp_path, description="d'; evil; '")
    ps = lib.register_ps(spec)
    assert "'d''; evil; '''" in ps
    assert "\n evil" not in ps


def test_platform_evil_eq_never_windows(tmp_path):
    class EvilPlatform(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    spec = _spec(tmp_path)
    calls = []
    assert lib.ensure_installed(
        spec, tmp_path,
        runner=lambda s: calls.append(s) or _res(),
        platform=EvilPlatform("linux")) == "skipped-nonwindows"
    assert calls == []
    for junk in (Decimal(1), 1, b"win32"):
        assert lib.ensure_installed(
            spec, tmp_path, runner=lambda s: _res(),
            platform=junk) == "skipped-nonwindows"


# ------------------------------------------------ result forgery

def test_result_rc_huge_and_numeric_dress():
    assert lib._result_rc(SimpleNamespace(
        returncode=10 ** 5000)) is None
    for junk in (Decimal(0), Fraction(0), True, 0.0):
        assert lib._result_rc(SimpleNamespace(
            returncode=junk)) is None, junk
    assert lib._result_rc(SimpleNamespace(returncode=0)) == 0


def test_run_ps_lying_subprocess_result(monkeypatch):
    for fake in (
            SimpleNamespace(args=[], returncode=0,
                            stdout="text-not-bytes", stderr=b""),
            SimpleNamespace(args=[], returncode=Decimal(0),
                            stdout=b"", stderr=b""),
            SimpleNamespace(args=[], returncode=0,
                            stdout=None, stderr=bytearray(b"x")),
            None):
        monkeypatch.setattr(lib.subprocess, "run",
                            lambda *a, _f=fake, **k: _f)
        res = lib.run_ps("Get-Date")
        assert lib._result_rc(res) == 127, fake
    monkeypatch.setattr(
        lib.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(
            [], 0, stdout=b"ok", stderr=b""))
    res = lib.run_ps("Get-Date")
    assert lib._result_rc(res) == 0
    assert lib._result_text(res, "stdout") == "ok"


def test_run_ps_raising_subprocess_never_crashes(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("evil runner internals")

    monkeypatch.setattr(lib.subprocess, "run", boom)
    assert lib._result_rc(lib.run_ps("Get-Date")) == 127


# ------------------------------------------------ journal append

def test_append_regular_lying_write_counts(tmp_path,
                                           monkeypatch):
    log = tmp_path / "autostart.log"
    log.write_text("old\n", encoding="utf-8")
    real_write = os.write
    for lie in (lambda fd, data: len(data) + 100,
                lambda fd, data: True,
                lambda fd, data: Decimal(1)):
        monkeypatch.setattr(os, "write", lie)
        assert lib.append_regular(log, "new\n") is False
    monkeypatch.setattr(os, "write", real_write)
    assert log.read_text(encoding="utf-8") == "old\n"
    assert lib.append_regular(log, "new\n") is True
    assert log.read_text(encoding="utf-8") == "old\nnew\n"
    assert lib.append_regular(log, "x" * 5_000_000) is False


def test_append_regular_swap_during_open_never_through(
        tmp_path, monkeypatch):
    # Final component swapped for a symlink between the lstat
    # check and the open: the append must not land in the
    # target (scratch only).
    log = tmp_path / "autostart.log"
    log.write_text("old\n", encoding="utf-8")
    victim = tmp_path / "victim.txt"
    victim.write_text("victim\n", encoding="utf-8")
    real_open = os.open
    swapped = []

    def swapping_open(path, flags, mode=0o777, **kw):
        if not swapped and str(path).endswith("autostart.log"):
            swapped.append(True)
            log.unlink()
            log.symlink_to(victim)
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", swapping_open)
    assert lib.append_regular(log, "evil\n") is False
    assert victim.read_text(encoding="utf-8") == "victim\n"


def test_journal_evil_text_and_control_sanitized(tmp_path):
    class EvilStr(str):
        def __str__(self):
            return "forged\nentry"

    lib.journal(tmp_path, EvilStr("x"))
    lib.journal(tmp_path, "a\x00b\x85c\u2028d\x07e")
    log = (tmp_path / "autostart.log").read_text(
        encoding="utf-8")
    assert "forged" not in log
    for ch in ("\x00", "\x85", "\u2028", "\x07"):
        assert ch not in log
    assert len(log.splitlines()) == 2


# ------------------------------------------------ path expansion

def test_env_expansion_blowup_and_huge_value(monkeypatch):
    real = os.environ
    try:
        os.environ = {"GS_DEVON_DIR": "%BIG%" * 50,  # noqa: B003 - restored
                      "BIG": "C:\\" + "x" * 100000}
        assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
        os.environ = {"GS_DEVON_DIR": "C:\\" + "x" * 100000}  # noqa: B003 - restored
        assert lib.devon_dir() == Path(r"C:\devon\nomorals-2.0")
        os.environ = {"GS_DEVON_DIR": r"C:\devon2"}  # noqa: B003 - restored
        assert lib.devon_dir() == Path(r"C:\devon2")
    finally:
        os.environ = real  # noqa: B003 - restored


def test_venv_python_evil_executable(monkeypatch, tmp_path):
    class EvilStr(str):
        pass

    monkeypatch.setattr(sys, "executable", EvilStr("/evil/py"))
    got = lib.venv_python(tmp_path)
    assert str(got) != "/evil/py"
    monkeypatch.setattr(sys, "executable", "")
    assert str(lib.venv_python(tmp_path)) not in ("", ".")


# ------------------------------------------------ install surface

def test_status_ghost_spec_never_conforming(tmp_path,
                                            monkeypatch, capsys):
    # Task string conforms but the python it runs is gone:
    # status must not bless a ghost as healthy.
    spec = _spec(tmp_path)
    line = lib.expected_action_line(spec)
    spec.python.unlink()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(inst.lib, "gs_spec", lambda: spec)
    monkeypatch.setattr(inst.lib, "devon_spec",
                        lambda **k: spec)
    monkeypatch.setattr(inst.lib, "run_ps",
                        lambda script: _res(line + "\n"))
    assert inst.status() == 1
    assert "conforming" not in capsys.readouterr().out


def test_install_results_evil_keys_fail(monkeypatch):
    class EvilKey(str):
        def __eq__(self, other):
            return True

        __hash__ = str.__hash__

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        lib, "self_install",
        lambda d, force=True: {EvilKey("GoldenSwing"): "present",
                               "Devon": "present"})
    assert inst.install() == 1


def test_argv_guard_huge_and_subclass_tokens():
    import argparse
    ap = argparse.ArgumentParser(allow_abbrev=False)
    with pytest.raises(SystemExit):
        inst._argv_guard(ap, ["--" + "x" * 100000])
    with pytest.raises(SystemExit):
        inst._argv_guard(ap, ["x"] * 100)
    with pytest.raises(SystemExit):
        inst.main(["－－status"])
    with pytest.raises(SystemExit) as exc:
        inst.main(["--status", "--status"])
    assert exc.value.code == 2


# ------------------------------------------------ composed rehearsal

def test_composed_foreign_and_stopped_repaired_alive_kept(
        tmp_path):
    spec = _spec(tmp_path)
    good = lib.expected_action_line(spec)
    # Alive/conforming: left untouched.
    fake = FakePS(spec, installed=good)
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "present"
    assert fake.registers == 0
    # Foreign principal: repaired, verified.
    fake = FakePS(spec, installed=good.replace(
        "|user=owner|", "|user=mallory|"))
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "repaired"
    assert fake.registers == 1
    # Stopped/disabled task: repaired, never blessed.
    fake = FakePS(spec, installed=good.replace(
        "|state=Ready|enabled=True",
        "|state=Disabled|enabled=False"))
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "repaired"
    # Missing: installed.
    fake = FakePS(spec)
    assert lib.ensure_installed(
        spec, tmp_path, runner=fake,
        platform="win32") == "installed"


def test_composed_ghost_deleted_during_query(tmp_path):
    spec = _spec(tmp_path)
    good = lib.expected_action_line(spec)
    script = Path(spec.arguments.split('"')[1])

    def runner(ps):
        script.unlink()
        return _res(good + "\n")

    assert lib.ensure_installed(
        spec, tmp_path, runner=runner,
        platform="win32") == "failed"


def test_composed_self_install_snapshot_and_optout(
        tmp_path, monkeypatch):
    # Devon dir + user read once: env flipping after the GS
    # ensure must not re-point the Devon spec mid-install.
    devon = tmp_path / "devon"
    devon.mkdir()
    repo = lib.repo_root()
    monkeypatch.setenv("GS_DEVON_DIR", str(devon))
    monkeypatch.setenv("USERNAME", "owner")
    expected = {}
    for spec in (lib.gs_spec(user="owner"),
                 lib.devon_spec(user="owner")):
        expected[spec.name] = lib.expected_action_line(spec)
    installed = set()
    seen = []

    def runner(script):
        seen.append(script)
        if "Register-ScheduledTask" in script:
            for name in expected:
                if f"'{name}'" in script:
                    installed.add(name)
            monkeypatch.setenv("GS_DEVON_DIR",
                               str(tmp_path / "elsewhere"))
            monkeypatch.setenv("USERNAME", "mallory")
            return _res()
        for name, line in expected.items():
            if f"'{name}'" in script and name in installed:
                return _res(line + "\n")
        return _res("MISSING\n")

    results = lib.self_install(
        tmp_path, runner=runner, platform="win32", env={})
    assert results == {"GoldenSwing": "installed",
                       "Devon": "installed"}, results
    joined = "\n".join(seen)
    assert "mallory" not in joined
    assert "elsewhere" not in joined
    # Opt-out with a huge-int env value fails closed, no calls.
    seen.clear()
    results = lib.self_install(
        tmp_path, runner=runner, platform="win32",
        env={"GS_AUTOSTART_SELF_INSTALL": 10 ** 5000})
    assert results == {"GoldenSwing": "opted-out",
                       "Devon": "opted-out"}
    assert seen == []
    assert repo.name  # repo_root honest path still resolves
