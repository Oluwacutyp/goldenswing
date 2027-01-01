#!/usr/bin/env python3
"""Deterministic full-suite CI sharding.

Every ``tests/**/test_*.py`` file is assigned to exactly one shard by
SHA-256 of its repository-relative POSIX path.  There is no exclusion
list: a file that cannot collect or pass must fail its shard loudly
instead of disappearing from CI evidence.

The manifest is deterministic (no timestamps) so two runs over the
same tree produce byte-identical shard assignments and an assignment
hash reviewers can compare across heads.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import json
import stat
import subprocess
import sys
from pathlib import Path

SCHEMA = "goldenswing-full-suite-shard/v1"
BUILD_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_SHRINKING_LONG = {
    "--collect-only", "--co", "--deselect", "--ignore",
    "--ignore-glob", "--last-failed", "--lf", "--exitfirst",
    "--maxfail", "--override-ini", "--rootdir", "--confcutdir",
    # Informational / setup-only doors exit 0 without running
    # a single test: a vacuous green shard.
    "--setup-only", "--setup-plan", "--setup-show",
    "--fixtures", "--fixtures-per-test", "--markers",
    "--trace-config", "--version", "--help",
    "--cache-show", "--cache-clear",
    # A foreign config can smuggle shrinking addopts back in.
    "--config-file",
    # Stepwise stops the population at the first failure.
    "--stepwise", "--sw", "--stepwise-skip", "--sw-skip",
    # Output doors that overwrite or delete paths on disk
    # (--basetemp removes its directory if it exists).
    "--basetemp", "--log-file", "--junitxml", "--result-log",
    # Interactive / rerun-forever doors never finish a shard.
    "--pdb", "--pdbcls", "--trace", "--looponfail",
}
_SHRINKING_SHORT = set("kmxopchVf")


def validate_build_sha(value: object) -> tuple[str | None, str]:
    if value is None or value == "":
        return None, "unconfigured"
    if not isinstance(value, str) or not BUILD_SHA_RE.fullmatch(value):
        raise ValueError("bad_input:build_sha")
    return value, "configured"


def validate_pytest_args(args: list[str]) -> list[str]:
    """Refuse args that shrink the full-suite population; no echo."""
    out = list(args)
    for arg in out:
        if not isinstance(arg, str) or not arg.startswith("-") or arg == "-":
            raise ValueError("bad_input:pytest_args")
        name = arg.split("=", 1)[0]
        if name in _SHRINKING_LONG:
            raise ValueError("bad_input:pytest_args")
        if not name.startswith("--") and any(
                ch in _SHRINKING_SHORT for ch in name[1:]):
            raise ValueError("bad_input:pytest_args")
    return out


def discover_test_files(root: Path) -> list[str]:
    tests = root / "tests"
    if not tests.is_dir():
        raise ValueError("bad_input:root")
    return sorted(
        path.relative_to(root).as_posix()
        for path in tests.rglob("test_*.py")
        if path.is_file()
    )


MAX_SHARDS = 1024


def _shards_ok(shards: object) -> bool:
    return type(shards) is int and 1 <= shards <= MAX_SHARDS


def shard_index(path: str, shards: int) -> int:
    if not _shards_ok(shards):
        raise ValueError("bad_input:shards")
    digest = hashlib.sha256(path.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") % shards


def partition(files: list[str], shards: int) -> list[list[str]]:
    if not _shards_ok(shards):
        raise ValueError("bad_input:shards")
    buckets: list[list[str]] = [[] for _ in range(shards)]
    for path in files:
        buckets[shard_index(path, shards)].append(path)
    return buckets


def assignment_hash(buckets: list[list[str]]) -> str:
    lines = [
        f"{index}:{path}"
        for index, bucket in enumerate(buckets)
        for path in bucket
    ]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def build_manifest(root: Path, shards: int, shard: int,
                   build_sha: str | None = None,
                   expected_build_sha: str | None = None) -> dict:
    build_sha, build_status = validate_build_sha(build_sha)
    expected, _ = validate_build_sha(expected_build_sha)
    if expected is not None:
        if build_sha is None:
            raise ValueError("build_sha_unconfigured")
        if not (build_sha.startswith(expected)
                or expected.startswith(build_sha)):
            raise ValueError("build_sha_mismatch")
    if not _shards_ok(shards):
        raise ValueError("bad_input:shards")
    if type(shard) is not int or not 0 <= shard < shards:
        raise ValueError("bad_input:shard")
    files = discover_test_files(root)
    if not files:
        raise ValueError("no tests/**/test_*.py files discovered")
    buckets = partition(files, shards)
    selected = buckets[shard]
    if not selected:
        raise ValueError("bad_input:shard_empty")
    return {
        "schema": SCHEMA,
        "build_sha": build_sha,
        "build_identity_status": build_status,
        "shards": shards,
        "shard": shard,
        "total_test_files": len(files),
        "shard_test_files": len(selected),
        "all_shard_counts": [len(bucket) for bucket in buckets],
        "assignment_sha256": assignment_hash(buckets),
        "files": selected,
        "exclusions": [],
    }


def _aliases(left: Path, right: Path) -> bool:
    """True when two paths name one file (symlink/hardlink)."""
    try:
        if left.resolve() == right.resolve():
            return True
    except OSError:
        pass
    try:
        return left.exists() and right.exists() \
            and os.path.samefile(left, right)
    except OSError:
        return False


def _hits_test_tree(target: Path, root: Path,
                    test_files: list[str]) -> bool:
    """Manifest/JUnit must never overwrite a test file, nor
    create a fresh tests/**/test_*.py that pollutes the next
    discovery with JSON/XML bytes."""
    for rel in test_files:
        if _aliases(target, root / rel):
            return True
    try:
        rel = target.resolve().relative_to(root)
    except (OSError, ValueError):
        return False
    return len(rel.parts) >= 2 and rel.parts[0] == "tests" \
        and rel.name.startswith("test_") \
        and rel.name.endswith(".py")


def _write_refused(path, protected=()):
    """True when writing path could truncate through a link.

    hostile30: these were the last bare write_text tails -- a
    symlinked/hardlinked --out overwrote its victim, an --out
    aliasing an input artifact destroyed the evidence just
    read, a symlinked parent redirected the write, and a FIFO
    would block forever. Refuse all of those, named.
    """
    try:
        if path.is_symlink():
            return True
        if any(parent.is_symlink()
               for parent in path.absolute().parents):
            return True
        if path.exists():
            if not path.is_file() \
                    or path.stat().st_nlink > 1:
                return True
        for other in protected:
            if other is None:
                continue
            other = Path(other)
            try:
                if path.resolve() == other.resolve():
                    return True
            except OSError:
                pass
            try:
                if path.exists() and other.exists() \
                        and os.path.samefile(path, other):
                    return True
            except OSError:
                pass
    except OSError:
        return True
    return False


def _write_text_exact(path, text):
    """write_text that cannot follow a swapped-in symlink."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                 | getattr(os, "O_NOFOLLOW", 0), 0o666)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise OSError("output_refused")
        with os.fdopen(fd, "w", encoding="utf-8",
                       newline="\n") as fh:
            fd = None
            fh.write(text)
    finally:
        if fd is not None:
            os.close(fd)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed.
        named = message if re.fullmatch(
            r"[a-z][a-z0-9_:]*", message or "") else "bad_input"
        print(f"usage: {named}", file=sys.stderr)
        raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print("usage: bad_input", file=sys.stderr)
        return 2
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    if tokens in (["-h"], ["--help"]):
        _Parser(description=__doc__).print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    seen = set()
    for tok in tokens:
        if tok.startswith("--"):
            name = tok[2:].split("=", 1)[0]
            if name != "pytest-arg":
                if name in seen:
                    print("usage: bad_input", file=sys.stderr)
                    return 2
                seen.add(name)
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--shards", type=int, default=8)
    parser.add_argument("--shard", type=int, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--junit", type=Path)
    parser.add_argument("--run", action="store_true",
                        help="run pytest on this shard after writing manifest")
    parser.add_argument("--build-sha",
                        default=os.environ.get("GS_BUILD_SHA"))
    parser.add_argument("--expected-build-sha")
    parser.add_argument("--pytest-arg", action="append", default=[],
                        help="extra pytest argument (repeatable)")
    args = parser.parse_args(tokens)

    root = args.root.resolve()
    try:
        validate_pytest_args(args.pytest_arg)
        manifest = build_manifest(
            root, args.shards, args.shard,
            build_sha=args.build_sha,
            expected_build_sha=args.expected_build_sha)
        test_files = discover_test_files(root)
        if args.manifest is not None and _hits_test_tree(
                args.manifest, root, test_files):
            raise ValueError("bad_input:manifest")
        if args.junit is not None and (
                _hits_test_tree(args.junit, root, test_files)
                or (args.manifest is not None
                    and _aliases(args.junit, args.manifest))):
            raise ValueError("bad_input:junit")
    except ValueError as exc:
        # Named refusal only; garbage values are never echoed.
        parser.error(str(exc))

    if args.manifest:
        try:
            if _write_refused(args.manifest,
                              protected=(args.junit,)):
                raise OSError("output_refused")
            args.manifest.parent.mkdir(parents=True, exist_ok=True)
            if _write_refused(args.manifest,
                              protected=(args.junit,)):
                raise OSError("output_refused")
            _write_text_exact(
                args.manifest,
                json.dumps(manifest, indent=2, sort_keys=True)
                + "\n")
        except OSError:
            print("usage: manifest_unwritable", file=sys.stderr)
            return 2
    print(
        f"full-suite shard {args.shard}/{args.shards}: "
        f"{manifest['shard_test_files']}/{manifest['total_test_files']} files, "
        f"assignment {manifest['assignment_sha256']}"
    )
    if not args.run:
        for path in manifest["files"]:
            print(path)
        return 0

    command = [
        sys.executable, "-m", "pytest", "-q",
        "--durations=25",
        *args.pytest_arg,
        *manifest["files"],
    ]
    if args.junit:
        try:
            if _write_refused(args.junit,
                              protected=(args.manifest,)):
                raise OSError("output_refused")
            args.junit.parent.mkdir(parents=True, exist_ok=True)
            if _write_refused(args.junit,
                              protected=(args.manifest,)):
                raise OSError("output_refused")
        except OSError:
            print("usage: junit_unwritable", file=sys.stderr)
            return 2
        command.append(f"--junitxml={args.junit}")
    print("+", " ".join(command), flush=True)
    return subprocess.run(command, cwd=args.root).returncode


if __name__ == "__main__":
    raise SystemExit(main())
