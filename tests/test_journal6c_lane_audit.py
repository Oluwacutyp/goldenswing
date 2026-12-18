"""Journal round6 slice C degenerate audit: compact + BW journal.

Headlines (proven red on base bfaf0cb):
- compact dropped old bulky lines and shrank the line count, so
  the next line-count-derived seq collided with a kept record's
  seq (and its seq-derived trade_id) — chain laundering by
  compaction.  Duplicate/decreasing seqs and damaged lines were
  carried through under a rc0 "done".
- argv abbreviations (--keep/--cut), repeated flags (last wins)
  and an empty --cutoff silently chose a different drop window.
- a lone-surrogate type crashed with UnicodeEncodeError; an
  oversized garbage line starting "{" counted as a valid record.
- BW read returned inf for 1e999 and last-wins duplicate keys;
  BW append glued onto a torn tail, wrote duplicate wire keys
  from non-str/lying keys, trusted any class NAMED float64,
  wrote through symlinks/FIFOs, and created a file for [].
"""
from __future__ import annotations

import json
import os
import threading

import compact_journal as CJ
import pytest

from goldenswing.live import journal_lock as JL
from goldenswing.research.bill_williams import journal as BW

CUTOFF = ["--cutoff", "2021-01-01"]


def _src(tmp_path, lines, name="s.jsonl"):
    src = tmp_path / name
    src.write_bytes(b"".join(
        x if isinstance(x, bytes) else x.encode() for x in lines))
    return src


def _bounded(fn, seconds=5):
    box = {}

    def target():
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001 - probe
            box["error"] = exc

    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(seconds)
    return not t.is_alive(), box


# ---------------------------------------------------------------- compact
def test_compact_argv_abbrev_repeat_and_empty_cutoff_refused(tmp_path):
    src = _src(tmp_path, ['{"type":"open","ts":"2026-01-01"}\n'])
    for extra in (["--keep", "3"], ["--cut", "2021-01-01"],
                  ["--keep-days", "3650", "--keep-days", "0"],
                  ["--cutoff", "2020-01-01", "--cutoff", "2021-01-01"]):
        dst = tmp_path / "o.jsonl"
        with pytest.raises(SystemExit) as exc:
            CJ.main([str(src), str(dst), *extra])
        assert exc.value.code == 2, extra
        assert not dst.exists(), extra
    # Empty cutoff is not "no cutoff": it must not silently fall
    # back to the default keep window and drop by it.
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), "--cutoff", ""]) == 2
    assert not dst.exists()
    with pytest.raises(SystemExit) as exc:
        CJ.main([b"s.jsonl", b"o.jsonl"])
    assert exc.value.code == 2


def test_compact_pad_preserves_seq_space_and_order(tmp_path):
    src = _src(tmp_path, [
        '{"type":"book_judgment","seq":1,"ts":"2020-01-01"}\n',
        '{"type":"open","seq":2,"ts":"2020-01-01","trade_id":"t-2"}\n',
        '{"type":"scenario_book","seq":3,"ts":"2020-01-01"}\n',
        '{"type":"open","seq":4,"ts":"2020-01-01","trade_id":"t-4"}\n',
    ])
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 0
    kept = [json.loads(x) for x in dst.read_text().splitlines()]
    # Records preserved verbatim, in order, at their seq positions;
    # dropped slots are explicit pads, never silent seq reuse.
    assert [r["seq"] for r in kept] == [1, 2, 3, 4]
    assert [r["type"] for r in kept] == [
        "compaction_pad", "open", "compaction_pad", "open"]
    assert kept[1]["trade_id"] == "t-2"
    # Composed: the next real append gets seq 5, colliding with
    # nothing kept (base gave 3, already a kept seq).
    assert JL.append_journal_record(
        str(dst), {"type": "open", "ts": "2026-01-01"}) == 5


def test_compact_tampered_seq_chain_refused(tmp_path):
    for lines in (
            ['{"type":"open","seq":2}\n', '{"type":"open","seq":2}\n'],
            ['{"type":"open","seq":3}\n', '{"type":"open","seq":2}\n'],
            ['{"type":"open","seq":true}\n'],
            ['{"type":"open","seq":"2"}\n'],
            ['{"type":"open","seq":0}\n']):
        src = _src(tmp_path, lines)
        before = src.read_bytes()
        dst = tmp_path / "o.jsonl"
        assert CJ.main([str(src), str(dst), *CUTOFF]) == 2, lines
        assert not dst.exists()
        assert src.read_bytes() == before


def test_compact_damaged_lines_carried_loudly_never_dropped(
        tmp_path, capsys):
    for bad in ('GARBAGE\n', '{"type":"open","type":"close"}\n',
                '{"type":"open","x":1e999}\n',
                '{"type":"open","x":NaN}\n',
                '{"type":"open","x":Infinity}\n', '[1,2]\n',
                '{"type":"\\ud800"}\n'):
        src = _src(tmp_path, ['{"type":"open","seq":1}\n', bad])
        dst = tmp_path / "o.jsonl"
        assert CJ.main([str(src), str(dst), *CUTOFF]) == 0, bad
        # Evidence preserved byte-for-byte, in position...
        assert dst.read_bytes() == (
            b'{"type":"open","seq":1}\n' + bad.encode()), bad
        # ...but never silently: the report names the damage.
        out = capsys.readouterr().out
        assert "WARNING: 1 damaged line" in out, bad
        dst.unlink()


def test_compact_surrogate_nested_candidate_no_crash(tmp_path):
    src = _src(tmp_path, [
        (b'{"x":{"type":"book_judgment","ts":"2020-01-01"},'
         b'"type":"\\ud800","ts":"2020-01-01"}\n'),
        b'{"type":"open","seq":2}\n'])
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 0
    assert dst.read_bytes() == src.read_bytes()


def test_compact_oversized_garbage_not_a_valid_record(
        tmp_path, monkeypatch):
    monkeypatch.setattr(CJ, "_MAX_LINE_BYTES", 64)
    src = _src(tmp_path, [b"{" + b"x" * 500 + b"\n"])
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 2
    assert not dst.exists()
    # An honest oversized record is kept verbatim, never dropped.
    big = {"type": "book_judgment", "seq": 1, "ts": "2020-01-01",
           "blob": "x" * 500}
    src2 = _src(tmp_path, [json.dumps(big) + "\n",
                           '{"type":"open","seq":2}\n'], "s2.jsonl")
    dst2 = tmp_path / "o2.jsonl"
    assert CJ.main([str(src2), str(dst2), *CUTOFF]) == 0
    kept = [json.loads(x) for x in dst2.read_text().splitlines()]
    assert kept == [big, {"type": "open", "seq": 2}]


def test_compact_source_mutation_during_read_refused(
        tmp_path, monkeypatch):
    src = _src(tmp_path, [
        '{"type":"book_judgment","seq":1,"ts":"2020-01-01"}\n',
        '{"type":"open","seq":2,"ts":"2020-01-01"}\n'])
    real = CJ._strict_loads
    fired = []

    def mutate(line):
        if not fired:
            fired.append(True)
            with open(src, "ab") as fh:
                fh.write(b'{"type":"open","seq":3}\n')
        return real(line)

    monkeypatch.setattr(CJ, "_strict_loads", mutate)
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 2
    assert not dst.exists()


def test_compact_dst_device_ads_trailing_names_refused(tmp_path):
    src = _src(tmp_path, ['{"type":"open","seq":1}\n'])
    for name in ("NUL.jsonl", "CON", "out.jsonl::$DATA",
                 "out.jsonl.", "out.jsonl ", "COM1.jsonl"):
        dst = tmp_path / name
        assert CJ.main([str(src), str(dst), *CUTOFF]) == 2, name
        assert not os.path.lexists(dst), name


def test_compact_fifo_source_refused_not_hung(tmp_path):
    fifo = tmp_path / "j.jsonl"
    os.mkfifo(fifo)
    dst = tmp_path / "o.jsonl"
    done, box = _bounded(lambda: CJ.main([str(fifo), str(dst)]))
    assert done and box.get("result") == 2
    assert not dst.exists()


def test_compact_type_beyond_head_and_respelled_key_dropped(tmp_path):
    pad = "x" * 300
    src = _src(tmp_path, [
        json.dumps({"blob": pad, "type": "book_judgment", "seq": 1,
                    "ts": "2020-01-01"}) + "\n",
        ('{"\\u0074ype":"scenario_scores","seq":2,'
         '"ts":"2020-01-01"}\n'),
        ('{"x":{"type":"book_judgment","ts":"2020-01-01"},'
         '"type":"open","seq":3,"ts":"2020-01-01"}\n')])
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 0
    kept = [json.loads(x) for x in dst.read_text().splitlines()]
    assert [r["type"] for r in kept] == [
        "compaction_pad", "compaction_pad", "open"]


def test_compact_oserror_is_rc2_not_traceback(tmp_path, monkeypatch):
    src = _src(tmp_path, ['{"type":"open","seq":1}\n'])
    dst = tmp_path / "o.jsonl"

    def denied(*a, **kw):
        raise PermissionError("denied")

    monkeypatch.setattr(CJ.os, "open", denied)
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 2
    assert not dst.exists()


def test_compact_symlink_source_honest_still_works(tmp_path):
    # Scripts9c supersedes: reading through a link compacts
    # a journal the operator never named — refused, no dst.
    # The real path still compacts honestly.
    real = _src(tmp_path, ['{"type":"open","seq":1}\n'], "real.jsonl")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    dst = tmp_path / "o.jsonl"
    assert CJ.main([str(link), str(dst), *CUTOFF]) == 2
    assert not dst.exists()
    assert CJ.main([str(real), str(dst), *CUTOFF]) == 0
    assert json.loads(dst.read_text())["type"] == "open"
    assert not dst.is_symlink()


# ---------------------------------------------------------------- BW
def test_bw_read_1e999_dup_and_surrogate_are_damaged(tmp_path):
    p = tmp_path / "bw.jsonl"
    p.write_bytes(
        b'{"a":1e999}\n{"type":"x","type":"y"}\n'
        b'{"\\u0074ype":"x","type":"y"}\n{"a":{"b":-1e999}}\n'
        b'{"a":"\\ud800"}\n{"type":"ok","r":1.5}\n')
    recs, damaged = BW.read_records(p)
    assert recs == [{"type": "ok", "r": 1.5}]
    assert damaged == 5


def test_bw_append_onto_torn_tail_refused(tmp_path):
    p = tmp_path / "bw.jsonl"
    p.write_bytes(b'{"type":"old"}')  # torn: no newline
    with pytest.raises(ValueError):
        BW.append_records(p, [{"type": "new"}])
    assert p.read_bytes() == b'{"type":"old"}'


def test_bw_append_duplicate_wire_and_lying_keys_refused(tmp_path):
    class EvilStr(str):
        def __hash__(self):
            return hash("zzz")

        def __eq__(self, other):
            return False

    class float64:  # named like numpy, is not numpy
        def __float__(self):
            return 1.0

    for rec in ({1: "a", "1": "b"}, {True: "a", "true": "b"},
                {None: "a", "null": "b"}, {"a": 1, EvilStr("a"): 2},
                {"x": float64()}, {"x": b"bytes"},
                {"x": "lone\ud800surrogate"}):
        p = tmp_path / "bw.jsonl"
        with pytest.raises(ValueError):
            BW.append_records(p, [rec])
        assert not p.exists(), rec


def test_bw_append_deep_and_circular_refused(tmp_path):
    deep = {}
    cur = deep
    for _ in range(500):
        cur["a"] = {}
        cur = cur["a"]
    circ = {}
    circ["self"] = circ
    for rec in (deep, circ):
        p = tmp_path / "bw.jsonl"
        with pytest.raises(ValueError):
            BW.append_records(p, [rec])
        assert not p.exists()


def test_bw_symlink_and_fifo_never_written_through(tmp_path):
    victim = tmp_path / "victim.jsonl"
    victim.write_text('{"type":"victim"}\n')
    link = tmp_path / "link.jsonl"
    link.symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        BW.append_records(link, [{"type": "evil"}])
    assert victim.read_text() == '{"type":"victim"}\n'
    # Ancestor symlink: creating inside the target is write-through.
    vdir = tmp_path / "vdir"
    vdir.mkdir()
    alink = tmp_path / "alink"
    alink.symlink_to(vdir, target_is_directory=True)
    with pytest.raises((ValueError, OSError)):
        BW.append_records(alink / "bw.jsonl", [{"type": "evil"}])
    assert not (vdir / "bw.jsonl").exists()
    fifo = tmp_path / "fifo.jsonl"
    os.mkfifo(fifo)
    done, box = _bounded(
        lambda: BW.append_records(fifo, [{"type": "x"}]))
    assert done and "error" in box
    done, box = _bounded(lambda: BW.read_records(fifo))
    assert done and "error" in box
    with pytest.raises(OSError):
        BW.read_records(tmp_path)  # a directory is not a stream


def test_bw_empty_append_creates_nothing_and_path_types(tmp_path):
    p = tmp_path / "sub" / "bw.jsonl"
    assert BW.append_records(p, []) == 0
    assert not p.exists() and not p.parent.exists()
    with pytest.raises((TypeError, ValueError)):
        BW.append_records(b"bw.jsonl", [{"a": 1}])
    with pytest.raises((TypeError, ValueError)):
        BW.read_records(b"bw.jsonl")
    with pytest.raises((TypeError, ValueError)):
        BW.append_records("", [{"a": 1}])


def test_bw_read_oversized_line_damaged_not_loaded(
        tmp_path, monkeypatch):
    monkeypatch.setattr(BW, "_MAX_LINE_BYTES", 64, raising=False)
    p = tmp_path / "bw.jsonl"
    p.write_bytes(b'{"blob":"' + b"x" * 500 + b'"}\n{"type":"ok"}\n')
    recs, damaged = BW.read_records(p)
    assert recs == [{"type": "ok"}] and damaged == 1


def test_bw_concurrent_appends_never_interleave(tmp_path):
    p = tmp_path / "bw.jsonl"

    def worker(n):
        for i in range(25):
            BW.append_records(p, [{"w": n, "i": i, "blob": "x" * 200}])

    threads = [threading.Thread(target=worker, args=(n,))
               for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    recs, damaged = BW.read_records(p)
    assert damaged == 0 and len(recs) == 100
    assert {(r["w"], r["i"]) for r in recs} == {
        (n, i) for n in range(4) for i in range(25)}


# ---------------------------------------------------------------- composed
def test_composed_honest_preserved_tampered_refused(tmp_path):
    # BW honest round-trip, then tamper: damaged, never a record.
    p = tmp_path / "bw.jsonl"
    recs = [{"type": "bw_read", "bar": 1, "r": 0.5},
            {"type": "bw_signal", "bar": 2, "r": -1.25}]
    assert BW.append_records(p, recs) == 2
    assert BW.read_records(p) == (recs, 0)
    with open(p, "ab") as fh:
        fh.write(b'{"type":"bw_read","type":"bw_signal"}\n')
    back, damaged = BW.read_records(p)
    assert back == recs and damaged == 1
    # Compact honest journal: records/order/seq preserved, next
    # append unique.  Tampered seq chain: refused, original intact.
    src = _src(tmp_path, [
        '{"type":"open","seq":1,"ts":"2020-01-01"}\n',
        '{"type":"book_judgment","seq":2,"ts":"2020-01-01"}\n',
        '{"type":"close","seq":3,"ts":"2020-01-01"}\n'], "mt5.jsonl")
    dst = tmp_path / "mt5.compact.jsonl"
    assert CJ.main([str(src), str(dst), *CUTOFF]) == 0
    kept = [json.loads(x) for x in dst.read_text().splitlines()]
    assert [r["type"] for r in kept] == [
        "open", "compaction_pad", "close"]
    assert JL.append_journal_record(
        str(dst), {"type": "open", "ts": "2026-01-01"}) == 4
    bad = _src(tmp_path, [
        '{"type":"open","seq":1}\n',
        '{"type":"open","seq":1}\n'], "bad.jsonl")
    out = tmp_path / "bad.out.jsonl"
    assert CJ.main([str(bad), str(out), *CUTOFF]) == 2
    assert not out.exists()
