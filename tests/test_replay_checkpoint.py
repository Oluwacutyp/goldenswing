"""Checkpoint / resume for the refusal-split replay.

Covers the manifest lifecycle (write -> read -> validate), the
invalid-checkpoint cases (params mismatch, corrupt pickle, missing
ckpt dir, short journal, torn last kept line), journal truncation
and tmpdir-file restore -- the primitives `resume_checkpoint`
composes.  The full runner snapshot/restore roundtrip is proven by
the 2-day identity proof (A vs kill+resume B), not here: building a
real MT5Runner needs the production data files.
"""
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from replay_checkpoint import (
    CheckpointError,
    _journal_last_line_parses,
    _restore_tmpdir_files,
    _truncate_journal,
    journal_line_count,
    read_checkpoint,
    remove_checkpoint_files,
    wipe_tmpdir,
    write_checkpoint,
)

PARAMS = {"start": "2026-09-11", "days": 2, "frame_bars": 400,
          "no_reader": False}


def _journal(tmp: Path, n: int) -> Path:
    p = tmp / "mt5_journal.jsonl"
    with p.open("w") as fh:
        for i in range(n):
            fh.write(json.dumps({"seq": i, "type": "note"}) + "\n")
    return p


def _bundle(**over):
    b = {
        "format": 1,
        "params": dict(PARAMS),
        "next_index": 96,
        "next_day": "2026-09-12",
        "journal_lines": 3,
        "wall_time": 1780000000.0,
        "feed_now": None,
        "runner_state": {},
        "sub": {},
        "skipped": [],
        "script_state": {},
    }
    b.update(over)
    return b


def _setup(tmp: Path, journal_lines: int = 3) -> Path:
    (tmp / "scenario_book.json").write_text('{"live": 1}')
    (tmp / "mt5_risk.json").write_text('{"day": "2026-09-11"}')
    return _journal(tmp, journal_lines)


def test_write_then_read_roundtrip(tmp_path):
    _setup(tmp_path)
    manifest = write_checkpoint(tmp_path, _bundle())
    assert manifest["next_day"] == "2026-09-12"
    assert manifest["next_index"] == 96
    assert (tmp_path / "checkpoint_2026-09-12.pkl").exists()
    assert (tmp_path / "ckpt_files_2026-09-12").is_dir()
    found = read_checkpoint(tmp_path, PARAMS)
    assert found is not None
    assert found["manifest"]["next_day"] == "2026-09-12"
    assert found["bundle"]["journal_lines"] == 3
    # The ckpt dir holds the state files, never the journal/manifest.
    ckpt = tmp_path / "ckpt_files_2026-09-12"
    assert (ckpt / "scenario_book.json").exists()
    assert not (ckpt / "mt5_journal.jsonl").exists()
    assert not (ckpt / "checkpoint.json").exists()


def test_read_absent_when_no_manifest(tmp_path):
    _setup(tmp_path)
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_params_mismatch_is_absent(tmp_path):
    _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle())
    other = dict(PARAMS, days=10)
    assert read_checkpoint(tmp_path, other) is None
    other_start = dict(PARAMS, start="2026-09-21")
    assert read_checkpoint(tmp_path, other_start) is None


def test_corrupt_pickle_is_absent(tmp_path):
    _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle())
    pkl = tmp_path / "checkpoint_2026-09-12.pkl"
    data = bytearray(pkl.read_bytes())
    data[len(data) // 2] ^= 0xFF
    pkl.write_bytes(bytes(data))
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_missing_ckpt_dir_is_absent(tmp_path):
    _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle())
    import shutil

    shutil.rmtree(tmp_path / "ckpt_files_2026-09-12")
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_short_journal_is_absent(tmp_path):
    _setup(tmp_path, journal_lines=2)
    write_checkpoint(tmp_path, _bundle(journal_lines=3))
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_torn_last_kept_line_is_absent(tmp_path):
    p = _setup(tmp_path, journal_lines=3)
    write_checkpoint(tmp_path, _bundle(journal_lines=3))
    # Simulate a kill tearing the line being appended at kill time:
    # the 3rd (last kept) line is now partial JSON.
    lines = p.read_text().splitlines(keepends=True)
    lines[2] = '{"seq": 2, "type": "no'
    p.write_text("".join(lines))
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_extra_lines_beyond_checkpoint_are_fine(tmp_path):
    # The partial day's records sit beyond the manifest count; the
    # checkpoint is still valid (resume truncates them away).
    _setup(tmp_path, journal_lines=10)
    write_checkpoint(tmp_path, _bundle(journal_lines=3))
    found = read_checkpoint(tmp_path, PARAMS)
    assert found is not None


def test_truncate_journal_removes_partial_day(tmp_path):
    p = _journal(tmp_path, 10)
    _truncate_journal(p, 3)
    assert journal_line_count(p) == 3
    assert json.loads(p.read_text().splitlines()[-1])["seq"] == 2
    # Truncating to the current count is a no-op.
    _truncate_journal(p, 3)
    assert journal_line_count(p) == 3


def test_truncate_journal_refuses_short_file(tmp_path):
    p = _journal(tmp_path, 2)
    with pytest.raises(CheckpointError):
        _truncate_journal(p, 3)


def test_journal_last_line_parses(tmp_path):
    p = _journal(tmp_path, 3)
    assert _journal_last_line_parses(p, 3) is True
    assert _journal_last_line_parses(p, 0) is True
    lines = p.read_text().splitlines(keepends=True)
    lines[2] = '{"seq": 2, "type": "no'
    p.write_text("".join(lines))
    assert _journal_last_line_parses(p, 3) is False


def test_restore_tmpdir_files(tmp_path):
    _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle())
    ckpt = tmp_path / "ckpt_files_2026-09-12"
    # Mutate the live files (as the partial day would), then restore.
    (tmp_path / "scenario_book.json").write_text('{"live": 99}')
    (tmp_path / "mt5_risk.json").write_text('{"day": "2026-09-12"}')
    _restore_tmpdir_files(tmp_path, ckpt)
    assert (tmp_path / "scenario_book.json").read_text() == '{"live": 1}'
    assert (tmp_path / "mt5_risk.json").read_text() == '{"day": "2026-09-11"}'


def test_second_checkpoint_supersedes_first(tmp_path):
    p = _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle(next_day="2026-09-12"))
    (tmp_path / "scenario_book.json").write_text('{"live": 2}')
    with p.open("a") as fh:
        for i in range(3, 6):
            fh.write(json.dumps({"seq": i, "type": "note"}) + "\n")
    write_checkpoint(tmp_path, _bundle(next_day="2026-09-13",
                                       next_index=192,
                                       journal_lines=6))
    assert not (tmp_path / "checkpoint_2026-09-12.pkl").exists()
    assert not (tmp_path / "ckpt_files_2026-09-12").exists()
    found = read_checkpoint(tmp_path, PARAMS)
    assert found is not None
    assert found["manifest"]["next_day"] == "2026-09-13"
    assert found["manifest"]["next_index"] == 192


def test_remove_checkpoint_files(tmp_path):
    _setup(tmp_path)
    write_checkpoint(tmp_path, _bundle())
    remove_checkpoint_files(tmp_path)
    assert not (tmp_path / "checkpoint.json").exists()
    assert not list(tmp_path.glob("checkpoint_*.pkl"))
    assert not list(tmp_path.glob("ckpt_files_*"))
    assert read_checkpoint(tmp_path, PARAMS) is None


def test_wipe_tmpdir_removes_everything(tmp_path):
    # The files _clean_state misses (tick CSVs, regime_state.json)
    # must go too: a stale tick CSV from a previous window in a
    # reused tmpdir contaminates a fresh run.
    (tmp_path / "mt5_ticks_20260911.csv").write_text("stale")
    (tmp_path / "regime_state.json").write_text("{}")
    (tmp_path / "mt5_journal.jsonl").write_text("{}\n")
    (tmp_path / "checkpoint.json").write_text("{}")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "x").write_text("x")
    wipe_tmpdir(tmp_path)
    assert list(tmp_path.iterdir()) == []
    assert tmp_path.is_dir()
