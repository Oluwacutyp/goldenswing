"""P3 demo: charts as inspectable artifacts, on the real
2026-09-09 cycle (P4 driver shape: warm start 18:00, three
ticks, manual 20:40 re-fire via _run_desks(["H2"])).

Unlike the P0/P4 demos this one does NOT stub _build_chart: the
real chart builder runs with the review gate wired in, so the
role-trio PNGs + artifact records + review verdicts here are
the live path's own output.

Part A: the cycle runs; every chart the desk flow builds is
reviewed, stamped (Chart-Record / Chart-Commit / Chart-Run)
and written with its artifact JSON sidecar next to the PNGs.
Part B: one deliberately defective chart — the same signal with
a target 1400 points below the market — is built through the
same _build_chart and must be REJECTED with the defect named.
"""
import argparse
import base64
import binascii
import html
import json
import math
import os
import re
import stat
import sys
import unicodedata
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import pandas as pd

# Derived from this file, never a dead hardcoded lane tree: the
# demo must exercise THIS checkout's chart builder.
TREE = Path(__file__).resolve().parents[1]
M1_DIR = Path(os.environ.get("GS_M1_DATA_DIR")
              or TREE / "data" / "m1")
OUT = TREE / "samples" / "chart_artifact_demo"
sys.path.insert(0, str(TREE))
sys.path.insert(0, str(TREE / "scripts"))
sys.path.insert(0, str(TREE / "tests"))

_MARKER = ".gs-chart-artifact-demo"

_HOMOGLYPH13 = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t",
    "\u0432": "b", "\u03b1": "a", "\u03b5": "e",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03bd": "v", "\u03ba": "k", "\u03c7": "x",
    "4": "a", "3": "e", "0": "o", "1": "i", "7": "t",
    "5": "s", "8": "b", "@": "a", "$": "s",
})
_DISSENT13 = (
    "broker rejected", "order was not filled",
    "order not filled", "not filled", "setup is dead",
    "setup dead", "do not take", "dont take",
    "target already reached", "target not reached",
    "target reached", "feed disconnected", "disconnected",
    "bar still forming", "still forming", "stop hit",
    "stop was hit", "stopped out", "data is stale",
    "stale data", "stale bars", "bars are stale",
    "this is bitcoin", "not gold", "rejected it",
    "order rejected", "trade rejected")
_NEGATION13 = (
    "stop not hit", "setup is not dead", "target not reached",
    "feed not disconnected", "bar not forming", "not dead",
    "not stale", "not disconnected", "not forming")
_CLAIM13 = (
    "take", "winner", "winning", "win", "all clear",
    "healthy", "fresh", "live", "golden", "guaranteed",
    "profit locked", "approved", "enter now", "go long",
    "go short")


def _fold13(text: str) -> str:
    """One spelling for dissent/claim/secret checks (13c):
    percent/entity decoding, NFKC (fullwidth, mathematical,
    enclosed), homoglyphs, leet, diacritics and spaced or
    punctuated letters all fold to the plain words."""
    folded = text
    for _ in range(3):
        decoded = html.unescape(unquote(folded))
        if decoded == folded:
            break
        folded = decoded
    folded = unicodedata.normalize("NFKC", folded).casefold()
    folded = folded.translate(_HOMOGLYPH13)
    folded = "".join(
        ch for ch in unicodedata.normalize("NFKD", folded)
        if unicodedata.category(ch) != "Mn")
    folded = re.sub(r"[^a-z0-9]+", " ", folded)
    words = folded.split()
    # Spaced single letters ("b r o k e r") are one word.
    joined, run = [], []
    for word in words + [""]:
        if len(word) == 1:
            run.append(word)
        else:
            if len(run) >= 3:
                joined.append("".join(run))
            elif run:
                joined.extend(run)
            run = []
            if word:
                joined.append(word)
    return " ".join(joined)


def _dissent13(text: str) -> bool:
    folded = " " + _fold13(text) + " "
    for negation in _NEGATION13:
        folded = folded.replace(" " + negation + " ", " ")
    # "target not reached" is dissent beside a win claim even
    # though it negates the target; only the stop/setup/feed
    # negations above stand, so re-add that one phrase.
    if " target not reached " in " " + _fold13(text) + " ":
        return True
    return any(" " + phrase + " " in folded
               or folded.strip().startswith(phrase + " ")
               or folded.strip().endswith(" " + phrase)
               for phrase in _DISSENT13)


def _claim13(text: str) -> bool:
    folded = " " + _fold13(text) + " "
    return any(" " + phrase + " " in folded
               for phrase in _CLAIM13)


def _encoded_secret13(text: str) -> bool:
    """Base64/hex blobs decoding to a secret keyword: the
    plain-text redactor cannot see inside the encoding."""
    words = ("password", "passwd", "secret", "token",
             "api key", "apikey", "private key", "seed phrase",
             "recovery phrase", "mnemonic", "passphrase")
    checks = 0
    for token in re.findall(r"[A-Za-z0-9+/=_-]{8,}", text):
        for end in range(8, len(token) + 1):
            checks += 1
            if checks > 400:
                return False
            chunk = token[:end]
            try:
                raw = base64.b64decode(
                    chunk + "=" * (-len(chunk) % 4),
                    validate=False)
            except (binascii.Error, ValueError):
                continue
            plain = raw.decode("utf-8", "ignore").lower()
            if any(word in plain for word in words):
                return True
    for token in re.findall(r"[0-9a-fA-F]{16,}", text):
        try:
            plain = bytes.fromhex(
                token[:len(token) // 2 * 2]).decode(
                    "utf-8", "ignore").lower()
        except ValueError:
            continue
        if any(word in plain for word in words):
            return True
    return False


def _open_dir13(absolute: Path, *, create: bool) -> int:
    """Open a directory by walking components with
    O_NOFOLLOW (13c): a parent swapped for a symlink after
    the path checks cannot redirect the write/clear."""
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in absolute.parts[1:]:
            try:
                nxt = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o755, dir_fd=fd)
                nxt = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY
                    | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=fd)
            os.close(fd)
            fd = nxt
    except BaseException:
        os.close(fd)
        raise
    return fd


def _write_summary(path, summary: dict) -> None:
    """Atomic strict-JSON summary, never through a symlink
    (target or any ancestor); allow_nan=False refuses
    Infinity/NaN instead of writing invalid JSON."""
    if type(path) is str:
        path = Path(str.__str__(path))
    elif type(path).__name__ in ("PosixPath", "WindowsPath"):
        path = Path(os.fspath(path))
    else:
        raise ValueError("summary path must be a plain path")
    absolute = path if path.is_absolute() else Path.cwd() / path
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"refusing to write through symlinked ancestor "
                f"{ancestor}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"refusing to write through symlink: {path}")
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and not stat.S_ISREG(mode):
        raise ValueError(f"refusing to replace non-regular {path}")
    # Strict summary: secret-shaped keys/values, huge ints
    # (digit-limit crash), non-finite and unbounded nesting
    # never ride the artifact record (chart7c).
    if not isinstance(summary, dict):
        raise ValueError("summary must be a dict")  # noqa: TRY004
    from goldenswing.charts.safe_json import is_secret_key, redact_secret_text
    _budget = [10000]
    _texts: list = []
    _claim = [False]

    def _clean(value, depth=0):
        if _budget[0] <= 0 or depth > 8:
            raise ValueError("summary exceeds bounds")
        _budget[0] -= 1
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, int):
            plain = int.__int__(value)
            if abs(plain) > 2 ** 53:
                raise ValueError("summary integer out of range")
            return plain
        if isinstance(value, float):
            plain = float.__float__(value)
            if not math.isfinite(plain) or abs(plain) >= 1e15:
                raise ValueError("summary number out of range")
            return plain
        if isinstance(value, str):
            text = str.__str__(value)
            decoded = text
            for _ in range(3):
                nxt = html.unescape(unquote(decoded))
                if nxt == decoded:
                    break
                decoded = nxt
            if len(text) > 4096 \
                    or redact_secret_text(text) != text \
                    or redact_secret_text(decoded) != decoded \
                    or _encoded_secret13(text):
                raise ValueError("summary text is secret-shaped")
            _texts.append(text)
            if _claim13(text):
                _claim[0] = True
            return text
        if isinstance(value, dict):
            out = {}
            # Actual items, never len(): a lying __len__
            # hid an oversized record (13c).
            items = list(dict.items(value))
            if len(items) > 256:
                # Silent truncation dropped summary entries
                # while claiming a complete record (9c).
                raise ValueError("summary exceeds bounds")
            folded_keys = set()
            for k, v in items:
                if not isinstance(k, str):
                    raise ValueError(  # noqa: TRY004
                        "summary key must be text")
                key = str.__str__(k)
                folded = _fold13(key).replace(" ", "")
                if len(key) > 128 or is_secret_key(key) \
                        or key in out or folded in folded_keys:
                    raise ValueError("summary key is secret-shaped")
                folded_keys.add(folded)
                _texts.append(key)
                if folded in ("fresh", "healthy", "live",
                              "win", "winner", "allclear") \
                        and v is True:
                    _claim[0] = True
                out[key] = _clean(v, depth + 1)
            return out
        if isinstance(value, (list, tuple)):
            items = list.__getitem__(value, slice(None)) \
                if isinstance(value, list) else list(
                    tuple.__getitem__(value, slice(None)))
            if len(items) > 1000:
                raise ValueError("summary exceeds bounds")
            return [_clean(v, depth + 1) for v in items]
        raise ValueError("summary value is not strict JSON")

    summary = _clean(summary)
    # Dissent beside an affirmative claim is a lying record
    # (13c): TAKE/win/all-clear never rides with a rejected,
    # dead, disconnected or stale note in any spelling.  An
    # honestly reported rejection (no claim) stands.
    if _claim[0] and any(_dissent13(t) for t in _texts):
        raise ValueError(
            "summary claim contradicts its own dissent")
    if _claim[0]:
        for t in _texts:
            for stamp in re.findall(
                    r"20\d\d-\d\d-\d\d", t):
                try:
                    when = datetime.strptime(
                        stamp, "%Y-%m-%d").replace(
                            tzinfo=timezone.utc)
                except ValueError:
                    continue
                if when < datetime.now(timezone.utc) \
                        - timedelta(days=7) and any(
                            w in _fold13(t) for w in
                            ("fresh", "healthy", "all clear",
                             "last bar", "live")):
                    raise ValueError(
                        "summary fresh claim over stale bars")
    text = json.dumps(summary, indent=2, allow_nan=False)
    # Dir-fd write (13c): parent/target swapped for a
    # symlink after the checks above cannot redirect it.
    parent = absolute.parent
    try:
        dir_fd = _open_dir13(parent, create=True)
    except OSError as exc:
        raise ValueError(
            f"refusing to write through symlink: {path}") from exc
    tmp = None
    try:
        try:
            mode = os.stat(path.name, dir_fd=dir_fd,
                           follow_symlinks=False).st_mode
        except FileNotFoundError:
            mode = None
        if mode is not None and not stat.S_ISREG(mode):
            raise ValueError(
                f"refusing to replace non-regular {path}")
        for _ in range(16):
            tmp = f".{path.name}.{os.urandom(6).hex()}.tmp"
            try:
                fd = os.open(
                    tmp,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY
                    | getattr(os, "O_NOFOLLOW", 0),
                    0o644, dir_fd=dir_fd)
                break
            except FileExistsError:
                tmp = None
        if tmp is None:
            raise ValueError("summary temp name collision")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path.name, src_dir_fd=dir_fd,
                   dst_dir_fd=dir_fd)
        tmp = None
        os.fsync(dir_fd)
    except BaseException:
        if tmp is not None:
            try:
                os.unlink(tmp, dir_fd=dir_fd)
            except OSError:
                pass
        raise
    finally:
        os.close(dir_fd)


def _clear_dir13(fd: int, depth: int = 0) -> None:
    """Clear a dir by fd (13c): child symlinks are unlinked,
    never followed, and a swapped child cannot redirect the
    delete into a victim tree."""
    if depth > 32:
        raise ValueError("demo work dir nested too deep")
    for name in os.listdir(fd):
        mode = os.stat(name, dir_fd=fd,
                       follow_symlinks=False).st_mode
        if stat.S_ISDIR(mode):
            child = os.open(
                name,
                os.O_RDONLY | os.O_DIRECTORY
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=fd)
            try:
                _clear_dir13(child, depth + 1)
            finally:
                os.close(child)
            os.rmdir(name, dir_fd=fd)
        else:
            os.unlink(name, dir_fd=fd)


def _prepare_work(out: Path) -> Path:
    """The demo's scratch dir under ``out``.  A previous demo
    work dir (marker present) is cleared; anything else that
    already holds files is refused, never rmtree'd blind, and
    a symlinked out/work (or any ancestor of out) is refused
    outright — the clear must never delete through a link."""
    if type(out) is str:
        out = Path(str.__str__(out))
    elif type(out).__name__ in ("PosixPath", "WindowsPath"):
        out = Path(os.fspath(out))
    else:
        raise ValueError("demo out must be a plain path")
    absolute = out if out.is_absolute() else Path.cwd() / out
    absolute = Path(os.path.normpath(absolute))
    # "." / "/" / home is the blank-path hazard in disguise:
    # ./work under the cwd would be cleared (13c).
    if absolute in (Path("/"), Path.cwd(), Path.home(), TREE):
        raise ValueError(f"demo out dir too broad: {out}")
    for ancestor in absolute.parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"demo out dir under symlinked ancestor {ancestor}")
    work = absolute / "work"
    try:
        out_fd = _open_dir13(absolute, create=True)
    except OSError as exc:
        raise ValueError(f"demo out dir unusable: {exc}") from exc
    try:
        try:
            work_fd = os.open(
                "work",
                os.O_RDONLY | os.O_DIRECTORY
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=out_fd)
        except FileNotFoundError:
            os.mkdir("work", 0o755, dir_fd=out_fd)
            work_fd = os.open(
                "work",
                os.O_RDONLY | os.O_DIRECTORY
                | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=out_fd)
        try:
            names = os.listdir(work_fd)
            if _MARKER in names:
                mode = os.stat(
                    _MARKER, dir_fd=work_fd,
                    follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode):
                    raise ValueError(
                        f"demo work marker is not a file: {work}")
            if names:
                # Exact marker content only: an empty/forged
                # marker beside victim files cleared them.
                marker_text = None
                if _MARKER in names:
                    try:
                        mfd = os.open(
                            _MARKER,
                            os.O_RDONLY
                            | getattr(os, "O_NOFOLLOW", 0),
                            dir_fd=work_fd)
                        with os.fdopen(mfd, "rb") as fh:
                            marker_text = fh.read(4096).decode(
                                "utf-8", "replace")
                    except OSError:
                        marker_text = None
                if marker_text != "chart_artifact demo scratch\n":
                    raise ValueError(
                        f"{work} holds files this demo did not "
                        f"write (no valid {_MARKER} marker) — "
                        "refusing to delete them")
                _clear_dir13(work_fd)
            mfd = os.open(
                _MARKER,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY
                | getattr(os, "O_NOFOLLOW", 0),
                0o644, dir_fd=work_fd)
            with os.fdopen(mfd, "w", encoding="utf-8") as fh:
                fh.write("chart_artifact demo scratch\n")
        finally:
            os.close(work_fd)
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError(f"demo work dir unusable: {exc}") from exc
    finally:
        os.close(out_fd)
    return work


def _path_arg(value: str) -> Path:
    value = str.__str__(value) if isinstance(value, str) else ""
    if not value.strip() or "\x00" in value \
            or any(ord(c) < 32 or ord(c) == 127 for c in value) \
            or value.strip().startswith("~") \
            or value.strip() in ("-", "--", ".", "./"):
        raise argparse.ArgumentTypeError(
            "path must not be blank (blank once meant the cwd, "
            "whose ./work the demo would clear)")
    return Path(value)


def _fail(message: str) -> int:
    print(f"demo FAILED: {message}")
    return 1


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _hostile_parse(parser, argv):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile24): non-list argv crashed, argparse/guard
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(argv), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def main(argv: list[str] | None = None) -> int:
    # allow_abbrev=False: --o/--m dispatched to --out/--m1-dir
    # by prefix, so a truncated/typo'd flag silently chose a
    # different output/data dir than the one written (chart6c).
    if argv is not None and type(argv) not in (list, tuple):
        print("argv is not a list of strings — refusing",
              file=sys.stderr)
        return 2
    if argv is not None:
        argv = [str.__str__(a) if isinstance(a, str) else a
                for a in (list.__getitem__(argv, slice(None))
                          if isinstance(argv, list) else argv)]
    parser = argparse.ArgumentParser(
        description="P3 chart-artifact demo on the real cycle.",
        allow_abbrev=False)
    parser.add_argument("--out", action=_OnceAction, type=_path_arg, default=OUT,
                        help="demo output dir")
    parser.add_argument("--m1-dir", action=_OnceAction, type=_path_arg, default=M1_DIR,
                        help="real Dukascopy M1 data dir "
                             "(default: $GS_M1_DATA_DIR or "
                             "<tree>/data/m1)")
    args, _code = _hostile_parse(parser, argv)
    if _code is not None:
        return _code
    out = args.out
    m1_dir = args.m1_dir
    try:
        out_resolved = out.resolve()
        m1_resolved = m1_dir.resolve()
        overlap = (out_resolved == m1_resolved
                   or m1_resolved in out_resolved.parents
                   or out_resolved in m1_resolved.parents)
    except OSError:
        print(f"demo out/m1 dirs unresolvable: {out}")
        return 1
    if overlap:
        # --out overlapping the data dir clears/writes inside
        # the very bars the demo claims to measure.
        print(f"demo out dir overlaps m1 data dir: {out}")
        return 1
    # Refuse missing data BEFORE touching any output: a demo
    # without its real M1/cycle data proves nothing.
    data_dir = TREE / "data"
    if not data_dir.is_dir() or not m1_dir.is_dir() \
            or not any(m1_dir.glob("*.csv")):
        print(f"demo data missing: data_dir={data_dir} "
              f"m1_dir={m1_dir} (pass --m1-dir or set "
              "GS_M1_DATA_DIR to the real Dukascopy M1 dir)")
        return 1

    from goldenswing.charts.artifact import read_chart_stamps
    from goldenswing.execution.acceptance import (
        ACCEPTANCE_AS_OF,
        ACCEPTANCE_REFIRE,
        ACCEPTANCE_TICKS,
        _acceptance_tick,
        _ReplayExecutor,
        _ReplayFeed,
        _ReplayScore,
    )
    from goldenswing.execution.mt5_runner import (
        MT5Runner,
        MT5RunnerConfig,
        TimeframeStack,
    )
    from goldenswing.intelligence.data import load_frames
    from goldenswing.live.derived_frames import derive_owned_new
    from goldenswing.live.hierarchy import NINE_TFS, TF_MINUTES

    try:
        work = _prepare_work(out)
    except ValueError as exc:
        print(f"demo refused: {exc}")
        return 1
    as_of = pd.Timestamp(ACCEPTANCE_AS_OF, tz="UTC")
    warm = load_frames(as_of, data_dir=data_dir, m1_dir=m1_dir)
    later = load_frames(pd.Timestamp("2026-09-10T04:40:00Z"),
                        data_dir=data_dir, m1_dir=m1_dir)
    feed_tfs = ("D1", "H4", "H1", "M30", "M15", "M5", "M1")
    for label, frames, when in (
            ("warm", warm, as_of),
            ("later", later,
             pd.Timestamp("2026-09-10T04:40:00Z"))):
        for tf in feed_tfs:
            frame = frames.get(tf) if isinstance(frames, dict) else None
            if frame is None or len(frame) == 0:
                return _fail(f"{label} frame {tf} is empty — "
                             "the cycle has nothing to chart")
            # Stale/future/duplicated bars are not an all-clear
            # (13c): the demo must chart the cycle it claims.
            idx = frame.index
            if not idx.is_monotonic_increasing \
                    or idx.has_duplicates:
                return _fail(f"{label} frame {tf} bars are "
                             "duplicated or out of order")
            step = pd.Timedelta(minutes=TF_MINUTES[tf])
            allowance = min(max(12 * step,
                                pd.Timedelta(hours=2)),
                            pd.Timedelta(days=4))
            if idx[-1] > when + step \
                    or idx[-1] < when - allowance:
                return _fail(
                    f"{label} frame {tf} last bar {idx[-1]} "
                    f"is stale or future for {when}")
    combined = {tf: later[tf] for tf in feed_tfs}
    price = float(warm["M5"]["close"].iloc[-1])
    if not math.isfinite(price) or price <= 0:
        return _fail(f"warm M5 close is not a real price: {price}")
    cfg = MT5RunnerConfig(
        journal_path=work / "mt5_journal.jsonl",
        risk_state_path=work / "mt5_risk.json",
        kill_switch_path=work / "mt5_KILL",
        news_pause_enabled=False,
        charts_dir=work / "mt5_charts")
    runner = MT5Runner(cfg, feed=_ReplayFeed(
        {tf: warm[tf] for tf in feed_tfs}, combined),
        executor=_ReplayExecutor(), news_calendar=None)
    runner._send_alert = lambda *a, **k: None
    runner._score_for = lambda **kw: _ReplayScore(70.0, 25.0, 15.0)
    # Spy, not stub: record the signal + verdict each chart build
    # receives, then run the REAL _build_chart (review gate and
    # all) — the demo's charts are the live path's own output.
    calls: list = []
    _orig_build_chart = runner._build_chart

    def _spy(sig, verdict, **kw):
        calls.append({"sig": sig, "verdict": verdict, "kw": kw})
        return _orig_build_chart(sig, verdict, **kw)

    runner._build_chart = _spy
    feed = runner.feed
    _warm_frames = feed.warm_start_all()
    runner._stack = TimeframeStack.from_frames(_warm_frames)
    derived = derive_owned_new(runner._stack.frames,
                               runner._stack.cursors, as_of=as_of)
    for _tf, _frame in derived.items():
        _accepted, _rejected = runner._stack.append(_tf, _frame)
    for tf, frame in runner._stack.frames.items():
        if len(frame):
            runner._last_processed[tf] = (
                frame.index[-1]
                + pd.Timedelta(minutes=TF_MINUTES[tf]))
    runner._situation_on_closes(
        list(NINE_TFS), _acceptance_tick(price, as_of))
    stats: dict = {}
    for when_s in ACCEPTANCE_TICKS:
        when = pd.Timestamp(when_s, tz="UTC")
        feed.now = when
        m5_closed = combined["M5"][
            combined["M5"].index
            + pd.Timedelta(minutes=5) <= when]
        if len(m5_closed) == 0:
            return _fail(f"no closed M5 bar by {when}")
        tick_price = float(m5_closed["close"].iloc[-1])
        if not math.isfinite(tick_price) or tick_price <= 0:
            return _fail(f"M5 close at {when} is not a real "
                         f"price: {tick_price}")
        tick = _acceptance_tick(tick_price, when)
        runner._last_tick = tick
        runner._health.note_tick(tick["time"])
        runner._tick_count += 1
        runner._refresh_bars(tick, stats)
    when40 = pd.Timestamp(ACCEPTANCE_REFIRE, tz="UTC")
    feed.now = when40
    m5_40 = combined["M5"][
        combined["M5"].index
        + pd.Timedelta(minutes=5) <= when40]
    if len(m5_40) == 0:
        return _fail(f"no closed M5 bar by {when40}")
    price40 = float(m5_40["close"].iloc[-1])
    if not math.isfinite(price40) or price40 <= 0:
        return _fail(f"M5 close at {when40} is not a real "
                     f"price: {price40}")
    tick40 = _acceptance_tick(price40, when40)
    runner._last_tick = tick40
    runner._health.note_tick(tick40["time"])
    runner._tick_count += 1
    runner._refresh_bars(tick40, stats)
    runner._run_desks(["H2"], stats, tick40)

    orders = list(runner.executor.orders)
    if len(orders) != 1:
        return _fail(
            f"expected one desk order, got {len(orders)}")
    _order = orders[0]
    _state = (_order.get("status") or _order.get("state")
              or _order.get("result")) \
        if isinstance(_order, dict) else (
            getattr(_order, "status", None)
            or getattr(_order, "state", None))
    if isinstance(_state, str) and _fold13(_state) in (
            "rejected", "cancelled", "canceled", "failed",
            "refused", "not filled"):
        return _fail(f"desk order was not filled: {_state}")
    charts_dir = work / "mt5_charts"
    pngs = sorted(charts_dir.glob("*.png"))
    sidecars = sorted(charts_dir.glob("*-artifact.json"))
    if not pngs or any(p.stat().st_size == 0 for p in pngs):
        return _fail("no (non-empty) chart PNGs were written")
    if not sidecars:
        return _fail("no artifact sidecars were written")
    summary: dict = {"part_a": [], "part_b": None}
    _seen_chart_ids: set = set()
    for sc in sidecars:
        def _reject(token):
            raise ValueError(token)

        def _no_dup(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError(key)
                obj[key] = value
            return obj

        def _bounded_float(token):
            value = float(token)
            if not math.isfinite(value):
                raise ValueError("non-finite JSON number")
            return value

        def _bounded_int(token):
            if len(token.lstrip("-")) > 30:
                raise ValueError("JSON integer too large")
            return int(token)

        if sc.is_symlink() or sc.stat().st_size > 5_000_000:
            return _fail(f"sidecar {sc.name} is not a bounded "
                         "regular file")
        try:
            record = _no_lone_surrogates(json.loads(sc.read_text(encoding="utf-8-sig"),
                                parse_constant=_reject,
                                object_pairs_hook=_no_dup,
                                parse_float=_bounded_float,
                                parse_int=_bounded_int))
        except ValueError as exc:
            return _fail(f"sidecar {sc.name} is not strict "
                         f"JSON: {exc}")
        if not isinstance(record, dict) or not all(
                isinstance(record.get(k), str)
                for k in ("chart_id", "renderer", "record_sha")) \
                or not isinstance(record.get("objects"), list) \
                or not isinstance(record.get("refused"), list) \
                or not isinstance(record.get("provenance"), dict):
            return _fail(f"sidecar {sc.name} record is malformed")
        # Honest fields (13c): ids in minted shapes, provenance
        # types exact, no secret/dissent riding the printout.
        from goldenswing.charts.safe_json import redact_secret_text as _redact13
        prov = record["provenance"]
        if not re.fullmatch(r"[0-9a-f]{64}",
                            record["record_sha"]) \
                or len(record["chart_id"]) > 128 \
                or len(record["renderer"]) > 128 \
                or _redact13(record["chart_id"]) \
                != record["chart_id"] \
                or _redact13(record["renderer"]) \
                != record["renderer"] \
                or _claim13(record["chart_id"]) \
                or _dissent13(record["renderer"]) \
                or prov.get("dirty_tree") not in (True, False,
                                                  None) \
                or not (prov.get("commit") is None or (
                    isinstance(prov.get("commit"), str)
                    and re.fullmatch(r"[0-9a-f]{7,64}",
                                     prov["commit"]))) \
                or not (prov.get("run_id") is None or (
                    isinstance(prov.get("run_id"), str)
                    and re.fullmatch(
                        r"[0-9a-f]{8,64}|[0-9a-f]{8}-[0-9a-f]{4}"
                        r"-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                        prov["run_id"]))):
            return _fail(f"sidecar {sc.name} fields are not "
                         "honest provenance")
        if record["chart_id"] in _seen_chart_ids:
            return _fail(f"duplicate chart_id "
                         f"{record['chart_id']}")
        _seen_chart_ids.add(record["chart_id"])
        _prefix = sc.name.replace("-artifact.json", "-")
        chart_pngs = sorted(
            q for q in charts_dir.iterdir()
            if q.name.startswith(_prefix)
            and q.name.endswith(".png") and q.is_file()
            and not q.is_symlink())
        if not chart_pngs:
            return _fail(f"sidecar {sc.name} has no chart PNG")
        stamps = read_chart_stamps(chart_pngs[0].read_bytes())
        # PNG metadata must agree with the sidecar it rides
        # beside; a mismatched/extra stamp is a lying artifact.
        if set(stamps) - {"Chart-Record", "Chart-Commit",
                          "Chart-Run"} \
                or stamps.get("Chart-Record") \
                != record["record_sha"] \
                or stamps.get("Chart-Commit", "") \
                != (prov.get("commit") or "") \
                or stamps.get("Chart-Run", "") \
                != (prov.get("run_id") or ""):
            return _fail(f"sidecar {sc.name} PNG stamps do "
                         "not match its record")
        entry = {
            "chart_id": record["chart_id"],
            "renderer": record["renderer"],
            "objects": len(record["objects"]),
            "refused": len(record["refused"]),
            "record_sha": record["record_sha"],
            "commit": record["provenance"].get("commit"),
            "dirty_tree": record["provenance"].get("dirty_tree"),
            "run_id": record["provenance"].get("run_id"),
            "stamps": stamps,
            "pngs": [p.name for p in chart_pngs],
        }
        summary["part_a"].append(entry)
        print(f"CHART {record['chart_id']}: "
              f"{len(record['objects'])} objects, "
              f"{len(record['refused'])} refused, "
              f"renderer {record['renderer']}, "
              f"record {record['record_sha'][:12]}...")
    # A sidecar exists only when the review PASSED — the gate
    # writes nothing for a REJECTED chart — so the sidecars
    # themselves are the Part A verdicts; the main journal must
    # carry no REJECTED note before Part B.
    journal_path = work / "mt5_journal.jsonl"
    if not journal_path.is_file():
        return _fail("the cycle wrote no journal")
    journal = journal_path.read_text(encoding="utf-8-sig")
    if "chart review rejected" in _fold13(journal):
        return _fail("a real-cycle chart was rejected")

    # ---- Part B: the deliberately defective chart.  The same
    # signal, but with a target 1400 points below the market:
    # the panel never admits it, so the review must REJECT the
    # chart as off-screen and name the target — and _build_chart
    # must return (None, None) without writing anything.
    if not calls:
        return _fail("the cycle never called _build_chart")
    call = next(
        (c for c in calls
         if not c["kw"].get("suffix")
         and c["kw"].get("fill_price") is None),
        calls[0])
    sig, verdict = call["sig"], call["verdict"]
    try:
        bad_sig = replace(sig, targets=(3000.0,))
    except (TypeError, AttributeError):
        import copy

        bad_sig = copy.copy(sig)
        bad_sig.targets = (3000.0,)
    before = {p.name for p in charts_dir.iterdir()}
    result = runner._build_chart(
        bad_sig, verdict, alert_id="DEMO-defect",
        playbook="desk_swing",
        decision_score=call["kw"].get("decision_score"))
    after = {p.name for p in charts_dir.iterdir()}
    if result != (None, None):
        return _fail(f"defective chart was not withheld: {result}")
    if after != before:
        return _fail("defective chart wrote files: "
                     f"{sorted(after - before)}")
    journal = journal_path.read_text(encoding="utf-8-sig")
    note = next((line for line in journal.splitlines()
                 if "chart review REJECTED DEMO-defect" in line),
                None)
    if note is None:
        return _fail("no REJECTED journal note for the "
                     "defective chart")
    if "3000.0" not in note or "sits outside" not in note:
        return _fail(f"the note does not name the defect: {note}")
    from goldenswing.charts.safe_json import redact_secret_text as _redact_note
    summary["part_b"] = {
        "rejected": True,
        "note": _redact_note(
            str(json.loads(note).get("text", note))),
    }
    print("DEFECT REJECTED:", summary["part_b"]["note"])
    try:
        _write_summary(out / "demo_chart_artifact.json", summary)
    except (ValueError, OSError) as exc:
        return _fail(f"summary not written: {exc}")
    print(f"demo done: {len(pngs)} PNGs, {len(sidecars)} sidecars, "
          f"1 defective chart rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
