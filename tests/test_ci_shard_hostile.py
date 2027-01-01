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


def test_vacuous_or_destructive_pytest_args_refused():
    bad = [
        "--setup-only", "--setup-plan", "--setup-show",
        "--fixtures", "--fixtures-per-test", "--markers",
        "--trace-config", "--version", "-V", "--help", "-h",
        "--cache-show", "--cache-clear", "-c", "--config-file",
        "-cevil.ini", "-qh", "--stepwise", "--sw",
        "--stepwise-skip", "--sw-skip", "--basetemp=/tmp/x",
        "--log-file=/tmp/x", "--junitxml=/tmp/x",
        "--result-log=/tmp/x", "--pdb", "--trace",
        "--looponfail", "-f",
    ]
    for arg in bad:
        try:
            MODULE.validate_pytest_args([arg])
        except ValueError:
            pass
        else:
            raise AssertionError(arg)
    for arg in ("-q", "--tb=short", "--durations=5", "-rA"):
        assert MODULE.validate_pytest_args([arg]) == [arg]
    rc, out, err = _run(
        ["--shard", "0", "--shards", "1", "--root", str(ROOT),
         "--pytest-arg=--setup-only"])
    assert rc == 2


def test_manifest_junit_never_overwrite_tests_or_each_other(tmp_path=None):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "tests").mkdir()
        test_file = root / "tests" / "test_a.py"
        test_file.write_text("def test_a():\n    assert False\n")
        base = ["--root", str(root), "--shards", "1", "--shard", "0"]
        # Direct, symlink and hardlink aliases of a discovered
        # test file: refused, bytes unchanged.
        link = root / "link.json"
        link.symlink_to(test_file)
        hard = root / "hard.json"
        try:
            hard.hardlink_to(test_file)
        except (AttributeError, OSError):
            hard = None
        for target in (test_file, link, hard):
            if target is None:
                continue
            rc, out, err = _run(base + ["--manifest", str(target)])
            assert rc == 2, target
            assert "assert False" in test_file.read_text()
        # A fresh tests/**/test_*.py manifest would pollute the
        # next discovery; refused and never created.
        fresh = root / "tests" / "test_new.py"
        rc, out, err = _run(base + ["--manifest", str(fresh)])
        assert rc == 2 and not fresh.exists()
        # JUnit aliasing the manifest or a test file destroys
        # evidence; refused before anything is written.
        man = root / "man.json"
        rc, out, err = _run(
            base + ["--manifest", str(man), "--junit", str(man)])
        assert rc == 2 and not man.exists()
        rc, out, err = _run(base + ["--junit", str(test_file)])
        assert rc == 2
        assert "assert False" in test_file.read_text()
        # Benign manifest outside tests/ still works.
        rc, out, err = _run(base + ["--manifest", str(man)])
        assert rc == 0 and man.exists()
