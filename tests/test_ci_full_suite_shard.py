"""Full-suite shard partition pins.

The bounded ci-evidence lane proves selected slices.  This lane's
contract is stronger: every test file in the repository belongs to
exactly one shard, with no exclusions, so full-suite CI cannot
silently shrink.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "ci_full_suite_shard", ROOT / "scripts" / "ci_full_suite_shard.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_partition_covers_every_test_file_exactly_once():
    files = MODULE.discover_test_files(ROOT)
    assert len(files) > 1000
    buckets = MODULE.partition(files, 8)
    flattened = [path for bucket in buckets for path in bucket]
    assert sorted(flattened) == files
    assert len(flattened) == len(set(flattened))
    assert all(buckets), [len(bucket) for bucket in buckets]


def test_partition_is_deterministic_and_balanced_enough():
    files = MODULE.discover_test_files(ROOT)
    first = MODULE.partition(files, 8)
    second = MODULE.partition(list(reversed(files)), 8)
    assert [sorted(bucket) for bucket in first] == [
        sorted(bucket) for bucket in second]
    counts = [len(bucket) for bucket in first]
    # Hash sharding is not load balancing by runtime; it only needs to
    # avoid a degenerate bucket.  Runtime balance is read from junit
    # durations in CI artifacts, not assumed here.
    assert min(counts) >= len(files) // 16
    assert max(counts) <= len(files) // 4


def test_manifest_names_no_exclusions_and_hashes_assignment():
    manifest = MODULE.build_manifest(ROOT, 8, 0)
    assert manifest["schema"] == "goldenswing-full-suite-shard/v1"
    assert manifest["exclusions"] == []
    assert manifest["shard_test_files"] == len(manifest["files"])
    assert sum(manifest["all_shard_counts"]) == manifest["total_test_files"]
    assert len(manifest["assignment_sha256"]) == 64
    again = MODULE.build_manifest(ROOT, 8, 0)
    assert again == manifest


def test_invalid_shard_is_refused():
    for shards, shard in [(0, 0), (8, -1), (8, 8)]:
        try:
            MODULE.build_manifest(ROOT, shards, shard)
        except ValueError:
            pass
        else:
            raise AssertionError((shards, shard))


def test_workflow_runs_all_eight_shards_without_fail_fast():
    workflow = (ROOT / ".github" / "workflows" / "full-suite.yml").read_text(
        encoding="utf-8")
    assert "shard: [0, 1, 2, 3, 4, 5, 6, 7]" in workflow
    assert "fail-fast: false" in workflow
    assert "scripts/ci_full_suite_shard.py" in workflow
    assert "--run" in workflow
    assert "if: always()" in workflow
    assert "contents: read" in workflow


def test_manifest_build_identity_and_shrinking_args_refused():
    manifest = MODULE.build_manifest(ROOT, 8, 0, build_sha="b8e65701")
    assert manifest["build_sha"] == "b8e65701"
    assert manifest["build_identity_status"] == "configured"
    assert MODULE.build_manifest(ROOT, 8, 0)[
        "build_identity_status"] == "unconfigured"
    for kwargs, code in [
            ({"build_sha": "secret-shaped!!"}, "bad_input:build_sha"),
            ({"expected_build_sha": "b8e65701"}, "build_sha_unconfigured"),
            ({"build_sha": "b8e65701",
              "expected_build_sha": "deadbeef"}, "build_sha_mismatch")]:
        try:
            MODULE.build_manifest(ROOT, 8, 0, **kwargs)
        except ValueError as exc:
            assert str(exc) == code
            assert "secret" not in str(exc)
        else:
            raise AssertionError(kwargs)
    for bad in (["-k", "x"], ["--deselect=x"], ["--collect-only"],
                ["-o", "addopts=-k x"], ["tests/test_a.py"]):
        try:
            MODULE.validate_pytest_args(bad)
        except ValueError as exc:
            assert str(exc) == "bad_input:pytest_args"
        else:
            raise AssertionError(bad)
