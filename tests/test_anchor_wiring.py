"""Anchor wiring: journal epochs actually anchored on the live path.

The deterministic journal is the journal the runner dual-writes
decision-critical frames to; DeterministicRuntime is its epoch path.
These tests prove anchoring runs there (not just in anchor.py unit
tests), resumes across restart without duplicating epochs, and that
anchoring failure is named without ever blocking or corrupting the
journal.
"""
import json
import zipfile

import pytest

from goldenswing.alerts.commands import (
    CommandContext,
    StateBundleError,
    build_state_bundle,
)
from goldenswing.engine.runtime import DeterministicRuntime
from goldenswing.execution.learning import TradeJournal
from goldenswing.live.anchor import AnchorStore

SECRET = b"test-secret-32-bytes-long-xxxx"


def _runtime(tmp_path, epoch_frames=4):
    return DeterministicRuntime(tmp_path / "deterministic", secret=SECRET,
                                anchor_epoch_frames=epoch_frames)


def test_full_epoch_anchored_on_real_append_path(tmp_path):
    rt = _runtime(tmp_path)
    rt.begin_live()  # force-anchors reconciliation_complete frame (seq 1)
    for i in range(4):
        meta = rt.journal_event("trade_opened", {"ticket": i})
        assert meta is not None
    # head=5: begin_live remainder epoch (1,1) + one full epoch of 4
    # anchored by the append path itself when it filled
    st = rt.anchor_status()
    assert st["epochs"] == 2
    assert st["anchored_through"] == 5
    assert st["pending_frames"] == 0
    assert st["error"] is None and st["halted"] is False
    assert "fully covered" in st["verdict"]
    # Anchor log on disk verifies (structure + signatures) and the
    # published copy carries the same epoch.
    store = AnchorStore(str(rt.data_dir / "anchors.jsonl"),
                        signer=rt.anchor_store.signer)
    ok, reason = store.verify_chain()
    assert ok, reason
    rec = store.records()[-1]
    assert (rec["journal_from"], rec["journal_to"]) == (2, 5)
    assert rec["leaf_count"] == 4
    published = (rt.data_dir / "anchor_publish" / "local"
                 / "epochs.jsonl").read_text().strip().splitlines()
    assert json.loads(published[-1])["epoch_root"] == rec["epoch_root"]
    # status() carries the anchor block for /health + deterministic_status
    assert rt.status()["anchor"]["epochs"] == 2


def test_remainder_anchored_on_snapshot_and_resume_no_duplicates(tmp_path):
    rt = _runtime(tmp_path)
    rt.begin_live()
    for i in range(6):
        rt.journal_event("evt", {"i": i})
    # head=7: epochs (1,1)+(2,5) anchored, 2 pending
    assert rt.anchor_status()["pending_frames"] == 2
    rt.snapshot()  # checkpoint anchors the remainder
    st = rt.anchor_status()
    assert st["epochs"] == 3 and st["anchored_through"] == 7
    assert st["pending_frames"] == 0

    # Restart: watermark resumes from the signed log, nothing re-anchored.
    rt2 = _runtime(tmp_path)
    st2 = rt2.anchor_status()
    assert st2["epochs"] == 3 and st2["anchored_through"] == 7
    assert st2["error"] is None and st2["halted"] is False
    rt2.begin_live()  # appends reconciliation frame seq 8, force-anchors it
    st2 = rt2.anchor_status()
    assert st2["epochs"] == 4 and st2["anchored_through"] == 8
    ok, reason = rt2.anchor_store.verify_chain()
    assert ok, reason
    ranges = [(r["journal_from"], r["journal_to"])
              for r in rt2.anchor_store.records()]
    assert ranges == [(1, 1), (2, 5), (6, 7), (8, 8)]


def test_anchoring_failure_named_and_never_blocks_journal(tmp_path):
    rt = _runtime(tmp_path, epoch_frames=2)
    rt.begin_live()
    # Break the anchor log path: a directory where the file belongs.
    anchor_path = rt.data_dir / "anchors.jsonl"
    if anchor_path.exists():
        anchor_path.unlink()
    anchor_path.mkdir()
    head_before = rt.journal.head
    rt.journal_event("trade_opened", {"ticket": 0})
    meta = rt.journal_event("trade_opened", {"ticket": 1})
    # Trading path unaffected: frame committed, journal verifies.
    assert meta is not None and meta["seq"] == head_before + 2
    assert rt.journal.verify() is True
    st = rt.anchor_status()
    assert st["error"] is not None and "anchoring failed" in st["error"]
    assert st["failures"] >= 1
    assert "FAILING" in st["verdict"]
    # More frames still commit while anchoring keeps failing loudly.
    assert rt.journal_event("trade_closed", {"ticket": 1}) is not None
    assert rt.journal.verify() is True


def test_broken_anchor_chain_halts_anchoring_not_trading(tmp_path):
    rt = _runtime(tmp_path)
    rt.begin_live()
    for i in range(4):
        rt.journal_event("evt", {"i": i})
    assert rt.anchor_status()["epochs"] == 2
    # Tamper with the anchored leaf history.
    path = rt.data_dir / "anchors.jsonl"
    lines = path.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["leaves"][0] = "00" * 32
    lines[0] = json.dumps(rec)
    path.write_text("\n".join(lines) + "\n")

    rt2 = _runtime(tmp_path)
    st = rt2.anchor_status()
    assert st["halted"] is True
    assert "HALTED" in st["verdict"]
    assert "broken" in st["error"]
    # Journal appends still work; no epoch is appended onto the
    # broken chain (that would launder the tamper).
    assert rt2.journal_event("evt", {"i": 99}) is not None
    assert rt2.journal.verify() is True
    assert len(path.read_text().strip().splitlines()) == 2


def test_journal_rewrite_after_anchoring_detected_at_startup(tmp_path):
    rt = _runtime(tmp_path)
    rt.begin_live()
    for i in range(4):
        rt.journal_event("evt", {"i": i})
    assert rt.anchor_status()["anchored_through"] == 5
    # Rewrite history: a fresh journal with different frames, same
    # length — its chain heads no longer match the anchored leaves.
    (rt.data_dir / "deterministic.gsj").unlink()
    rt2 = _runtime(tmp_path)
    for i in range(5):
        rt2.journal_event("forged", {"i": i})
    rt3 = _runtime(tmp_path)
    st = rt3.anchor_status()
    assert st["halted"] is True
    assert "do not match journal frames" in st["error"]


def test_state_bundle_carries_and_verifies_anchors(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    journal = TradeJournal(data_dir / "trade_journal.jsonl")
    journal.log_note("boot")
    rt = DeterministicRuntime(data_dir / "deterministic", secret=SECRET,
                              anchor_epoch_frames=2)
    rt.begin_live()
    rt.journal_event("trade_opened", {"ticket": 7})
    rt.journal_event("trade_opened", {"ticket": 8})
    assert rt.anchor_status()["epochs"] >= 1
    ctx = CommandContext(journal=journal,
                         journal_path=data_dir / "trade_journal.jsonl",
                         reports_dir=tmp_path / "reports",
                         deterministic=rt)
    zip_path, manifest = build_state_bundle(ctx)
    assert manifest["anchor_epochs"] >= 1
    assert manifest["anchor_journal_through"] >= 2
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        assert "deterministic/anchors.jsonl" in names
        assert "deterministic/anchor_publish/local/epochs.jsonl" in names
        assert not any("engine_secret" in n for n in names)
        assert "journal anchors:" in zf.read("STATE.md").decode()

    # A tampered anchor chain refuses the export, named.
    path = data_dir / "deterministic" / "anchors.jsonl"
    lines = path.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["epoch_root"] = "ff" * 32
    lines[0] = json.dumps(rec)
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(StateBundleError, match="anchor chain"):
        build_state_bundle(ctx)
