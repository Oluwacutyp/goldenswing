"""Shrink a bloated GoldenSwing journal WITHOUT touching the original.

Why: the engine streams the whole mt5_journal.jsonl at startup (the
"already-routed instances" lookup) and the self-audit reads it again every
hour. At ~2 GB that is minutes of dead time on every start.

What it keeps: every record, EXCEPT the four bulky book-keeping types
(book_judgment, scenario_relationship, scenario_scores, scenario_book)
when they are older than the cutoff. Evaluations, signals, trades,
candidate records, notes and everything else are kept untouched, so the
restart-idempotency lookup still sees every routed instance.

Seq integrity (round6): journal seqs derive from the non-blank line
count, so silently deleting dropped lines shrank the seq space and
the next append collided with a kept record's seq (and its
seq-derived trade_id) — compaction laundering the chain.  When any
record carries a seq, each dropped slot is replaced in position by
a tiny ``compaction_pad`` record carrying the dropped seq, so
order, line count and next-seq are preserved exactly.  A duplicate
or decreasing seq chain is tampering: compaction refuses, original
untouched.  Damaged lines (garbage, duplicate keys, NaN/1e999,
non-UTF8) are kept verbatim in position and reported loudly —
never dropped, never silent.  The source is hashed on a first
pass and re-verified on the writing pass; a source that changes
mid-compaction (engine still running) refuses instead of writing
a torn snapshot under a "done".

Usage (engine STOPPED):
    python compact_journal.py data\\mt5_journal.jsonl data\\mt5_journal.compact.jsonl
    python compact_journal.py SRC DST --keep-days 3
    python compact_journal.py SRC DST --cutoff 2026-12-09    # explicit date

The source file is only read. DST must not already exist.
"""
from __future__ import annotations  # noqa: I001 console guard imports precede this block




# cp1252 console guard (2026-12-12 emoji crash): before any print.
import contextlib as _contextlib
import os as _os
import sys as _sys

_os.environ.setdefault("PYTHONUTF8", "1")
_os.environ.setdefault("PYTHONIOENCODING", "utf-8:replace")
for _stream in (_sys.stdout, _sys.stderr):
    with _contextlib.suppress(Exception):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import argparse
import base64
import binascii
import datetime as dt
import hashlib
import json
import math
import os
import re
import stat
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

DROP_TYPES = {
    b"book_judgment",
    b"scenario_relationship",
    b"scenario_scores",
    b"scenario_book",
}
DROP_TYPE_STRS = {t.decode() for t in DROP_TYPES}
TYPE_RE = re.compile(rb'"type":\s*"([^"]+)"')
TS_RE = re.compile(rb'"ts":\s*"([0-9]{4}-[0-9]{2}-[0-9]{2})')
# A single journal line past this is streamed verbatim and
# never dropped: loading a multi-GB torn line whole to decide
# its fate is the memory failure compaction exists to avoid.
# It is still strict-parsed for validity while it fits the
# validation cap; past that it is damaged/unverifiable, kept
# verbatim and reported — "{"-prefixed garbage is not a record.
_MAX_LINE_BYTES = 16_000_000
_VALIDATE_CAP = 64_000_000

_BLANK, _KEEP, _DROP, _DAMAGED = 0, 1, 2, 3
_RESERVED_STEMS = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}


class _Refuse(Exception):
    """Compaction refused; message is operator-facing, rc 2."""


class _OnceAction(argparse.Action):
    """A flag given twice is two different drop windows; the
    last silently winning drops records the first said keep."""

    def __call__(self, parser, namespace, values, option_string=None):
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


_SECRET_LABEL = re.compile(
    r"(?i)\b(?:sk|pk)-[A-Za-z0-9_-]{6,}"
    r"|\b(?:token|secret|password|passwd|pwd|api[_-]?key|"
    r"authorization|bearer|session(?:[_-]?id)?|set[_-]?cookie|"
    r"cookie|auth|client[_-]?secret|refresh[_-]?token|"
    r"access[_-]?token)\s*(?:[:=]|\s+is\s+)"
    r"|\bbasic\s+[A-Za-z0-9+/]{8,}={0,2}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\."
    r"[A-Za-z0-9_-]{4,}")


def _encoded_secret(text: str) -> bool:
    """Base64/hex/split secret shapes (journal9c): a type or
    filename carrying token=... encoded, or sk- split from
    its live- tail, is the secret wearing a disguise."""
    if re.search(r"(?i)\bsk[\s\-_.]*live[\s\-_.]*"
                 r"[A-Za-z0-9_-]{6,}", text):
        return True
    for token in re.findall(r"[A-Za-z0-9+/=_-]{12,}", text):
        candidates = []
        if re.fullmatch(r"[0-9A-Fa-f]+", token) \
                and len(token) % 2 == 0 and len(token) >= 24:
            try:
                candidates.append(bytes.fromhex(token))
            except ValueError:
                pass
        padded = token.rstrip("=")
        padded += "=" * (-len(padded) % 4)
        try:
            candidates.append(base64.b64decode(
                padded, altchars=b"-_", validate=False))
        except (binascii.Error, ValueError):
            pass
        for raw in candidates:
            try:
                decoded = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if decoded.isprintable() and (
                    _SECRET_LABEL.search(decoded)
                    or re.search(
                        r"(?i)(?:token|secret|password|api[_-]?key)"
                        r"\s*[:=]", decoded)):
                return True
    return False


def _secret_shaped_path(path: Path) -> bool:
    # Every component (journal10c): a secret parent directory
    # is echoed by every report line naming the path.
    for part in path.parts:
        if _SECRET_LABEL.search(part) or _encoded_secret(part):
            return True
        for m in re.finditer(
                r"(?i)(?:token|secret|password|session|"
                r"cookie|auth|api[_-]?key)"
                r"[-_.]([A-Za-z0-9]{6,})", part):
            tail = m.group(1)
            # A credential tail carries digits or mixed
            # case; an honest "secret_shapes" directory
            # name is a word, not a secret (journal10c).
            if any(c.isdigit() for c in tail) or (
                    any(c.islower() for c in tail)
                    and any(c.isupper() for c in tail)):
                return True
    return False


def _label(raw: bytes) -> str:
    """Display-only type label, terminal-safe: ANSI/bidi/
    zero-width bytes in a journal type must not forge the
    compaction report, and a secret-shaped type is journal
    content that must not echo into operator logs
    (journal8c)."""
    text = raw.decode("utf-8", "replace")
    if _SECRET_LABEL.search(text) or _encoded_secret(text):
        return "?"
    text = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", text)
    text = re.sub(r"\x1b.", "", text)
    text = "".join(
        ch if ch >= " " and ch != "\x7f"
        and unicodedata.category(ch) != "Cf" else " "
        for ch in text)
    return " ".join(text.split())[:80] or "?"


_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u0442": "t", "\u0432": "b", "\u043d": "h",
    "\u0410": "a", "\u0412": "b", "\u0415": "e", "\u041a": "k",
    "\u041c": "m", "\u041d": "h", "\u041e": "o", "\u0420": "p",
    "\u0421": "c", "\u0422": "t", "\u0425": "x",
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03b5": "e"})
_LOAD_BEARING = {"seq", "type", "ts"}
# Compound/synonym/plural/reversed twins (journal10c):
# "types"/"kind"/"record_type"/"epyt" beside "type",
# "timestamp"/"created_at" beside "ts" and "seqs"/
# "sequence"/"qes" beside "seq" are second voices of the
# load-bearing fields, never unrelated extra keys.
_TWIN_CANON = {
    "types": "type", "kind": "type", "kinds": "type",
    "recordtype": "type", "eventtype": "type",
    "recordkind": "type", "eventkind": "type",
    "epyt": "type", "dnik": "type",
    "timestamps": "ts", "timestamp": "ts",
    "createdat": "ts", "closedat": "ts", "openedat": "ts",
    "datetime": "ts", "datetimes": "ts", "tss": "ts",
    "st": "ts",
    "seqs": "seq", "sequence": "seq", "sequencenumber": "seq",
    "seqno": "seq", "seqnum": "seq", "recordseq": "seq",
    "chainseq": "seq", "qes": "seq",
}
# Small-caps / IPA / long-s homoglyphs (journal8c): a respelling
# in these letters is the same word wearing a disguise.
_CONFUSABLES.update(str.maketrans({
    "\u1d00": "a", "\u0299": "b", "\u1d04": "c",
    "\u1d05": "d", "\u1d07": "e", "\ua730": "f",
    "\u0262": "g", "\u029c": "h", "\u026a": "i",
    "\u1d0a": "j", "\u1d0b": "k", "\u029f": "l",
    "\u1d0d": "m", "\u0274": "n", "\u1d0f": "o",
    "\u1d18": "p", "\u0280": "r", "\ua731": "s",
    "\u1d1b": "t", "\u1d1c": "u", "\u1d20": "v",
    "\u1d21": "w", "\u028f": "y", "\u1d22": "z",
    "\u017f": "s", "\u0131": "i", "\u0251": "a"}))
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b",
                       "@": "a", "$": "s"})


def _decode_encoded(text: str) -> str:
    """Percent / HTML-numeric / literal \\uXXXX spellings of a
    word are that word (journal8c): "%74ype", "&#116;ype" and
    "\\u0074ype" beside an exact "type" are a second voice,
    never an unrelated key.  Bounded, decode-only."""
    for _ in range(3):
        decoded = re.sub(
            r"%([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), text)
        decoded = re.sub(
            r"&#x([0-9A-Fa-f]{1,6});",
            lambda m: chr(int(m.group(1), 16))
            if int(m.group(1), 16) <= 0x10FFFF else " ",
            decoded)
        decoded = re.sub(
            r"&#([0-9]{1,7});",
            lambda m: chr(int(m.group(1)))
            if int(m.group(1)) <= 0x10FFFF else " ", decoded)
        decoded = re.sub(
            r"\\u([0-9A-Fa-f]{4})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        decoded = re.sub(
            r"\\x([0-9A-Fa-f]{2})",
            lambda m: chr(int(m.group(1), 16)), decoded)
        if decoded == text:
            break
        text = decoded
    return text


def _fold_word(text: str) -> str:
    text = unicodedata.normalize("NFKD", _decode_encoded(text))
    text = "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me"))
    return text.translate(_CONFUSABLES).strip().casefold()


def _canon_key(key) -> str:
    if not isinstance(key, str):
        return ""
    text = _fold_word(str.__str__(key))
    compact = re.sub(r"[^a-z0-9]", "", text)
    if compact in _TWIN_CANON:
        return _TWIN_CANON[compact]
    if text not in _LOAD_BEARING:
        # Leet is vocabulary-only (journal8c): "typ3"/"s3q"/
        # "t5" name load-bearing fields; an unknown key keeps
        # its own spelling.
        leet = text.translate(_LEET)
        if leet in _LOAD_BEARING:
            return leet
    return text


def _respelled_load_bearing(rec: dict) -> bool:
    """A respelled or duplicated load-bearing key
    ({"type": bulky, "Type": "open"}, {"Seq": 5}) is ambiguous
    evidence (journal7c): the record is damaged — kept verbatim
    and reported, never dropped on one spelling and never
    laundered into a clean record."""
    # Confusable duplicate keys (jrnl13b): verdict beside
    # v\u0435rdict (top-level or nested) is duplicate-key
    # dress — damaged evidence kept verbatim, never
    # dropped as a clean bulky record.
    _stack13 = [rec]
    _seen13 = 0
    while _stack13:
        _seen13 += 1
        if _seen13 > 10000:
            return True
        _node13 = _stack13.pop()
        if isinstance(_node13, dict):
            _canons13 = set()
            for _k13, _v13 in dict.items(_node13):
                if isinstance(_k13, str):
                    _canon13 = re.sub(
                        r"[^a-z0-9]", "",
                        _fold_word(str.__str__(_k13)))
                    if _canon13 and _canon13 in _canons13:
                        return True
                    _canons13.add(_canon13)
                if isinstance(_v13, (dict, list)):
                    _stack13.append(_v13)
        elif isinstance(_node13, list):
            _stack13.extend(list.__getitem__(
                _node13, slice(None)))
    seen = {}
    for key in rec:
        canon = _canon_key(key)
        if canon in _LOAD_BEARING:
            if canon in seen:
                return True
            # A single respelled seq is simply not a seq
            # downstream recognizes: the record stands on its
            # exact type/ts, and the pad preserves the line
            # count.  A respelled type/ts makes the drop
            # decision itself ambiguous.
            if key != canon and canon != "seq":
                return True
            seen[canon] = key
    typ = rec.get("type")
    if typ == "compaction_pad" and rec.get(
            "dropped_type") not in DROP_TYPE_STRS:
        # Restore shape (journal10c): the writer only pads a
        # dropped bulky type; a pad claiming anything else
        # is forged history, damaged — never clean.
        return True
    if isinstance(typ, str) and typ not in DROP_TYPE_STRS:
        # A leet/encoded/separator respelling of a bulky type
        # ("b00k_judgment") is not a type downstream
        # recognizes (journal8c): damaged — kept verbatim and
        # reported, never dropped and never clean.
        folded = _fold_word(typ).replace("-", "_").replace(
            " ", "_").replace(".", "_").replace(
            "/", "_").replace("\\", "_").translate(_LEET)
        if folded in DROP_TYPE_STRS \
                or folded.rstrip("s") in DROP_TYPE_STRS \
                or folded[::-1] in DROP_TYPE_STRS:
            return True
    return False


def _damaged_seq_voices(line: bytes):
    """Every seq-claim voice in a damaged line (journal10c):
    exact, escaped ("\\u0073eq"), plural, synonym and
    reversed keys are chain evidence, not only the first
    literal "seq" token."""
    for m in re.finditer(
            rb'"((?:[^"\\]|\\.){1,40})"\s*:\s*(-?[0-9]{1,18})',
            line):
        try:
            key = json.loads(b'"' + m.group(1) + b'"')
        except (ValueError, UnicodeDecodeError):
            continue
        if _canon_key(key) == "seq":
            yield int(m.group(2))


def _keep_days_arg(value: str) -> int:
    # int() accepts unicode digits, underscores and signs
    # ("\u0663", "1_0", "+3"): a respelled keep window is not
    # the window the operator typed.  ASCII digits only.
    if not re.fullmatch(r"-?[0-9]+", value):
        raise argparse.ArgumentTypeError(
            f"--keep-days must be an ASCII integer, got {value!r}")
    return int(value)


def _strict_loads(line: bytes):
    def reject_constant(token):
        raise ValueError(token)

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(key)
            obj[key] = value
        return obj

    def bounded_float(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("non-finite float")
        return value

    def bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("integer out of range")
        return int(token)

    # Depth prescan (only when brackets could nest that deep):
    # json.loads recursion behaviour varies with the caller's
    # stack; a deeply nested line is damaged, never dropped on
    # a parse that may crash elsewhere.
    if line.count(b"{") + line.count(b"[") > 64:
        depth = 0
        in_str = False
        escaped = False
        for byte in line:
            if in_str:
                if escaped:
                    escaped = False
                elif byte == 0x5C:  # backslash
                    escaped = True
                elif byte == 0x22:  # quote
                    in_str = False
            elif byte == 0x22:
                in_str = True
            elif byte in (0x5B, 0x7B):  # [ {
                depth += 1
                if depth > 64:
                    raise ValueError("nesting too deep")
            elif byte in (0x5D, 0x7D):  # ] }
                depth -= 1
    rec = json.loads(line.decode("utf-8-sig"),
                     parse_constant=reject_constant,
                     object_pairs_hook=no_duplicates,
                     parse_float=bounded_float,
                     parse_int=bounded_int)
    # Lone surrogates (\ud800) survive json.loads, crash
    # typ.encode() and every UTF-8 consumer downstream: the
    # line is damaged, kept verbatim, never a valid record.
    # Raw UTF-8 cannot carry a surrogate; only a \u escape can.
    stack = [rec] if b"\\u" in line else []
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in node):
                raise ValueError("lone surrogate")
        elif isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return rec


def _droppable_rec(rec, cutoff: str) -> bool:
    if not isinstance(rec, dict):
        return False
    typ = rec.get("type")
    ts = rec.get("ts")
    if not isinstance(typ, str) or typ not in DROP_TYPE_STRS:
        return False
    if not isinstance(ts, str) or len(ts) < 10:
        return False
    # The whole stamp must be a real instant: "2020-01-01T99:99"
    # and "2020-01-01garbage" have a valid date prefix but are
    # not dates — dropping on the prefix destroys records whose
    # age was never proven.  ASCII digits only: a respelled
    # stamp is not the stamp the writer wrote.
    if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
            r"([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?"
            r"(Z|[+-][0-9]{2}:?[0-9]{2})?)?", ts):
        return False
    try:
        parsed = dt.datetime.fromisoformat(
            ts.replace("Z", "+00:00").replace(" ", "T", 1)) \
            if len(ts) > 10 else None
        if parsed is not None and parsed.tzinfo is not None:
            # The cutoff is a UTC day: deciding on the local
            # date kept/dropped a day wrong at offsets.
            parsed = parsed.astimezone(dt.timezone.utc)
        day = (parsed.date() if parsed is not None
               else dt.date.fromisoformat(ts)).isoformat()
    except ValueError:
        return False
    return day < cutoff


def _is_droppable(line: bytes, cutoff: str) -> bool:
    """Strict top-level check for a drop candidate.  The parsed
    top-level type/ts decide — a nested "type":"book_judgment"
    before the top-level "type":"open" must never drop a trade,
    and a type past any head window or respelled as \\u0074ype
    is still the record's type."""
    try:
        # 1e999 is inf without spelling Infinity: a record
        # carrying it is kept, never dropped on a parse that
        # silently manufactured a non-finite value.
        rec = _strict_loads(line)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return False
    return _droppable_rec(rec, cutoff)


def _dst_name_refusal(dst: Path) -> str | None:
    """Device/ADS/trailing-dot spellings write somewhere other
    than the name the operator typed (Win32), or collide with
    another spelling of the source.  Refuse on every platform,
    like every other journal seam."""
    for part in dst.parts:
        if part in ("/", "\\", ".", "..") or part.endswith(":\\"):
            continue
        if ":" in part:
            return f"destination carries an ADS colon: {dst}"
        if part != part.rstrip(". ") \
                or part != part.rstrip() \
                or part[-1:] in ("\u2024", "\u3002", "\uff0e") \
                or any(unicodedata.category(ch) == "Cf"
                       for ch in part):
            return f"destination has a trailing dot/space: {dst}"
        stem = part.split(".", 1)[0].upper()
        if stem in _RESERVED_STEMS:
            return f"destination is a reserved device name: {dst}"
    return None


def _open_source(src: Path) -> int:
    # O_NONBLOCK + fstat: a source swapped for a FIFO between
    # the is_file check and the open must refuse, never hang.
    fd = os.open(src, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_NOFOLLOW", 0))
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise _Refuse(f"source is not a regular file: {src}")
    return fd


def _create_dst(dst: Path) -> tuple[int, int, str]:
    """Create the compact output as a TEMP file beside DST,
    never through a symlinked ancestor, and return
    (fd, parent_dir_fd or -1, temp_name).  DST itself is linked
    into place only after the temp is complete and fsynced
    (journal7c): a crash mid-write left a truncated file
    standing at DST, indistinguishable from a finished
    compaction and renameable over the journal.  POSIX walks
    ancestors with O_NOFOLLOW dir fds, so an ancestor swapped
    after the pre-check cannot redirect the write."""
    tmp_name = (f".{dst.name}.compact-tmp-{os.getpid()}-"
                + hashlib.sha256(os.urandom(16)).hexdigest()[:16])
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        # 0o600 from creation: a compacted journal carries the
        # same account facts as the original; umask-default
        # 0o644 would widen who can read it.
        return os.open(dst.parent / tmp_name,
                       os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                       0o600), -1, tmp_name
    parts = dst.parts
    if dst.is_absolute():
        dir_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        parts = parts[1:]
    else:
        dir_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=dir_fd)
            os.close(dir_fd)
            dir_fd = next_fd
        fd = os.open(tmp_name,
                     os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | os.O_NOFOLLOW,
                     0o600, dir_fd=dir_fd)
    except BaseException:
        os.close(dir_fd)
        raise
    return fd, dir_fd, tmp_name


def _unlink_name(dst: Path, name: str, fd: int, dir_fd: int) -> None:
    """Remove a name we created — verified by inode, through
    the parent fd we created it in, so a swapped ancestor or a
    replaced name cannot make cleanup delete someone else's
    file."""
    try:
        mine = os.fstat(fd)
        if dir_fd >= 0:
            there = os.stat(name, dir_fd=dir_fd,
                            follow_symlinks=False)
            if (there.st_dev, there.st_ino) == \
                    (mine.st_dev, mine.st_ino):
                os.unlink(name, dir_fd=dir_fd)
        else:
            path = dst.parent / name
            there = os.lstat(path)
            if (there.st_dev, there.st_ino) == \
                    (mine.st_dev, mine.st_ino):
                os.unlink(path)
    except OSError:
        pass


def _scan(src: Path, cutoff: str, total: int) -> dict:
    """Pass 1: hash + strict-parse every line, decide each
    line's fate, verify the seq chain.  No DST exists yet, so
    every refusal here leaves nothing behind."""
    fd = _open_source(src)
    try:
        before = os.fstat(fd)
        decisions = bytearray()
        drop_info: dict[int, tuple] = {}
        kept_n = dropped_n = blank_n = damaged_n = valid_kept = 0
        dropped_b = 0
        drop_by_type: Counter = Counter()
        keep_by_type: Counter = Counter()
        last_seq = 0
        seq_seen = False
        digest = hashlib.sha256()
        read = 0
        t0 = time.monotonic()
        next_report = 200_000_000

        def note_seq(rec, lineno):
            nonlocal last_seq, seq_seen
            if "seq" not in rec:
                return None
            seq = rec["seq"]
            if type(seq) is not int or not 1 <= seq <= 10 ** 15:
                # Never echo the value: a planted string seq
                # is journal content (possibly a secret) and
                # the refusal goes to operator logs (journal7c).
                raise _Refuse(
                    f"tampered journal: seq at line {lineno} "
                    f"is not a valid sequence number "
                    f"(got {type(seq).__name__})")
            if seq <= last_seq:
                raise _Refuse(
                    f"tampered journal: seq {seq} at line "
                    f"{lineno} does not follow seq {last_seq} "
                    f"(duplicate/decreasing chain); refusing to "
                    f"compact it into a clean-looking journal")
            last_seq = seq
            seq_seen = True
            return seq

        with os.fdopen(os.dup(fd), "rb") as fin:
            while True:
                line = fin.readline(_MAX_LINE_BYTES + 1)
                if not line:
                    break
                lineno = len(decisions) + 1
                if len(line) > _MAX_LINE_BYTES \
                        and not line.endswith(b"\n"):
                    # Oversized: stream in chunks, never dropped,
                    # buffered only to the validation cap.
                    buf = bytearray()
                    size = 0
                    while True:
                        digest.update(line)
                        read += len(line)
                        size += len(line)
                        if len(buf) <= _VALIDATE_CAP:
                            buf += line
                        if line.endswith(b"\n"):
                            break
                        line = fin.readline(1_000_000)
                        if not line:
                            break
                    rec = None
                    if size <= _VALIDATE_CAP:
                        try:
                            rec = _strict_loads(bytes(buf))
                        except (ValueError, UnicodeDecodeError,
                                RecursionError):
                            rec = None
                    if isinstance(rec, dict) and \
                            _respelled_load_bearing(rec):
                        note_seq(rec, lineno)
                        decisions.append(_DAMAGED)
                        damaged_n += 1
                        label = _label(str(rec.get("type", "?"))
                                       .encode("utf-8", "replace"))
                    elif isinstance(rec, dict):
                        note_seq(rec, lineno)
                        decisions.append(_KEEP)
                        valid_kept += 1
                        label = _label(str(rec.get("type", "?"))
                                       .encode("utf-8", "replace"))
                    else:
                        # Every seq voice in the damaged
                        # oversized line is chain evidence
                        # (journal9c), not only the first.
                        for _voice in _damaged_seq_voices(
                                bytes(buf)):
                            note_seq({"seq": _voice}, lineno)
                        decisions.append(_DAMAGED)
                        damaged_n += 1
                        m = TYPE_RE.search(bytes(buf[:160]))
                        label = _label(m.group(1) if m else b"?")
                    kept_n += 1
                    keep_by_type[label] += size
                    continue
                digest.update(line)
                read += len(line)
                if not line.strip():
                    decisions.append(_BLANK)
                    blank_n += 1
                    continue
                try:
                    rec = _strict_loads(line)
                except (ValueError, UnicodeDecodeError,
                        RecursionError):
                    rec = None
                if not isinstance(rec, dict):
                    # A damaged line carrying a duplicate /
                    # decreasing seq is tampering, not a
                    # warning: compaction must not launder
                    # the chain clean (scripts9c).  The seq
                    # token is read bounded, never echoed
                    # beyond its number.
                    for _voice in _damaged_seq_voices(line):
                        note_seq({"seq": _voice}, lineno)
                    decisions.append(_DAMAGED)
                    damaged_n += 1
                    kept_n += 1
                    m = TYPE_RE.search(line[:160])
                    keep_by_type[_label(m.group(1) if m else b"?")] \
                        += len(line)
                    continue
                seq = note_seq(rec, lineno)
                if _respelled_load_bearing(rec):
                    decisions.append(_DAMAGED)
                    damaged_n += 1
                    kept_n += 1
                    typ0 = rec.get("type")
                    keep_by_type[_label(
                        typ0.encode("utf-8", "replace")
                        if isinstance(typ0, str) else b"?")] \
                        += len(line)
                    continue
                typ = rec.get("type")
                label = _label(typ.encode("utf-8", "replace")
                               if isinstance(typ, str) else b"?")
                if _droppable_rec(rec, cutoff):
                    decisions.append(_DROP)
                    drop_info[len(decisions) - 1] = (seq, typ)
                    dropped_n += 1
                    dropped_b += len(line)
                    drop_by_type[label] += len(line)
                else:
                    decisions.append(_KEEP)
                    kept_n += 1
                    valid_kept += 1
                    keep_by_type[label] += len(line)
                if read >= next_report:
                    next_report += 200_000_000
                    print(f"  {read/1e6:,.0f}/{total/1e6:,.0f} MB "
                          f"read, {time.monotonic()-t0:.0f}s")
        after = os.fstat(fd)
        if read != before.st_size or after.st_size != before.st_size \
                or after.st_mtime_ns != before.st_mtime_ns \
                or (after.st_dev, after.st_ino) != \
                (before.st_dev, before.st_ino):
            raise _Refuse(
                f"source changed during compaction: {src} "
                f"(engine still running?); refusing a torn "
                f"snapshot")
        return {
            "decisions": decisions, "drop_info": drop_info,
            "kept_n": kept_n, "dropped_n": dropped_n,
            "blank_n": blank_n, "damaged_n": damaged_n,
            "valid_kept": valid_kept, "dropped_b": dropped_b,
            "drop_by_type": drop_by_type,
            "keep_by_type": keep_by_type, "seq_seen": seq_seen,
            "digest": digest.digest(), "size": before.st_size,
            "identity": (before.st_dev, before.st_ino),
        }
    finally:
        os.close(fd)


def _write(src: Path, dst: Path, scan: dict) -> tuple[int, int]:
    """Pass 2: create DST, apply pass-1 decisions verbatim,
    re-hash the source.  Any divergence removes DST."""
    decisions = scan["decisions"]
    fd, dir_fd, tmp_name = _create_dst(dst)
    pads = 0
    written = 0
    last_byte = b""
    try:
        src_fd = _open_source(src)
        try:
            info = os.fstat(src_fd)
            if (info.st_dev, info.st_ino) != scan["identity"]:
                raise _Refuse(
                    f"source was replaced during compaction: {src}")
            digest = hashlib.sha256()
            read = 0
            idx = 0
            with os.fdopen(os.dup(src_fd), "rb") as fin, \
                    os.fdopen(os.dup(fd), "wb") as fout:
                while True:
                    line = fin.readline(_MAX_LINE_BYTES + 1)
                    if not line:
                        break
                    if idx >= len(decisions):
                        raise _Refuse(
                            f"source grew during compaction: {src}")
                    decision = decisions[idx]
                    idx += 1
                    if len(line) > _MAX_LINE_BYTES \
                            and not line.endswith(b"\n"):
                        while True:
                            digest.update(line)
                            read += len(line)
                            fout.write(line)
                            written += len(line)
                            last_byte = line[-1:]
                            if line.endswith(b"\n"):
                                break
                            line = fin.readline(1_000_000)
                            if not line:
                                break
                        continue
                    digest.update(line)
                    read += len(line)
                    if decision == _DROP:
                        # Always pad (journal7c): seq derives
                        # from the non-blank line count, so a
                        # dropped slot without a pad shrinks
                        # the seq space even when no record
                        # carries a seq field.
                        seq, typ = scan["drop_info"][idx - 1]
                        pad = {"type": "compaction_pad",
                               "dropped_type": typ}
                        if seq is not None:
                            pad = {"type": "compaction_pad",
                                   "seq": seq,
                                   "dropped_type": typ}
                        blob = (json.dumps(pad) + "\n").encode()
                        fout.write(blob)
                        written += len(blob)
                        last_byte = b"\n"
                        pads += 1
                    else:
                        fout.write(line)
                        written += len(line)
                        last_byte = line[-1:]
                if idx != len(decisions) or read != scan["size"] \
                        or digest.digest() != scan["digest"]:
                    raise _Refuse(
                        f"source changed during compaction: {src} "
                        f"(engine still running?); refusing a "
                        f"torn snapshot")
                if written and last_byte != b"\n":
                    # A final record without its newline reads
                    # as a torn tail to the next append, which
                    # truncates it: terminate it, keep it.
                    fout.write(b"\n")
                    written += 1
                fout.flush()
                os.fsync(fout.fileno())
        finally:
            os.close(src_fd)
        # Link DST into place only now that the temp is
        # complete and durable; os.link refuses to replace a
        # DST that appeared during the write.
        if dir_fd >= 0:
            os.link(tmp_name, dst.name, src_dir_fd=dir_fd,
                    dst_dir_fd=dir_fd)
        else:
            os.link(dst.parent / tmp_name, dst)
        _unlink_name(dst, tmp_name, fd, dir_fd)
        # The result name itself must survive a crash.
        if dir_fd >= 0:
            try:
                os.fsync(dir_fd)
            except OSError:
                pass
        return written, pads
    except BaseException:
        # A partial compact file must not stand as the result
        # (and block every rerun as "already exists"): remove
        # the temp, and DST too if the link already landed.
        _unlink_name(dst, tmp_name, fd, dir_fd)
        _unlink_name(dst, dst.name, fd, dir_fd)
        raise
    finally:
        os.close(fd)
        if dir_fd >= 0:
            os.close(dir_fd)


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

def main(argv: list[str] | None = None) -> int:
    # allow_abbrev=False: --keep/--cut are not --keep-days/
    # --cutoff; an abbreviated flag silently choosing a drop
    # window is a respelling, refused like every other.
    ap = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--keep-days", action=_OnceAction,
                    type=_keep_days_arg, default=None,
                    help="keep bulky types newer than this many days (default 3)")
    ap.add_argument("--cutoff", action=_OnceAction, default=None,
                    help="YYYY-MM-DD: bulky types strictly older than this are dropped")
    if argv is not None and type(argv) not in (list, tuple):
        # A set/generator argv has no operator order
        # (journal10c): SRC/DST must never swap by hash.
        ap.error("arguments must be a list of exact strings")
    if argv is not None and any(type(a) is not str for a in argv):
        ap.error("arguments must be exact strings")
    args, _code = _hostile_parse(ap, argv)
    if _code is not None:
        return _code
    if args.cutoff is not None and args.keep_days is not None:
        # One silently winning over the other drops records the
        # operator's other flag said to keep.
        print("--cutoff and --keep-days conflict; pass one")
        return 2
    if args.keep_days is None:
        args.keep_days = 3

    src, dst = Path(args.src), Path(args.dst)
    if _secret_shaped_path(src) or _secret_shaped_path(dst):
        # Never echo the name: the refusal itself would leak
        # the secret into operator logs (journal9c).
        print("source/destination name carries a secret; "
              "refusing")
        return 2
    if str(src).strip() in ("-", "--") \
            or str(dst).strip() in ("-", "--"):
        print("source/destination must not be dash")
        return 2
    _src_abs = src if src.is_absolute() else Path.cwd() / src
    if src.is_symlink() or any(
            a.is_symlink() for a in _src_abs.parents):
        # Reading through a link compacts a journal the
        # operator never named (scripts9c).
        print(f"source is/under a symlink: {src}")
        return 2
    if not src.is_file():
        print(f"source not found: {src}")
        return 2
    refusal = _dst_name_refusal(dst)
    if refusal:
        print(refusal)
        return 2
    dst_absolute = dst if dst.is_absolute() else Path.cwd() / dst
    if any(a.is_symlink() for a in dst_absolute.parents):
        # Writing through a symlinked ancestor creates the
        # compacted journal in the link target, not where the
        # operator named it.
        print(f"destination is under a symlinked ancestor: {dst}")
        return 2
    if os.path.lexists(dst):
        # lexists, not exists: a DANGLING symlink dst used to be
        # written through, creating its target.
        print(f"refusing to overwrite existing {dst}")
        return 2
    src_absolute = src if src.is_absolute() else Path.cwd() / src
    if dst_absolute.parent == src_absolute.parent and \
            _fold_word(dst_absolute.name) == \
            _fold_word(src_absolute.name):
        # A case-variant spelling is the source itself on a
        # case-insensitive filesystem (journal7c); refuse on
        # every platform, like the reserved-name spellings.
        print(f"destination is a case-variant of the source: {dst}")
        return 2
    if src.stat().st_size == 0:
        print(f"source is empty: {src}")
        return 2
    if not dst.parent.is_dir():
        print(f"destination directory not found: {dst.parent}")
        return 2
    if args.keep_days > 36525:
        # timedelta(days=10**18) overflowed as a traceback; a
        # century of keep-days is already beyond any journal.
        print(f"--keep-days implausibly large: {args.keep_days}")
        return 2
    if args.keep_days < 0:
        # A negative keep window puts the cutoff in the future and
        # drops bulky records from today — refuse, never guess.
        print(f"--keep-days must be >= 0, got {args.keep_days}")
        return 2
    if args.cutoff is not None:
        # The cutoff is compared lexically against record dates;
        # garbage ("abc", "9999-99-99", "") sorts after every
        # real date and would drop ALL bulky records, and an
        # empty cutoff used to fall back to the default window.
        # Only a real ISO calendar date is a cutoff.
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
                                args.cutoff):
                raise ValueError("not YYYY-MM-DD")
            cutoff = dt.date.fromisoformat(args.cutoff).isoformat()
        except ValueError:
            print(f"--cutoff must be a real YYYY-MM-DD date, "
                  f"got {args.cutoff!r}")
            return 2
    else:
        cutoff = (dt.datetime.now(dt.timezone.utc).date()
                  - dt.timedelta(days=args.keep_days)).isoformat()
    if cutoff > dt.datetime.now(dt.timezone.utc).date().isoformat():
        # A future cutoff drops today's (and future-dated) bulky
        # records — the same destruction a negative --keep-days
        # is refused for, spelled as a date.
        print(f"--cutoff {cutoff} is in the future; refusing")
        return 2

    total = src.stat().st_size
    print(f"source {src}  {total/1e6:,.0f} MB; dropping bulky types older than {cutoff}")
    t0 = time.monotonic()
    try:
        scan = _scan(src, cutoff, total)
        if scan["kept_n"] == 0 or scan["valid_kept"] == 0:
            # Blank/garbage-only source, or every record
            # droppable: an empty (or record-free) result
            # renamed over the journal erases it under a
            # "done" success.  Refuse all of them — before
            # DST is ever created.
            if scan["dropped_n"] and scan["kept_n"] == 0:
                print("every record is droppable; refusing to "
                      f"write an empty journal: {src}")
            elif scan["valid_kept"] == 0:
                print("source holds no valid records "
                      f"(blank/garbage lines only): {src}")
            else:
                print("source holds no records (blank lines "
                      f"only): {src}")
            return 2
        written, pads = _write(src, dst, scan)
    except _Refuse as exc:
        print(str(exc))
        return 2
    except OSError as exc:
        # A traceback rc1 is not an operator answer; the
        # refusal is rc2 with the reason, DST already removed.
        print(f"error: {exc}")
        return 2

    print(f"\ndone in {time.monotonic()-t0:.0f}s")
    print(f"kept    {scan['kept_n']:,} records  {written/1e6:,.1f} MB -> {dst}")
    print(f"dropped {scan['dropped_n']:,} records  {scan['dropped_b']/1e6:,.1f} MB")
    print(f"blank lines kept verbatim: {scan['blank_n']:,}")
    print(f"total lines written: "
          f"{scan['kept_n'] + scan['dropped_n'] + scan['blank_n']:,} "
          f"(kept + compaction_pad + blank)")
    if pads:
        print(f"compaction_pad records written: {pads:,} "
              f"(dropped seq slots preserved in position; "
              f"next seq unchanged)")
    if scan["damaged_n"]:
        print(f"WARNING: {scan['damaged_n']} damaged line"
              f"{'s' if scan['damaged_n'] != 1 else ''} kept "
              f"verbatim (not validated) — repair the journal; "
              f"compaction did not drop or launder them")
    print("dropped bytes by type (MB):",
          {k: round(v / 1e6, 1)
           for k, v in scan["drop_by_type"].most_common()})
    print("biggest kept types (MB):",
          {k: round(v / 1e6, 1)
           for k, v in scan["keep_by_type"].most_common(8)})
    print("\nOriginal untouched. Next: stop the engine, rename the original "
          "to an archive name, rename the compact file to mt5_journal.jsonl.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
