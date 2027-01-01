"""Hostile argv/library guards for ci_full_suite_shard."""
import importlib.util
import io
import contextlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "ci_shard_hostile", ROOT / "scripts" / "ci_full_suite_shard.py")
MODULE = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = MODULE
_spec.loader.exec_module(MODULE)


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            rc = MODULE.main(argv)
    except SystemExit as exc:
        rc = exc.code
    return rc, out.getvalue(), err.getvalue()


def test_help_junk_and_unknown_never_echo_or_succeed():
    rc, out, err = _run(["--help", "SECRETJUNK"])
    assert rc == 2 and "SECRETJUNK" not in out + err
    rc, out, err = _run(["--bogus=SECRETJUNK", "--shard", "0"])
    assert rc == 2 and "SECRETJUNK" not in out + err
    rc, out, err = _run(["--manif", "x.json", "--shard", "0"])
    assert rc == 2


def test_duplicate_and_nonstr_argv_refused():
    rc, out, err = _run(
        ["--shard", "0", "--shard", "1", "--root", str(ROOT)])
    assert rc == 2
    rc, out, err = _run([123])
    assert rc == 2
    rc, out, err = _run(["--shard", "0", "--run", "--run"])
    assert rc == 2


def test_huge_or_bool_shards_named_not_allocated():
    for shards in (10 ** 9, True, "8", 0, -1, 1025):
        try:
            MODULE.partition(["tests/test_a.py"], shards)
        except ValueError:
            pass
        else:
            raise AssertionError(shards)
    rc, out, err = _run(
        ["--shard", "0", "--shards", "100000000",
         "--root", str(ROOT)])
    assert rc == 2


def test_unwritable_manifest_named_refusal():
    rc, out, err = _run(
        ["--shard", "0", "--shards", "1", "--root", str(ROOT),
         "--manifest", "/proc/nope/x.json"])
    assert rc == 2
