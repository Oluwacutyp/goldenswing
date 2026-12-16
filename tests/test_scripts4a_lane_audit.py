"""scripts4 slice A1 audit: degenerate-input honesty for the
export/bundle surfaces (learning join, harvest/statebundle zip
writers, export_fx, desk bundle, journal slice)."""
from __future__ import annotations

import hashlib
import json
import struct
import zipfile
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.alerts.commands import (
    CommandContext,
    StateBundleError,
    build_harvest_bundle,
    build_state_bundle,
    build_zip_bundle,
    write_journal_slice,
)
from goldenswing.alerts.desk_bundle import _valid_png, build_desk_bundle
from goldenswing.execution.learning import _join_open_close
from goldenswing.execution.mt5_commands import (
    ExportAllError,
    build_export_fx,
    build_mt5_harvest_bundle,
)

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def _ctx(data: Path, reports: Path) -> CommandContext:
    return CommandContext(journal_path=data / "mt5_journal.jsonl",
                          reports_dir=reports)


# ---------------------------------------------------------- (1) r_net
@pytest.mark.parametrize("close", [{}, {"r_net": None},
                                   {"r_net": float("nan")},
                                   {"r_net": float("inf")},
                                   {"r_net": True}, {"r_net": "2.5"}])
def test_join_unknown_r_is_none_not_fabricated_zero(close):
    t = _join_open_close({"playbook": "pb", "direction": 1},
                         {"type": "close", **close})
    assert t["r_net"] is None


def test_join_known_r_passes_through():
    t = _join_open_close({}, {"r_net": -1.5})
    assert t["r_net"] == -1.5


def test_backtest_exporter_counts_and_excludes_unknown_r(tmp_path):
    from goldenswing.alerts.commands import (
        _backtest_rows_from_journal,
        build_backtest_export_result,
    )

    class J:
        def iter_records(self):
            yield {"type": "open", "alert_id": "1",
                   "playbook": "pb", "direction": 1}
            yield {"type": "close", "alert_id": "1"}  # r unknown
            yield {"type": "open", "alert_id": "2",
                   "playbook": "pb", "direction": 1}
            yield {"type": "close", "alert_id": "2", "r_net": 2.0,
                   "pnl_money": 20.0}

    ctx = CommandContext(journal=J(), reports_dir=tmp_path)
    rows = _backtest_rows_from_journal(ctx)
    assert [r["r_net"] for r in rows] == [2.0]
    result = build_backtest_export_result(ctx)
    assert result.document is not None
    assert "1" in result.caption and "unknown" in result.caption.lower()


def test_backtest_exporter_refuses_all_unknown_r(tmp_path):
    from goldenswing.alerts.commands import build_backtest_export_result

    class J:
        def iter_records(self):
            yield {"type": "open", "alert_id": "1", "direction": 1}
            yield {"type": "close", "alert_id": "1"}

    ctx = CommandContext(journal=J(), reports_dir=tmp_path)
    result = build_backtest_export_result(ctx)
    assert result.document is None
    assert "unknown" in result.text.lower()


# ------------------------------------------- (2)(3)(8) statebundle
def test_statebundle_skips_symlinked_state_file(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    secret = tmp_path / "secret.txt"
    secret.write_text('{"token":"SECRET-TOKEN-123"}')
    (data / "risk_state.json").symlink_to(secret)
    zp, man = build_state_bundle(_ctx(data, tmp_path / "rep"))
    with zipfile.ZipFile(zp) as z:
        assert "risk_state.json" not in z.namelist()
        assert b"SECRET" not in b"".join(
            z.read(n) for n in z.namelist())
    assert any("risk_state" in s["arcname"]
               for s in man.get("skipped", []))


def test_statebundle_refuses_symlinked_journal(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    real = tmp_path / "real.jsonl"
    real.write_text('{"type":"note"}\n')
    (data / "mt5_journal.jsonl").symlink_to(real)
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, tmp_path / "rep"))


def test_statebundle_refuses_symlinked_ancestor_dir(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    real_paper = tmp_path / "real_paper"; real_paper.mkdir()
    (real_paper / "paper.json").write_text('{"token":"SECRET"}')
    (data / "paper_state").symlink_to(real_paper,
                                      target_is_directory=True)
    zp, _man = build_state_bundle(_ctx(data, tmp_path / "rep"))
    with zipfile.ZipFile(zp) as z:
        assert not any("paper" in n for n in z.namelist())
        assert b"SECRET" not in b"".join(
            z.read(n) for n in z.namelist())


@pytest.mark.parametrize("body", ['{"equity": NaN}',
                                  '{"equity": Infinity}',
                                  '{"equity": 1e999}'])
def test_statebundle_refuses_nonfinite_state_json(tmp_path, body):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    (data / "risk_state.json").write_text(body)
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, tmp_path / "rep"))


def test_statebundle_refuses_nonfinite_journal_line(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text(
        '{"type":"note","equity":NaN}\n')
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, tmp_path / "rep"))


def test_statebundle_empty_journal_refused(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text("")
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, tmp_path / "rep"))


def test_statebundle_prefix_traversal_refused_no_partial(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, tmp_path / "rep"),
                           zip_prefix="../escaped")
    assert not list(tmp_path.glob("escaped-*.zip"))


def test_statebundle_zip_target_symlink_not_written_through(
        tmp_path, monkeypatch):
    import goldenswing.alerts.commands as cmds
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    reports = tmp_path / "rep"; reports.mkdir()
    victim = tmp_path / "victim.txt"; victim.write_text("ORIGINAL")
    real_dt = cmds.datetime

    class FakeDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2026, 12, 15, 1, 2, 3, tzinfo=tz)

    monkeypatch.setattr(cmds, "datetime", FakeDT)
    (reports / "goldenswing-state-20261215-010203.zip").symlink_to(
        victim)
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, reports))
    assert victim.read_text() == "ORIGINAL"


def test_statebundle_out_dir_symlink_refused(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    real = tmp_path / "realrep"; real.mkdir()
    link = tmp_path / "linkrep"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(StateBundleError):
        build_state_bundle(_ctx(data, link))
    assert not list(real.glob("*.zip"))


def test_statebundle_index_counts_not_trusted(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    ctx = _ctx(data, tmp_path / "rep")
    ctx.journal = SimpleNamespace(
        index_ready=True, index_record_count=lambda: 999999,
        index_bad_lines=lambda: 0, path=str(data / "mt5_journal.jsonl"))
    _zp, man = build_state_bundle(ctx)
    assert man["journal_records"] == 1


def _anchor_ctx(tmp_path, **overrides):
    # A REAL valid epoch (journal4a: empty epochs cannot be
    # anchored and verify_chain rejects empty leaves; the
    # journal range is 1-based and its length == leaf count).
    # Overrides forge exactly one field on top of the valid
    # record, so each refusal below names that field.
    from goldenswing.live.anchor import (
        GENESIS_EPOCH_ROOT,
        chain_epoch_root,
        leaf_hash,
        merkle_root,
    )
    data = tmp_path / "data"
    det = data / "deterministic"; det.mkdir(parents=True)
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    (det / "deterministic.gsj").write_bytes(b"")
    leaves = [leaf_hash(i, "ab" * 32, "2026-12-15")
              for i in range(1, 6)]
    root = merkle_root(leaves)
    rec = {"anchor_seq": 1, "leaves": leaves,
           "leaf_count": len(leaves),
           "merkle_root": root, "prev_epoch_root": GENESIS_EPOCH_ROOT,
           "epoch_root": chain_epoch_root(GENESIS_EPOCH_ROOT, root),
           "timestamp": "2026-12-15", "journal_from": 1,
           "journal_to": 5, "signatures": {}}
    rec.update(overrides)
    (det / "anchors.jsonl").write_text(json.dumps(rec) + "\n")
    return _ctx(data, tmp_path / "rep")


@pytest.mark.parametrize("overrides", [
    {"journal_to": "5\n## FORGED integrity verified"},
    {"leaf_count": 999999}, {"leaf_count": True},
    {"journal_to": -1}, {"journal_to": 5.0}])
def test_statebundle_anchor_fields_validated(tmp_path, overrides):
    ctx = _anchor_ctx(tmp_path, **overrides)
    with pytest.raises(StateBundleError):
        build_state_bundle(ctx)


def test_statebundle_anchor_valid_record_ok(tmp_path):
    ctx = _anchor_ctx(tmp_path)
    zp, man = build_state_bundle(ctx)
    assert man["anchor_journal_through"] == 5
    with zipfile.ZipFile(zp) as z:
        assert "FORGED" not in z.read("STATE.md").decode()


def test_statebundle_duplicate_arcname_refused_no_partial(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    journal = data / "deterministic.gsj"
    journal.write_text('{"type":"note"}\n')
    det = tmp_path / "detelse"; det.mkdir()
    (det / "deterministic.gsj").write_bytes(b"")
    ctx = CommandContext(journal_path=journal,
                         reports_dir=tmp_path / "rep")
    ctx.deterministic = SimpleNamespace(
        journal=SimpleNamespace(path=str(det / "deterministic.gsj")))
    with pytest.raises(StateBundleError):
        build_state_bundle(ctx)
    assert not list((tmp_path / "rep").glob("*.zip")) \
        if (tmp_path / "rep").exists() else True


def test_statebundle_hashes_snapshot_bytes(tmp_path):
    # Manifest sha must match the bytes actually in the zip.
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text('{"type":"note"}\n')
    (data / "risk_state.json").write_text('{"halted": false}')
    zp, man = build_state_bundle(_ctx(data, tmp_path / "rep"))
    with zipfile.ZipFile(zp) as z:
        for e in man["files"]:
            blob = z.read(e["arcname"])
            assert e["bytes"] == len(blob)
            assert e["sha256"] == hashlib.sha256(blob).hexdigest()


# --------------------------------------------- (2)(3)(9) harvest zip
def test_harvest_skips_symlinked_candidate(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text("{}\n")
    secret = tmp_path / "secret.json"
    secret.write_text('{"token":"SECRET"}')
    (data / "risk_state.json").symlink_to(secret)
    paper = data / "paper_state"; paper.mkdir()
    (paper / "paper.json").write_text('{"balance": 100}')
    zp, _man = build_harvest_bundle(_ctx(data, tmp_path / "rep"),
                                   "state")
    with zipfile.ZipFile(zp) as z:
        assert "risk_state.json" not in z.namelist()
        assert b"SECRET" not in b"".join(
            z.read(n) for n in z.namelist())


def test_zip_bundle_empty_refused(tmp_path):
    with pytest.raises(ValueError):
        build_zip_bundle(out_dir=tmp_path / "out", zip_prefix="h",
                         files=[], data_dir=tmp_path,
                         manifest_base={},
                         results_md_fn=lambda m: "# x\n")
    assert not list((tmp_path / "out").glob("*.zip")) \
        if (tmp_path / "out").exists() else True


def test_zip_bundle_traversal_and_dupes_refused_before_write(tmp_path):
    extra = tmp_path / "extra.txt"; extra.write_text("E")
    for prefix, extras in [
            ("../harv-escaped", []),
            ("h", [(extra, "../../evil.txt")]),
            ("h", [(extra, "RESULTS.md")]),
            ("h", [(extra, "manifest.json")]),
            ("h", [(extra, "/abs.txt")]),
            ("h", [(extra, "a\\b.txt")]),
            ("h", [(extra, "dup.txt"), (extra, "dup.txt")])]:
        with pytest.raises(ValueError):
            build_zip_bundle(out_dir=tmp_path / "out",
                             zip_prefix=prefix, files=[extra],
                             data_dir=tmp_path, manifest_base={},
                             results_md_fn=lambda m: "# x",
                             extra_files=extras)
    assert not list(tmp_path.glob("harv-escaped-*.zip"))
    assert not list((tmp_path / "out").glob("*.zip")) \
        if (tmp_path / "out").exists() else True


def test_zip_bundle_nonfinite_manifest_refused(tmp_path):
    extra = tmp_path / "extra.txt"; extra.write_text("E")
    with pytest.raises(ValueError):
        build_zip_bundle(out_dir=tmp_path / "out", zip_prefix="h",
                         files=[extra], data_dir=tmp_path,
                         manifest_base={"last_price": float("nan")},
                         results_md_fn=lambda m: "# x\n")


def test_zip_bundle_symlinked_member_skipped(tmp_path):
    secret = tmp_path / "secret.txt"; secret.write_text("SECRET")
    link = tmp_path / "link.txt"; link.symlink_to(secret)
    real = tmp_path / "real.txt"; real.write_text("R")
    zp, man = build_zip_bundle(
        out_dir=tmp_path / "out", zip_prefix="h",
        files=[real, link], data_dir=tmp_path, manifest_base={},
        results_md_fn=lambda m: "# x\n")
    with zipfile.ZipFile(zp) as z:
        assert "link.txt" not in z.namelist()
    assert any(s["arcname"] == "link.txt" for s in man["skipped"])


def test_harvest_results_md_no_injection_or_inf(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text("{}\n")

    class J:
        path = str(data / "mt5_journal.jsonl")

        def iter_records(self):
            for i in ("1", "2"):
                yield {"type": "open", "alert_id": i,
                       "playbook": "pb\n## FORGED", "direction": 1}
                yield {"type": "close", "alert_id": i,
                       "r_net": 1e308, "pnl_money": 1e308,
                       "reason": "x\n## F2"}

    ctx = _ctx(data, tmp_path / "rep")
    ctx.journal = J()
    ctx.last_price = float("nan")
    ctx.feed_status = {"ok": True}
    zp, _man = build_harvest_bundle(ctx, "all")
    with zipfile.ZipFile(zp) as z:
        md = z.read("RESULTS.md").decode()
        manifest_text = z.read("manifest.json").decode()
    assert "\n## FORGED" not in md and "\n## F2" not in md
    assert "inf" not in md.lower().replace("information", "")
    assert "NaN" not in manifest_text
    assert "Infinity" not in manifest_text
    json.loads(manifest_text,
               parse_constant=lambda c: (_ for _ in ()).throw(
                   ValueError(c)))


def test_mt5_harvest_results_md_unknown_r_no_crash(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    (data / "mt5_journal.jsonl").write_text("{}\n")

    class J:
        path = str(data / "mt5_journal.jsonl")

        def iter_records(self):
            yield {"type": "open", "alert_id": "1",
                   "playbook": "pb\n## FORGED", "direction": 1}
            yield {"type": "close", "alert_id": "1",
                   "reason": "x\n## F2"}  # unknown R + PnL

    ctx = _ctx(data, tmp_path / "rep")
    ctx.journal = J()
    zp, _man = build_mt5_harvest_bundle(ctx, "all")
    with zipfile.ZipFile(zp) as z:
        md = z.read("RESULTS.md").decode()
    assert "\n## FORGED" not in md
    assert "n/a" in md or "unknown" in md.lower()


# ------------------------------------------------- (4)(10) export_fx
class _Feed:
    def __init__(self, frame=None, point=0.01, digits=2):
        self.frame = frame
        self.point = point
        self.digits = digits

    def symbol_point_digits(self, s):
        return (self.point, self.digits)

    def bars_range_for(self, broker, tf, cs, ce):
        if self.frame is None:
            return pd.DataFrame(
                columns=["open", "high", "low", "close", "volume",
                         "real_volume", "spread"],
                index=pd.DatetimeIndex([], tz="UTC"))
        return self.frame


def _frame(rows, index):
    return pd.DataFrame(rows, index=pd.DatetimeIndex(index, tz="UTC"))


@pytest.mark.parametrize("kw", [
    {"months": True, "symbols": ("EURUSD",)},
    {"months": 1.9, "symbols": ("EURUSD",)},
    {"months": 0, "symbols": ("EURUSD",)},
    {"months": -5, "symbols": ("EURUSD",)},
    {"months": 61, "symbols": ("EURUSD",)},
    {"months": 1, "symbols": ()},
    {"months": 1, "symbols": "EURUSD"},
    {"months": 1, "symbols": ("../../evil",)},
    {"months": 1, "symbols": ("eurusd",)},
    {"months": 1, "symbols": ("EURUSD", "EURUSD")},
    {"months": 1, "symbols": (123,)},
])
def test_export_fx_degenerate_args_refused(tmp_path, kw):
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(), tmp_path / "fx", now=NOW, **kw)
    assert not list(tmp_path.rglob("*.zip"))


@pytest.mark.parametrize("point,digits", [
    (float("inf"), 2), (float("nan"), 2), (0, 2), (-0.01, 2),
    ("0.01", 2), (True, 2), (0.01, True), (0.01, -1),
    (0.01, 2.5), (0.01, 99)])
def test_export_fx_bad_point_digits_refused(tmp_path, point, digits):
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(point=point, digits=digits),
                        tmp_path / "fx", months=1,
                        symbols=("EURUSD",), now=NOW)


@pytest.mark.parametrize("row", [
    {"open": float("nan"), "high": 1, "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
    {"open": 1, "high": float("inf"), "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
    {"open": -5, "high": 1, "low": 0, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
    {"open": "=2+5", "high": 1, "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
    {"open": 1, "high": "a,b\nFORGED", "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
    {"open": 1, "high": 1, "low": 1, "close": 1,
     "volume": True, "real_volume": 0, "spread": 0},
    {"open": 1, "high": 1, "low": 1, "close": 1,
     "volume": -1, "real_volume": 0, "spread": 0},
    {"open": 1, "high": 1, "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": -3},
    {"open": 1, "high": 0.5, "low": 1, "close": 1,
     "volume": 1, "real_volume": 0, "spread": 0},
])
def test_export_fx_corrupt_bars_refused(tmp_path, row):
    frame = _frame({k: [v] for k, v in row.items()}, ["2026-12-10"])
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(frame=frame), tmp_path / "fx",
                        months=1, symbols=("EURUSD",), now=NOW)
    assert not list(tmp_path.rglob("*.zip"))


def test_export_fx_unsorted_duplicate_bars_refused(tmp_path):
    idx = ["2026-12-10", "2026-12-01", "2026-12-10"]
    frame = _frame({"open": [1, 1, 1], "high": [1, 1, 1],
                    "low": [1, 1, 1], "close": [1, 1, 1],
                    "volume": [1, 1, 1], "real_volume": [0, 0, 0],
                    "spread": [0, 0, 0]}, idx)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(frame=frame), tmp_path / "fx",
                        months=1, symbols=("EURUSD",), now=NOW)


def test_export_fx_out_of_window_bars_refused(tmp_path):
    frame = _frame({"open": [1], "high": [1], "low": [1],
                    "close": [1], "volume": [1], "real_volume": [0],
                    "spread": [0]}, ["2020-01-01"])
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(frame=frame), tmp_path / "fx",
                        months=1, symbols=("EURUSD",), now=NOW)


def test_export_fx_counts_match_written_rows(tmp_path):
    # Feed returns the same in-window bar for every chunk: the
    # second chunk's copy is a duplicate/out-of-chunk bar and must
    # not inflate the count (refuse or count written only).
    frame = _frame({"open": [1.1], "high": [1.2], "low": [1.0],
                    "close": [1.15], "volume": [10],
                    "real_volume": [0], "spread": [3]},
                   ["2026-12-10"])
    try:
        zp, man = build_export_fx(_Feed(frame=frame),
                                  tmp_path / "fx", months=1,
                                  symbols=("EURUSD",), now=NOW)
    except ExportAllError:
        return  # refusing the duplicate is honest too
    info = man["symbols"]["EURUSD"]["bars"]["M5"]
    with zipfile.ZipFile(zp) as z:
        name = next(n for n in z.namelist()
                if n.endswith(".csv") and "M5" in n)
        rows = z.read(name).decode().strip().splitlines()[1:]
    assert info["count"] == len(rows)
    assert info["first"] <= info["last"]


def test_export_fx_zip_symlink_and_work_symlink(tmp_path):
    out = tmp_path / "fx"; out.mkdir()
    victim = tmp_path / "victim.txt"; victim.write_text("ORIGINAL")
    end = NOW + timedelta(days=1)
    start = end - timedelta(days=int(30.44))
    tag = f"{start.strftime('%Y%m%d')}-{NOW.strftime('%Y%m%d')}"
    (out / f"mt5-fx-export-{tag}-20261215-000000.zip").symlink_to(
        victim)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(), out, months=1,
                        symbols=("EURUSD",), now=NOW)
    assert victim.read_text() == "ORIGINAL"
    # A pre-planted symlinked work dir name must not be followed;
    # mkdtemp work means it is simply ignored/left alone.
    out2 = tmp_path / "fx2"; out2.mkdir()
    realwork = tmp_path / "realwork"; realwork.mkdir()
    (out2 / "export_fx_20261215-000000").symlink_to(
        realwork, target_is_directory=True)
    frame = _frame({"open": [1.1], "high": [1.2], "low": [1.0],
                    "close": [1.15], "volume": [10],
                    "real_volume": [0], "spread": [3]},
                   ["2026-12-10"])
    class ChunkFeed(_Feed):
        def bars_range_for(self, broker, tf, cs, ce):
            idx = frame.index
            return frame[(idx >= pd.Timestamp(cs)) &
                         (idx < pd.Timestamp(ce))]
    zp, _man = build_export_fx(ChunkFeed(frame=frame), out2,
                               months=1, symbols=("EURUSD",),
                               now=NOW)
    assert zp.exists()
    assert list(realwork.iterdir()) == []
    # No work dirs left behind in out2 besides the planted link.
    leftovers = [p for p in out2.iterdir() if p != zp
                 and p.name != "export_fx_20261215-000000"]
    assert leftovers == []


def test_export_fx_out_dir_symlink_refused(tmp_path):
    real = tmp_path / "real"; real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ExportAllError):
        build_export_fx(_Feed(), link, months=1,
                        symbols=("EURUSD",), now=NOW)
    assert list(real.iterdir()) == []


# ---------------------------------------------------- (11) desk png
def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png(width=2, height=2, idat=True):
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                       8, 2, 0, 0, 0))
    parts = [b"\x89PNG\r\n\x1a\n", ihdr]
    if idat:
        # Structural check only: never materialize huge raw data.
        raw = (b"\x00" + b"\x00\x00\x00" * min(width, 4)) * min(height, 4)
        parts.append(_chunk(b"IDAT", zlib.compress(raw)))
    parts.append(_chunk(b"IEND", b""))
    return b"".join(parts)


def test_desk_png_requires_idat_and_dimension_cap():
    assert _valid_png(_png())
    assert not _valid_png(_png(idat=False))
    assert not _valid_png(_png(width=100000, height=100000))
    assert not _valid_png(_png(width=100000, height=2))


def test_desk_bundle_ancestor_symlink_refused(tmp_path):
    real = tmp_path / "realdesk"; real.mkdir()
    link = tmp_path / "adesk"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=link / "sub",
                          day=date.today().isoformat(),
                          png=_png(), caption="card")
    assert not list(real.rglob("*.zip"))


def test_desk_bundle_halted_unknown_is_none(tmp_path):
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path / "desk", day=date.today().isoformat(),
        png=_png(), caption="card", stats={})
    assert fam["stats"]["halted"] is None
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path / "desk", day=date.today().isoformat(),
        png=_png(), caption="card", stats={"halted": "false"})
    assert fam["stats"]["halted"] is None
    _zp, fam = build_desk_bundle(
        out_dir=tmp_path / "desk", day=date.today().isoformat(),
        png=_png(), caption="card", stats={"halted": False})
    assert fam["stats"]["halted"] is False


# ------------------------------------------------- (12) journal slice
def test_journal_slice_cap_and_invalid_counted(tmp_path):
    src = tmp_path / "src.jsonl"
    src.write_text('not json\n'
                   '{"ts":"2026-01-01","type":"manifest"}\n'
                   + '{"ts":"2026-01-02","pad":"' + "x" * 5000
                   + '"}\n')
    out = tmp_path / "out.jsonl"
    info = write_journal_slice(src, out, 100)
    if info is not None:
        assert info["bytes"] <= 100
        assert out.stat().st_size <= 100
        assert info.get("invalid_lines", 0) >= 0
    # Invalid lines inside the window are counted, not silent.
    src2 = tmp_path / "src2.jsonl"
    src2.write_text('not json\n{"ts":"2026-01-01","type":"note"}\n')
    info2 = write_journal_slice(src2, tmp_path / "out2.jsonl", 10000)
    assert info2 is not None
    assert info2["invalid_lines"] == 1
    assert info2["records"] == 1
    assert info2["bytes"] <= 10000


def test_journal_slice_first_line_over_cap_not_written(tmp_path):
    src = tmp_path / "src.jsonl"
    src.write_text('{"ts":"2026-01-02","pad":"' + "x" * 5000 + '"}\n')
    out = tmp_path / "out.jsonl"
    info = write_journal_slice(src, out, 100)
    assert info is None
    assert not out.exists()


def test_journal_slice_manifest_counts_against_cap(tmp_path):
    src = tmp_path / "src.jsonl"
    manifest = '{"ts":"2026-01-01","type":"manifest","pad":"' \
        + "m" * 200 + '"}'
    note = '{"ts":"2026-01-02","type":"note"}'
    src.write_text(manifest + "\n" + note + "\n")
    out = tmp_path / "out.jsonl"
    info = write_journal_slice(src, out, len(note) + 10)
    assert info is not None
    assert info["bytes"] <= len(note) + 10
    assert info["manifest_prepended"] is False


def test_journal_slice_symlink_out_refused(tmp_path):
    src = tmp_path / "src.jsonl"
    src.write_text('{"ts":"2026-01-01","type":"note"}\n')
    victim = tmp_path / "victim.txt"; victim.write_text("ORIGINAL")
    link = tmp_path / "out.jsonl"; link.symlink_to(victim)
    info = write_journal_slice(src, link, 10000)
    assert info is None
    assert victim.read_text() == "ORIGINAL"


# --------------------------------- _Agg overflow direct formats
def _overflow_journal(tmp_path):
    data = tmp_path / "data"; data.mkdir(exist_ok=True)
    (data / "mt5_journal.jsonl").write_text("{}\n")

    class J:
        path = str(data / "mt5_journal.jsonl")

        def iter_records(self):
            for i in ("1", "2"):
                yield {"type": "open", "alert_id": i,
                       "playbook": "pb", "direction": 1}
                yield {"type": "close", "alert_id": i,
                       "r_net": 1e308, "pnl_money": 1e308,
                       "reason": "tp"}

    return data, J()


def test_harvest_captions_overflow_r_is_na_not_crash(tmp_path):
    from goldenswing.alerts.commands import COMMANDS
    from goldenswing.execution.mt5_commands import MT5_COMMANDS
    data, journal = _overflow_journal(tmp_path)
    for registry in (COMMANDS, MT5_COMMANDS):
        ctx = _ctx(data, tmp_path / "rep")
        ctx.journal = journal
        result = registry["/harvest"][1](ctx, ["all"])
        assert result.document is not None, result.text
        assert "inf" not in result.caption.lower()
        assert "n/a" in result.caption


def test_desk_caption_overflow_and_junk_stats(tmp_path):
    from goldenswing.execution.mt5_commands import _desk_caption
    caption = _desk_caption({
        "day": "2026-12-15", "pnl": float("inf"),
        "currency": "USD", "trades": "many",
        "win_rate": float("nan"), "equity": "rich",
        "halted": False, "monthly_target": float("inf"),
        "month_pnl": 1e308, "month_pct": float("inf")})
    assert "inf" not in caption.lower()
    assert "nan" not in caption.lower()
