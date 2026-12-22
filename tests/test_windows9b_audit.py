"""Windows round9 slice B: state IO / locking / atomic replace /
pid liveness degenerate shapes (win9b).

Simulated Windows semantics on Linux: monkeypatched os.replace
refusing a read-only destination, fake ctypes kernel32, read-only
lock files, held-open quarantine unlink.
"""
from __future__ import annotations

import os
import stat
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "scripts"))

from goldenswing import state_io as s
from goldenswing.live import divergence_api as div
from goldenswing.live import journal_lock as jl

FAKE_SECRET = "sk-" + "live9b" * 4


# --- path aliasing -------------------------------------------------

def test_leading_backslash_root_relative_refused():
    # \data\state.json resolves against the CURRENT DRIVE on
    # Windows — a different file per drive, like C:foo.
    for raw in (r"\data\state.json", r"\state.json", "\\"):
        with pytest.raises(ValueError, match="root-relative|drive"):
            s.validate_state_path(raw)
    # Legitimate absolute shapes still pass.
    assert s.validate_state_path(r"C:\data\state.json")
    assert s.validate_state_path(r"\\srv\share\state.json")
    assert s.validate_state_path("/data/state.json")


def test_unc_share_root_is_not_an_owned_store_dir():
    with pytest.raises(ValueError):
        s.validate_state_dir(r"\\srv\share")
    assert s.validate_state_dir(r"\\srv\share\data")


def test_secret_shaped_content_not_echoed_in_errors():
    with pytest.raises(ValueError) as exc:
        s.validate_state_path(f"C:{FAKE_SECRET}.json")
    assert FAKE_SECRET not in str(exc.value)
    with pytest.raises(ValueError) as exc:
        s.loads_state_json(
            f'{{"{FAKE_SECRET}": 1, "{FAKE_SECRET}": 2}}')
    assert FAKE_SECRET not in str(exc.value)


# --- atomic replace / quarantine -----------------------------------

def test_replace_onto_readonly_dest_clears_bit_like_posix(
        tmp_path, monkeypatch):
    # POSIX replace overwrites a read-only dest (directory
    # permission governs); Windows refuses until the bit is
    # cleared.  Simulate Windows replace.
    dst = tmp_path / "state.json"
    dst.write_text("old")
    os.chmod(dst, 0o444)
    real_replace = os.replace

    def win_replace(src, dst_, **kw):
        # battery77: the POSIX publish is dir_fd-pinned
        # (journal11c), so dst_ may be a basename inside the
        # pinned parent — resolve it there, same Windows
        # refusal shape, assertion unchanged.
        if not os.stat(dst_, dir_fd=kw.get(
                "dst_dir_fd")).st_mode & stat.S_IWRITE:
            raise PermissionError(13, "Access is denied")
        return real_replace(src, dst_, **kw)

    monkeypatch.setattr(os, "replace", win_replace)
    monkeypatch.setattr(s.time, "sleep", lambda _x: None)
    s.atomic_write_text(dst, "new")
    assert dst.read_text() == "new"


def test_replace_readonly_symlink_target_not_chmodded(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("victim")
    os.chmod(victim, 0o444)
    link = tmp_path / "state.json"
    link.symlink_to(victim)
    s.atomic_write_text(link, "newstate")
    assert victim.read_text() == "victim"
    assert not os.stat(victim).st_mode & stat.S_IWRITE
    assert link.read_text() == "newstate"
    os.chmod(victim, 0o644)


def test_quarantine_held_open_original_returns_evidence(
        tmp_path, monkeypatch):
    # Windows: unlink of a held-open / read-only original fails
    # after the evidence hardlink landed.  Returning None left
    # the evidence unnamed and every retry minted another copy.
    p = tmp_path / "state.json"
    p.write_text("corrupt")
    monkeypatch.setattr(s.time, "sleep", lambda _x: None)

    def held_unlink(self, *a, **k):
        raise PermissionError("held open")

    monkeypatch.setattr(Path, "unlink", held_unlink)
    dest = s.quarantine(p)
    assert dest is not None
    assert dest.read_text() == "corrupt"
    assert p.read_text() == "corrupt"  # original untouched


def test_quarantine_readonly_original_unlinks(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    p.write_text("corrupt")
    os.chmod(p, 0o444)
    real_unlink = Path.unlink

    def win_unlink(self, *a, **k):
        if self == p and not os.stat(self).st_mode & stat.S_IWRITE:
            raise PermissionError("read-only")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", win_unlink)
    monkeypatch.setattr(s.time, "sleep", lambda _x: None)
    dest = s.quarantine(p)
    assert dest is not None and dest.read_text() == "corrupt"
    assert not p.exists()


# --- decode naming ---------------------------------------------------

def test_cp1252_state_error_names_path_not_content(tmp_path):
    p = tmp_path / "state.json"
    p.write_bytes(b'{"note": "caf\xe9"}')
    with pytest.raises(ValueError) as exc:
        s.read_state_text(p)
    assert "state.json" in str(exc.value)
    with pytest.raises(ValueError) as exc:
        s.loads_state_json(b'{"note": "caf\xe9"}')
    assert "state JSON" in str(exc.value)


def test_bom_crlf_journal_append_composed(tmp_path):
    p = tmp_path / "j.jsonl"
    p.write_bytes(b'\xef\xbb\xbf{"a": 1}\r\n')
    s.append_jsonl(p, {"b": 2})
    lines = p.read_bytes().decode("utf-8-sig").splitlines()
    assert [s.loads_state_json(x) for x in lines] == [
        {"a": 1}, {"b": 2}]


# --- locking ---------------------------------------------------------

def _win_readonly_open(monkeypatch):
    """Windows: opening a read-only-attribute file for write
    fails even for admins; Linux root bypasses the bit, so
    simulate the refusal at os.open."""
    real_open = os.open

    def win_open(path, flags, mode=0o777, **kw):
        if flags & os.O_ACCMODE != os.O_RDONLY:
            try:
                st = os.stat(path)
            except OSError:
                st = None
            if st is not None and stat.S_ISREG(st.st_mode) \
                    and not st.st_mode & stat.S_IWRITE:
                raise PermissionError(13, "read-only file")
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", win_open)


def test_journal_transaction_readonly_lock_file(tmp_path, monkeypatch):
    _win_readonly_open(monkeypatch)
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"seq": 1}\n')
    lock = tmp_path / "journal.jsonl.lock"
    lock.write_text("")
    os.chmod(lock, 0o444)
    try:
        with jl.journal_transaction(str(journal)) as held:
            assert held is True
    finally:
        os.chmod(lock, 0o644)


def test_divergence_readonly_lock_file(tmp_path, monkeypatch):
    _win_readonly_open(monkeypatch)
    lock = tmp_path / "claim.lock"
    lock.write_text("")
    os.chmod(lock, 0o444)
    try:
        fd = div._lock_file(str(lock), 0.0, "claim")
        try:
            assert div._try_lock(fd) in (True, False)
        finally:
            div._unlock(fd)
            os.close(fd)
    finally:
        os.chmod(lock, 0o644)


def test_unlock_closed_handle_never_masks(tmp_path):
    f = open(tmp_path / "x.lock", "a+")  # noqa: SIM115
    f.close()
    jl._unlock(f)  # must not raise; close releases the OS lock
    fd = os.open(tmp_path / "y.lock", os.O_CREAT | os.O_RDWR)
    os.close(fd)
    div._unlock(fd)


def test_repair_torn_tail_readonly_journal_names_path(tmp_path, monkeypatch):
    _win_readonly_open(monkeypatch)
    journal = tmp_path / "journal.jsonl"
    journal.write_bytes(b'{"seq": 1}\n{"seq": 2')
    os.chmod(journal, 0o444)
    try:
        with pytest.raises(OSError, match="journal.jsonl"):
            jl._repair_torn_tail(str(journal))
    finally:
        os.chmod(journal, 0o644)


# --- pid liveness ----------------------------------------------------

class _FakeFn:
    """ctypes function stand-in: accepts restype/argtypes."""

    def __init__(self, fn):
        self._fn = fn
        self.restype = None
        self.argtypes = None

    def __call__(self, *args):
        return self._fn(*args)


class _FakeKernel32:
    def __init__(self, wait_result):
        self.opened = []
        self.closed = []
        self.waited = []
        self.OpenProcess = _FakeFn(self._open)
        self.WaitForSingleObject = _FakeFn(
            lambda h, timeout: (self.waited.append((h, timeout)),
                                wait_result)[1])
        self.GetExitCodeProcess = _FakeFn(self._exit_code)
        self.CloseHandle = _FakeFn(
            lambda h: (self.closed.append(h), True)[1])

    def _open(self, access, inherit, pid):
        self.opened.append(pid)
        return 0x1_0000_0040  # handle past 32 bits

    @staticmethod
    def _exit_code(handle, code):
        code._obj.value = 259  # STILL_ACTIVE, even when exited
        return True


def _fake_ctypes(monkeypatch, kernel32):
    import ctypes as real_ctypes

    fake = types.SimpleNamespace(
        windll=types.SimpleNamespace(kernel32=kernel32),
        c_ulong=real_ctypes.c_ulong,
        c_void_p=real_ctypes.c_void_p,
        c_ulonglong=real_ctypes.c_ulonglong,
        byref=real_ctypes.byref,
    )
    monkeypatch.setitem(sys.modules, "ctypes", fake)
    return fake


def test_pid_alive_windows_handle_not_truncated(monkeypatch):
    import autostart_watchdog as aw

    kernel32 = _FakeKernel32(wait_result=0x102)  # WAIT_TIMEOUT
    _fake_ctypes(monkeypatch, kernel32)
    assert aw._pid_alive_windows(4242) is True
    # The full pointer-sized handle is waited on and closed —
    # a truncated handle could close/probe a different object.
    assert kernel32.waited == [(0x1_0000_0040, 0)]
    assert kernel32.closed == [0x1_0000_0040]
    assert kernel32.OpenProcess.restype is not None


def test_pid_alive_windows_exited_259_is_dead(monkeypatch):
    import autostart_watchdog as aw

    # Exited with code 259: GetExitCodeProcess says STILL_ACTIVE
    # forever; WaitForSingleObject tells the truth.
    kernel32 = _FakeKernel32(wait_result=0)  # WAIT_OBJECT_0
    _fake_ctypes(monkeypatch, kernel32)
    assert aw._pid_alive_windows(4242) is False
    assert kernel32.closed == [0x1_0000_0040]


def test_pid_alive_windows_degenerate_never_opens(monkeypatch):
    import autostart_watchdog as aw

    kernel32 = _FakeKernel32(wait_result=0x102)
    _fake_ctypes(monkeypatch, kernel32)
    for pid in (0, -1, True, "4242", 2 ** 31, 2 ** 64, None, 4.0):
        assert aw._pid_alive_windows(pid) is False
    assert kernel32.opened == []
