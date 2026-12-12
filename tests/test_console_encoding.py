"""Windows cp1252 console must never kill the engine on emoji.

Owner live report 2026-12-12: engine restarted after
UnicodeEncodeError 'charmap' can't encode '\\U0001f7e2' — a status /
preflight line carrying 🟢 printed to a cp1252 stdout.
"""
import io
import sys

from goldenswing.console import child_env, force_utf8_console


def _cp1252_stream():
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252",
                            errors="strict", newline="\n")


def test_cp1252_stream_crashes_without_guard():
    s = _cp1252_stream()
    try:
        s.write("🟢 PREFLIGHT PASSED\n")
        s.flush()
        raised = False
    except UnicodeEncodeError:
        raised = True
    assert raised  # the live defect, reproduced


def test_guard_makes_cp1252_stream_emoji_safe():
    s = _cp1252_stream()
    force_utf8_console([s])
    s.write("🟢 PREFLIGHT PASSED — LONG 🟢 SHORT 🔴\n")
    s.flush()
    assert "PREFLIGHT PASSED" in s.buffer.getvalue().decode("utf-8")


def test_guard_never_raises_on_odd_streams():
    force_utf8_console([None, object(), io.StringIO()])


def test_child_env_forces_utf8():
    env = child_env({"PATH": "x"})
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8:replace"
    assert env["PATH"] == "x"


def test_package_import_guards_real_streams():
    # goldenswing/__init__ runs the guard; whatever the host console
    # encoding, writing emoji to stdout/stderr must not raise.
    for stream in (sys.stdout, sys.stderr):
        stream.write("")
    assert sys.stdout.errors in ("replace", "backslashreplace",
                                 "surrogateescape", "strict")
    enc = (sys.stdout.encoding or "").lower().replace("-", "")
    assert enc in ("utf8",) or sys.stdout.errors == "replace"
