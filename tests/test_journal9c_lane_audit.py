"""Journal round9 slice C: compaction/export degenerate audit.

Beyond round8 (leet vocabulary, encoded second voice, forged
book numbers, plain secret shapes): encoded/base64/hex/split
secrets, respelled load-bearing keys under separator/encoding
dress, ambiguous pnl/symbol/ts voices training anyway,
aliased/flipping candidates minting samples, silent caps and
multi-member export dirs picking a winner, formula cells in
training features, secret filenames, ancestor-swap TOCTOU,
and count claims that do not reconcile with the file.
"""
from __future__ import annotations

import base64
import json
import os
from decimal import Decimal
from fractions import Fraction

import compact_journal as CJ
import pandas as pd
import pytest

from goldenswing.engine import backtest_export as BE
from goldenswing.execution import learning as LN
from goldenswing.research.harness import mt5_export as MX

NEW = "2026-12-16T00:00:00+00:00"
OLD = "2020-01-01T00:00:00+00:00"
SECRET = "abc123secretXYZ"
B64 = base64.b64encode(f"token={SECRET}".encode()).decode()
HEX = f"token={SECRET}".encode().hex()


def _open(aid="a", **kw):
    rec = {"type": "open", "alert_id": aid, "playbook": "pb",
           "phase": "x", "mode": "paper", "direction": 1,
           "score": 1.0, "features": {"score": 1.0}, "ts": NEW}
    rec.update(kw)
    return rec


def _close(aid="a", r=1.0, **kw):
    rec = {"type": "close", "alert_id": aid, "r_net": r,
           "pnl_money": r * 10, "ts": NEW}
    rec.update(kw)
    return rec


def _row(**kw):
    row = {"r_net": 1.0, "pnl": 10.0, "playbook": "pb"}
    row.update(kw)
    return row


def _compact(tmp_path, lines, dst_name="out.jsonl"):
    src = tmp_path / "journal.jsonl"
    src.write_text("".join(
        line if isinstance(line, str) else json.dumps(line) + "\n"
        for line in lines))
    dst = tmp_path / dst_name
    return CJ.main([str(src), str(dst), "--cutoff",
                    "2026-12-01"]), src, dst


# ------------------------------------------------------------- compact

def test_compact_damaged_line_second_seq_voice_refused(tmp_path):
    # The damaged line's first seq token was noted, its second
    # (decreasing) voice ignored: compaction laundered a
    # duplicate/decreasing chain under a "done".
    rc, _src, dst = _compact(tmp_path, [
        '{"type":"open","seq":2,"seq":1, garbage}\n',
        {"type": "open", "ts": NEW, "seq": 3}])
    assert rc == 2
    assert not dst.exists()


def test_compact_oversized_damaged_seq_voice_refused(
        tmp_path, monkeypatch):
    monkeypatch.setattr(CJ, "_MAX_LINE_BYTES", 64)
    rc, _src, dst = _compact(tmp_path, [
        {"type": "open", "ts": NEW, "seq": 5},
        '{"type":"open","seq":3,"blob":"' + "x" * 200
        + '", garbage}\n'])
    assert rc == 2
    assert not dst.exists()


def test_compact_secret_filename_refused_not_echoed(
        tmp_path, capsys):
    rc, _src, dst = _compact(
        tmp_path, [{"type": "open", "ts": NEW, "seq": 1}],
        dst_name=f"token={SECRET}.jsonl")
    assert rc == 2
    assert not dst.exists()
    assert SECRET not in capsys.readouterr().out
    rc, _src, dst = _compact(
        tmp_path, [{"type": "open", "ts": NEW, "seq": 1}],
        dst_name=f"sk-live-{SECRET}.jsonl")
    assert rc == 2
    assert not dst.exists()
    assert SECRET not in capsys.readouterr().out


def test_compact_report_counts_reconcile_with_file(
        tmp_path, capsys):
    rc, _src, dst = _compact(tmp_path, [
        "\n", "\n",
        {"type": "book_judgment", "ts": OLD, "seq": 1},
        {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    out = capsys.readouterr().out
    lines = dst.read_text().splitlines()
    assert len(lines) == 4  # 2 blank + pad + kept
    assert "blank" in out
    assert "4" in out  # total lines written named


def test_compact_base64_secret_type_not_echoed(tmp_path, capsys):
    rc, _src, _dst = _compact(tmp_path, [
        {"type": B64, "ts": NEW, "seq": 1},
        {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    assert B64 not in capsys.readouterr().out
    assert SECRET not in capsys.readouterr().out


def test_compact_huge_ambiguous_bulky_kept_damaged(
        tmp_path, monkeypatch, capsys):
    # Oversized (cap-simulated) bulky record with a second
    # encoded type voice: kept verbatim, reported damaged,
    # never dropped on the bulky voice under the cap.
    monkeypatch.setattr(CJ, "_MAX_LINE_BYTES", 64)
    line = ('{"type":"book_judgment","typ3":"open","ts":"'
            + OLD + '","seq":1,"blob":"' + "x" * 200 + '"}\n')
    rc, _src, dst = _compact(tmp_path, [
        line, {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    assert line.strip() in dst.read_text()
    assert "damaged" in capsys.readouterr().out


# ------------------------------------------------------- backtest export

@pytest.mark.parametrize("extra", [
    {"r%5fnet": -5.0}, {"r-n3t": -5.0}, {"r\u0301_net": -5.0},
    {"closed-ts": "2099-01-01T00:00:00+00:00"},
    {"sym-bol": "EURUSD"}, {"%73ymbol": "EURUSD"},
    {"directi%6fn": "sideways"}, {"direction": "sideways"},
])
def test_backtest_respelled_load_bearing_keys_refused(extra):
    with pytest.raises(ValueError):
        BE.summarize([_row(**extra)])


def test_backtest_pnl_money_alias_sign_and_count():
    with pytest.raises(ValueError):
        BE.summarize([{"r_net": 2.0, "pnl_money": -20.0}])
    summary = BE.summarize([{"r_net": 2.0, "pnl_money": 20.0}])
    assert summary["total_pnl"] == 20.0
    assert summary["pnl_unknown"] == 0
    with pytest.raises(ValueError):
        BE.summarize([_row(pnl_money=-20.0)])


@pytest.mark.parametrize("extra", [
    {"auth": SECRET}, {"key": SECRET},
    {"api": {"key": SECRET}}, {"auth": {"value": SECRET}},
    {"note": B64}, {"note": HEX},
    {"note": f"sk- live-{SECRET}"},
    {"note": ["sk-live-", SECRET]},
    {"a": "sk-live-", "b": SECRET},
])
def test_backtest_compound_encoded_split_secrets_never_export(
        extra, tmp_path):
    out = tmp_path / "r.md"
    try:
        BE.write_report([_row(**extra)], out)
    except ValueError:
        return
    text = out.read_text()
    assert SECRET not in text
    assert B64 not in text
    assert HEX not in text


def test_backtest_secret_filename_shapes_refused(tmp_path):
    for name in (f"sk-live-{SECRET}.md", f"{B64}.md",
                 f"token-{SECRET}.md"):
        with pytest.raises(ValueError):
            BE.write_report([_row()], tmp_path / name)
        assert not (tmp_path / name).exists()


def test_backtest_type_dress_and_generator_refused():
    for bad in (Decimal(1), Fraction(1, 2), True, "1.0",
                float("inf"), float("nan"), 5e-324, 1e308):
        with pytest.raises(ValueError):
            BE.summarize([_row(r_net=bad)])
    with pytest.raises(ValueError):
        BE.summarize(iter([_row()]))


def test_backtest_ancestor_swap_mid_write_refused(tmp_path,
                                                  monkeypatch):
    parent = tmp_path / "reports"
    parent.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()
    # battery91: jrnl13b canonical restore inside summarize
    # removes a _one_line monkeypatch before it can fire, so
    # the swap never happened and the write landed honestly.
    # format_summary is called after summarize, mid-write:
    # swapping the ancestor there is the same TOCTOU shape.
    real = BE.format_summary
    fired = []

    def swap(value):
        if not fired:
            fired.append(True)
            parent.rename(tmp_path / "reports-real")
            parent.symlink_to(evil, target_is_directory=True)
        return real(value)

    monkeypatch.setattr(BE, "format_summary", swap)
    with pytest.raises(ValueError):
        BE.write_report([_row()], parent / "r.md")
    assert list(evil.iterdir()) == []


def test_backtest_formula_and_newline_cells_neutralized(tmp_path):
    path, _ = BE.write_report([_row(
        playbook="=cmd|' /C calc'!A0",
        reason="x\n```\n# forged\n=cmd")], tmp_path / "r.md")
    text = path.read_text()
    assert "\n# forged" not in text
    assert text.count("## Summary") == 1
    trades = text.split("## Trades")[1].split("## Raw")[0]
    assert "'=cmd" in trades


# ------------------------------------------------------------- learning

@pytest.mark.parametrize("records", [
    [_open(Symbol="EURUSD"), _close()],
    [{**_open(), "symb0l": "EURUSD"}, _close()],
    [_open(meta={"symbol": "EURUSD"}), _close()],
    [{**_open(), "TS": "2099-01-01T00:00:00+00:00"}, _close()],
    [_open(), {**_close(r=2.0), "pnl_m0ney": -20.0}],
])
def test_training_ambiguous_voices_never_train(records, tmp_path):
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data(records, out)
    assert not out.exists()


def test_training_feature_respelled_duplicate_dropped(tmp_path):
    out = tmp_path / "train.jsonl"
    LN.export_training_data([
        _open(features={"score": 1.0, "Score": -999.0,
                        "vol": 2.0}),
        _close()], out)
    features = json.loads(out.read_text())["features"]
    assert "score" not in features
    assert "Score" not in features
    assert features["vol"] == 2.0


def test_training_encoded_split_formula_features_safe(tmp_path):
    out = tmp_path / "train.jsonl"
    LN.export_training_data([
        _open(features={"note": B64, "hex": HEX,
                        "a": "sk-live-", "b": SECRET,
                        "cell": "=cmd|' /C calc'!A0",
                        "score": 1.0}),
        _close()], out)
    text = out.read_text()
    assert SECRET not in text
    assert B64 not in text
    assert HEX not in text
    features = json.loads(text)["features"]
    assert not str(features.get("cell", "")).startswith("=")


def test_training_formula_fallback_labels_quoted(tmp_path):
    out = tmp_path / "train.jsonl"
    LN.export_training_data([
        _open(features={}, playbook="=cmd", phase="@cmd"),
        _close()], out)
    features = json.loads(out.read_text())["features"]
    assert not features["playbook"].startswith("=")
    assert not features["phase"].startswith("@")


def test_training_secret_path_refused_not_echoed(tmp_path):
    out = tmp_path / f"token={SECRET}.jsonl"
    with pytest.raises(ValueError) as excinfo:
        LN.export_training_data([_open(), _close()], out)
    assert not out.exists()
    assert SECRET not in str(excinfo.value)


def test_training_huge_list_cap_named_not_truncated(tmp_path):
    records = [None] * 1_000_000 + [_open(), _close()]
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError, match="too many|cap|limit"):
        LN.export_training_data(records, out)
    assert not out.exists()


def test_training_alias_and_generator_mutation_once(tmp_path):
    pair = [_open(), _close()]
    out = tmp_path / "train.jsonl"
    assert LN.export_training_data(pair + pair, out) == 1

    def gen():
        opened = _open("b")
        yield opened
        opened["features"]["score"] = -999.0
        yield _close("b")

    out2 = tmp_path / "train2.jsonl"
    assert LN.export_training_data(gen(), out2) == 1
    row = json.loads(out2.read_text())
    assert row["features"]["score"] == 1.0


def test_training_type_dress_never_labels(tmp_path):
    for bad in (Decimal(1), Fraction(1, 2), True, "1.0",
                float("inf"), 5e-324):
        out = tmp_path / "train.jsonl"
        with pytest.raises(ValueError):
            LN.export_training_data(
                [_open(), _close(r=bad, pnl_money=10.0)], out)
        assert not out.exists()


# ------------------------------------------------------------ mt5 export

_HDR = "time,open,high,low,close,volume,real_volume,spread\n"


def _bars_csv(price=100):
    return _HDR + "".join(
        f"2026-01-01 00:0{i}:00,{price},{price + 1},"
        f"{price - 1},{price},1,1,240\n" for i in range(2))


def _export_dir(tmp_path, files):
    d = tmp_path / "exp"
    d.mkdir()
    for name, content in files.items():
        (d / name).write_text(content)
    return d


def test_mt5_multiple_members_refused_not_last_wins(tmp_path):
    d = _export_dir(tmp_path, {
        "mt5-M1-2026.csv": _bars_csv(100),
        "mt5-M1-9999.csv": _bars_csv(200)})
    with pytest.raises(ValueError, match="multiple|ambiguous"):
        MX.load_mt5_export(d, "M1")


def test_mt5_respelled_duplicate_column_refused(tmp_path):
    lines = _bars_csv().splitlines()
    content = (lines[0] + ",%74ime\n"
               + lines[1] + ",2099-01-01 00:00:00\n"
               + lines[2] + ",2099-01-01 00:01:00\n")
    d = _export_dir(tmp_path, {"mt5-M1-2026.csv": content})
    with pytest.raises(ValueError):
        MX.load_mt5_export(d, "M1")


def test_mt5_extra_formula_secret_columns_dropped(tmp_path):
    lines = _bars_csv().splitlines()
    content = (lines[0] + ",note,token\n"
               + lines[1] + f",=cmd,{SECRET}\n"
               + lines[2] + f",@cmd,{SECRET}\n")
    d = _export_dir(tmp_path, {"mt5-M1-2026.csv": content})
    df = MX.load_mt5_export(d, "M1")
    assert "note" not in df.columns
    assert "token" not in df.columns
    assert SECRET not in str(df.attrs)


def _frame(spread_col="spread_usd"):
    idx = pd.date_range("2026-01-01", periods=5, freq="1min",
                        tz="UTC")
    bars = pd.DataFrame({spread_col: [0.24] * 5}, index=idx)
    bars.attrs["symbol"] = "XAUUSD"
    return bars


def _cand(playbook="pb", r=1.0, entry=100.0, reason="tp"):
    class Sig:
        direction = 1
        entry_ref = entry
        invalidation = 99.0
        index = 0

    class Out:
        signal = Sig()
        entry_index = 1
        exit_index = 2
        r_net = r
        exit_reason = reason

    class Cand:
        outcome = Out()

    cand = Cand()
    cand.playbook = playbook
    return cand


def test_samples_aliased_flipping_candidate_mints_once():
    class Flip:
        outcome = _cand().outcome
        n = 0

        @property
        def playbook(self):
            Flip.n += 1
            return f"pb{Flip.n}"

    flip = Flip()
    samples, skipped = MX.samples_from_candidates(
        [flip, flip], _frame())
    assert len(samples) == 1
    assert skipped == 1
    assert len(samples) + skipped == 2


def test_samples_respelled_spread_column_not_silent_none():
    samples, skipped = MX.samples_from_candidates(
        [_cand()], _frame("Spread_USD"))
    assert samples == []
    assert skipped == 1


def test_samples_encoded_secret_reason_and_playbook():
    samples, skipped = MX.samples_from_candidates(
        [_cand(reason=B64), _cand(playbook=f"token={SECRET}")],
        _frame())
    assert SECRET not in repr(samples)
    assert B64 not in repr(samples)
    assert len(samples) + skipped == 2


def test_samples_type_dress_generator_future():
    for cand in (_cand(r=Decimal(1)), _cand(r=True),
                 _cand(r="1"), _cand(entry=Fraction(100)),
                 _cand(r=float("inf")), _cand(r=5e-324)):
        samples, skipped = MX.samples_from_candidates(
            [cand], _frame())
        assert samples == [] and skipped == 1
    with pytest.raises(ValueError):
        MX.samples_from_candidates(iter([_cand()]), _frame())
    idx = pd.date_range("2099-01-01", periods=5, freq="1min",
                        tz="UTC")
    bars = pd.DataFrame({"spread_usd": [0.24] * 5}, index=idx)
    with pytest.raises(ValueError):
        MX.samples_from_candidates([_cand()], bars)


def test_samples_bars_mutation_mid_scan_cannot_rewrite():
    bars = _frame()

    class Mutator:
        outcome = _cand().outcome

        @property
        def playbook(self):
            bars.drop(index=bars.index[3:], inplace=True)
            return "pb"

    samples, skipped = MX.samples_from_candidates(
        [Mutator()], bars)
    assert len(samples) + skipped == 1
    if samples:
        assert samples[0].spread_usd == 0.24
        assert samples[0].entry_index == 1


# ------------------------------------------------------------- composed

def test_composed_compact_export_reimport_true_counts(tmp_path):
    lines = [
        {"type": "book_judgment", "ts": OLD, "seq": 1},
        _open("a1", seq=2),
        _close("a1", r=-1.0, seq=3),
        _open("a2", seq=4),
        _close("a2", r=2.0, seq=5),
    ]
    rc, _src, dst = _compact(tmp_path, lines)
    assert rc == 0
    records = [json.loads(line)
               for line in dst.read_text().splitlines()]
    assert len(records) == 5  # pad preserves the seq slot
    train = tmp_path / "train.jsonl"
    assert LN.export_training_data(records, train) == 2
    rows = [json.loads(line)
            for line in train.read_text().splitlines()]
    assert [r["label"] for r in rows] == [0, 1]
    assert [r["r_net"] for r in rows] == [-1.0, 2.0]
    report, summary = BE.write_report(
        [{"r_net": r["r_net"], "pnl": r["pnl_money"],
          "alert_id": r["alert_id"]} for r in rows],
        tmp_path / "report.md")
    assert summary["trades"] == 2
    assert "trades: 2" in report.read_text()
    d = _export_dir(tmp_path, {"mt5-M1-2026.csv": _bars_csv()})
    df = MX.load_mt5_export(d, "M1")
    assert len(df) == 2
    samples, skipped = MX.samples_from_candidates(
        [_cand()], _frame())
    assert len(samples) == 1 and skipped == 0
    assert os.path.exists(dst)
