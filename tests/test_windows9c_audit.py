"""Windows round9 slice C: encoding/subprocess/paths/console/
screenshot degenerate shapes.

Each test pins a Windows-shaped failure reproduced on base
4d9dc96: encoding-less text IO remaining in scripts/ (cp1252
decides how UTF-8 journals/JSON decode on the MT5 box),
subprocess text=True without encoding, console guard holes
(strict utf-8 stream, raising iterator, case-duplicate env),
screenshot ladder crashes/misses (no HOME/USERPROFILE, glob
metachars in the cache path, quoted/%VAR% browser override,
upper-case headless-shell name).
"""
import ast
import importlib.util
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from goldenswing import console
from goldenswing.charts import screenshot


def _load_script(name):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(
        f"win9c_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"win9c_{name}"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------- AST sweep
def test_no_encoding_less_text_io_or_subprocess_text():
    """goldenswing/ was swept in a prior round; scripts/ was not:
    ~35 read_text/write_text/open sites + one text=True spawn
    let locale cp1252 decode UTF-8 journals/JSON (emoji/£ in a
    journal line crashes or mangles) and CRLF-translate writes."""
    offenders = []
    for root in ("goldenswing", "scripts"):
        for p in sorted((ROOT / root).rglob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                if not isinstance(n, ast.Call):
                    continue
                f = n.func
                name = f.attr if isinstance(f, ast.Attribute) \
                    else getattr(f, "id", "")
                kw = {k.arg for k in n.keywords}
                if name in ("read_text", "write_text") \
                        and isinstance(f, ast.Attribute) \
                        and "encoding" not in kw:
                    offenders.append(
                        f"{root}/{p.name}:{n.lineno} {name}")
                elif name == "open" and isinstance(f, ast.Name) \
                        and "encoding" not in kw:
                    mode = n.args[1].value if len(n.args) > 1 and \
                        isinstance(n.args[1], ast.Constant) else None
                    if mode is None or (isinstance(mode, str)
                                        and "b" not in mode):
                        offenders.append(
                            f"{root}/{p.name}:{n.lineno} open")
                elif name in ("run", "Popen", "check_output") \
                        and any(k.arg in ("text", "universal_newlines")
                                and isinstance(k.value, ast.Constant)
                                and k.value.value is True
                                for k in n.keywords) \
                        and not {"encoding", "errors"} <= kw:
                    offenders.append(
                        f"{root}/{p.name}:{n.lineno} subprocess-text")
    assert offenders == []


def test_management_variants_has_console_guard():
    """The one script printing non-ASCII with no goldenswing
    import (so no package console guard): a cp1252 stdout
    crashes on a non-cp1252 path/name in its prints."""
    src = (ROOT / "scripts" / "management_variants.py").read_text(
        encoding="utf-8")
    assert "reconfigure" in src and "utf-8" in src


# ---------------------------------------------------------- console
class _StrictUtf8Stream:
    """Already utf-8/strict; reconfigure refuses an encoding
    change (flushed stream) but accepts an errors change.
    Base: fallback errors=replace ran only when encoding was
    NOT utf-8, so a lone surrogate in a print still crashed."""
    encoding = "utf-8"
    errors = "strict"

    def reconfigure(self, **kw):
        if "encoding" in kw:
            raise ValueError("cannot change encoding")
        if "errors" in kw:
            self.errors = kw["errors"]


def test_console_strict_utf8_stream_gets_replace_errors():
    stream = _StrictUtf8Stream()
    console.force_utf8_console([stream])
    assert stream.errors == "replace"


def test_console_raising_iterator_never_crashes_startup():
    def gen():
        yield _StrictUtf8Stream()
        raise RuntimeError("exotic stream list")

    console.force_utf8_console(gen())  # must not raise


def test_child_env_case_duplicate_keys_on_windows(monkeypatch):
    """Windows env names are case-insensitive: a base carrying
    pythonutf8=0 / Path + PATH handed Popen both spellings and
    the child saw whichever the OS picked last — the UTF-8 pin
    could silently lose to the stale lower-case entry."""
    monkeypatch.setattr(console.os, "name", "nt")
    env = console.child_env(
        {"pythonutf8": "0", "Path": "C:\\a", "PATH": "C:\\b",
         "GS_X": "1"})
    folded = [k.casefold() for k in env]
    assert len(folded) == len(set(folded))
    assert env["PYTHONUTF8"] == "1"
    assert env["GS_X"] == "1"


def test_child_env_posix_keeps_case_distinct_keys(monkeypatch):
    monkeypatch.setattr(console.os, "name", "posix")
    env = console.child_env({"Path": "a", "PATH": "b"})
    assert env["Path"] == "a" and env["PATH"] == "b"


def test_child_env_raising_mapping_degrades_to_pins():
    class Bad(dict):
        def items(self):
            raise RuntimeError("lying mapping")

    env = console.child_env(Bad())
    assert env["PYTHONUTF8"] == "1"


# ---------------------------------------------------------- screenshot
def test_provisioned_candidates_survive_no_home(monkeypatch,
                                                tmp_path):
    """Path.home() raises RuntimeError when HOME/USERPROFILE
    are unset (service context): the ladder crashed unnamed
    instead of degrading to the LOCALAPPDATA rung / fallback."""
    exe = (tmp_path / "ms-playwright" / "chromium-1"
           / "chrome-win" / "chrome.exe")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    def no_home():
        raise RuntimeError("no home")

    monkeypatch.setattr(screenshot.Path, "home",
                        staticmethod(no_home))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert str(exe) in screenshot._provisioned_candidates()


def test_provisioned_candidates_glob_metachars_in_cache_path(
        monkeypatch, tmp_path):
    """A cache path containing [ ] (legal in a Windows user
    name) was fed to iglob unescaped: [b] became a character
    class and the provisioned browser was silently missed."""
    base = tmp_path / "a[b]"
    exe = (base / "ms-playwright" / "chromium-1"
           / "chrome-win" / "chrome.exe")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setenv("LOCALAPPDATA", str(base))
    assert str(exe) in screenshot._provisioned_candidates()


def test_provisioned_candidates_quoted_and_var_localappdata(
        monkeypatch, tmp_path):
    """LOCALAPPDATA arriving quoted or as %VAR% (registry/.env
    shape) named a directory that does not exist."""
    exe = (tmp_path / "ms-playwright" / "chromium-1"
           / "chrome-win" / "chrome.exe")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setenv("GS_WIN9C_LOCAL", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", '"%GS_WIN9C_LOCAL%"')
    assert str(exe) in screenshot._provisioned_candidates()


def test_find_browser_expands_quoted_var_override(monkeypatch,
                                                  tmp_path):
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"MZ")
    exe.chmod(0o755)
    monkeypatch.setenv("GS_WIN9C_BROWSER_DIR", str(tmp_path))
    monkeypatch.setenv(
        "GS_CHART_BROWSER",
        '"%GS_WIN9C_BROWSER_DIR%\\chrome.exe"'
        if os.name == "nt" else
        '"$GS_WIN9C_BROWSER_DIR/chrome.exe"')
    found = screenshot.find_browser()
    assert found is not None
    assert Path(found[0]).name == "chrome.exe"
    assert found[1] == "system"


def test_same_path_windows_case_insensitive(monkeypatch):
    """resolve() returns canonical case on Windows while
    absolute() preserves the given case: a legitimate browser
    under a differently-cased path was rejected as a symlink
    plant and the rung silently degraded."""
    monkeypatch.setattr(screenshot.os, "name", "nt")
    assert screenshot._same_path(
        r"C:\Users\X\chrome.exe", r"c:\users\x\CHROME.EXE")
    assert not screenshot._same_path(
        r"C:\Users\X\chrome.exe", r"C:\Users\Y\chrome.exe")
    monkeypatch.setattr(screenshot.os, "name", "posix")
    assert not screenshot._same_path("/A/chrome", "/a/chrome")
    assert screenshot._same_path("/A/chrome", "/A/chrome")


def _png(width, height):
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (screenshot.PNG_SIGNATURE
            + struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr
            + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr)
                          & 0xFFFFFFFF)
            + struct.pack(">I", 0) + b"IEND"
            + struct.pack(">I", zlib.crc32(b"IEND")
                          & 0xFFFFFFFF))


def test_screenshot_headless_shell_name_case_insensitive(
        monkeypatch):
    """Windows FS is case-insensitive: HEADLESS_SHELL.EXE is
    the headless shell, but the name check was case-sensitive
    and --headless=new (rejected by the shell) was appended."""
    seen = {}

    def fake_run(args, **kw):
        seen["args"] = args
        out = Path(args[-2].split("=", 1)[1])
        out.write_bytes(_png(64, 64))
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(
        screenshot, "ensure_browser",
        lambda: (r"C:\pw\HEADLESS_SHELL.EXE", "provisioned"))
    monkeypatch.setattr(screenshot.subprocess, "run", fake_run)
    shot = screenshot.screenshot_html(
        "<html>🟢</html>", width=64, height=64)
    assert shot is not None
    assert "--headless=new" not in seen["args"]


# ---------------------------------------------------------- scripts
def test_score_hot_scalp_decode_error_is_named_refusal(
        monkeypatch, tmp_path, capsys):
    """read_text() caught OSError only: a cp1252/UTF-16 replay
    file raised UnicodeDecodeError unnamed out of main."""
    mod = _load_script("score_hot_scalp_replay")
    bad = tmp_path / "replay.jsonl"
    bad.write_bytes(b'{"x": "\xff\xfe"}\n')
    ticks = tmp_path / "ticks.csv"
    ticks.write_text("time,bid,ask\n", encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv", ["score", str(bad), str(ticks)])
    rc = mod.main()
    assert rc == 2
    assert "cannot read replay file" in capsys.readouterr().out


def test_send_telegram_summary_never_raises_without_home(
        monkeypatch):
    """'Never raises' — but Path.home() ran before the try and
    text=True had no encoding: no-home crashed, and a UTF-8
    tg-call reply decoded as cp1252 on the box."""
    mod = _load_script("backtest_mt5_full")
    seen = {}

    def fake_run(argv, **kw):
        seen["kw"] = kw
        return subprocess.CompletedProcess(
            argv, 0, stdout='{"ok": true}', stderr="")

    def no_home():
        raise RuntimeError("no home")

    monkeypatch.delenv("GS_TELEGRAM_TG_CALL", raising=False)
    monkeypatch.setattr(mod.Path, "home", staticmethod(no_home))
    monkeypatch.setattr(subprocess, "run", fake_run)
    # No home + no override: named degrade, never a raise.
    res = mod.send_telegram_summary("🟢 done", chat_id="1")
    assert res == {"sent": False, "error": "tg-call not found"}
    # Explicit call: spawn pins utf-8/replace decoding.
    res = mod.send_telegram_summary(
        "🟢 done", chat_id="1", tg_call="tg-call")
    assert res == {"sent": True, "error": None}
    assert seen["kw"].get("encoding") == "utf-8"
    assert seen["kw"].get("errors") == "replace"
