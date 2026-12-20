"""Journal round10 slice C: compaction/export degenerate audit.

Beyond round9 (respelled keys, encoded/split secrets, formula
cells, secret filenames, ancestor swap, training truncation,
duplicate MT5 members): compound/synonym/plural/reversed/
small-caps key twins as second voices, Decimal/Fraction and
generator/set boundaries, secret dress (session/cookie/auth/
Basic/password-is), foreign-scale rows exported as gold,
callback TOCTOU through a records generator, and restore
shapes the writer cannot produce.
"""
from __future__ import annotations

import base64
import json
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
FUTURE = "2099-01-01T00:00:00+00:00"
# Runtime-assembled only: no secret-shaped literal in source.
SECRET = "abc123" + "secret" + "XYZ"
BASIC = "Basic " + base64.b64encode(
    ("user:" + "pass" + "word").encode()).decode()
DRESS = [f"session={SECRET}", f"cookie: {SECRET}",
         f"auth={SECRET}", f"password is {SECRET}", BASIC,
         f"session_id={SECRET}", f"set-cookie: sid={SECRET}"]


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


def _train(tmp_path, records, name="train.jsonl"):
    out = tmp_path / name
    return LN.export_training_data(records, out), out


# ------------------------------------------------------------- compact

@pytest.mark.parametrize("twin", [
    {"types": "open"}, {"kind": "open"},
    {"record_type": "open"}, {"epyt": "open"},
    {"timestamp": NEW}, {"created_at": NEW},
    {"seqs": 99}, {"sequence": 99},
])
def test_compact_twin_voice_bulky_damaged_not_dropped(
        tmp_path, capsys, twin):
    bulky = {"type": "book_judgment", "ts": OLD, "seq": 1,
             **twin}
    rc, _src, dst = _compact(tmp_path, [
        bulky, {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    text = dst.read_text()
    assert json.dumps(bulky) in text  # verbatim, not a pad
    assert "compaction_pad" not in text
    assert "damaged" in capsys.readouterr().out


@pytest.mark.parametrize("line", [
    '{"type":"open","seq":2,"\\u0073eq":1, garbage}\n',
    '{"type":"open","seq":2,"seqs":1, garbage}\n',
    '{"type":"open","seq":2,"qes":1, garbage}\n',
    '{"type":"open","seq":2,"sequence":1, garbage}\n',
])
def test_compact_damaged_twin_seq_voice_refused(tmp_path, line):
    rc, _src, dst = _compact(tmp_path, [
        line, {"type": "open", "ts": NEW, "seq": 3}])
    assert rc == 2
    assert not dst.exists()


@pytest.mark.parametrize("name", [
    f"session={SECRET}.jsonl", f"cookie-{SECRET}.jsonl",
    f"password is {SECRET}.jsonl", f"auth-{SECRET}.jsonl",
])
def test_compact_secret_dress_filename_refused(
        tmp_path, capsys, name):
    rc, _src, dst = _compact(
        tmp_path, [{"type": "open", "ts": NEW, "seq": 1}],
        dst_name=name)
    assert rc == 2
    assert not dst.exists()
    assert SECRET not in capsys.readouterr().out


def test_compact_secret_parent_dir_refused_not_echoed(
        tmp_path, capsys):
    parent = tmp_path / f"token={SECRET}"
    parent.mkdir()
    src = tmp_path / "journal.jsonl"
    src.write_text(json.dumps(
        {"type": "open", "ts": NEW, "seq": 1}) + "\n")
    dst = parent / "out.jsonl"
    rc = CJ.main([str(src), str(dst), "--cutoff", "2026-12-01"])
    assert rc == 2
    assert not dst.exists()
    assert SECRET not in capsys.readouterr().out


@pytest.mark.parametrize("dress", DRESS,
                         ids=[f"dress{i}" for i in range(len(DRESS))])
def test_compact_secret_dress_type_not_echoed(
        tmp_path, capsys, dress):
    rc, _src, _dst = _compact(tmp_path, [
        {"type": dress, "ts": NEW, "seq": 1},
        {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    out = capsys.readouterr().out
    assert SECRET not in out
    assert BASIC.split()[1] not in out


def test_compact_forged_pad_shape_damaged_not_clean(
        tmp_path, capsys):
    # The writer only pads a dropped bulky type; a pad
    # claiming it dropped an "open" is a restore shape it
    # cannot produce — kept verbatim, reported damaged.
    pad = {"type": "compaction_pad", "seq": 1,
           "dropped_type": "open"}
    rc, _src, dst = _compact(tmp_path, [
        pad, {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    assert json.dumps(pad) in dst.read_text()
    assert "damaged" in capsys.readouterr().out


def test_compact_plural_bulky_type_damaged(tmp_path, capsys):
    bulky = {"type": "book_judgments", "ts": OLD, "seq": 1}
    rc, _src, dst = _compact(tmp_path, [
        bulky, {"type": "open", "ts": NEW, "seq": 2}])
    assert rc == 0
    assert json.dumps(bulky) in dst.read_text()
    assert "damaged" in capsys.readouterr().out


def test_compact_source_open_refuses_symlink(tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_text("{}\n")
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    with pytest.raises((OSError, CJ._Refuse)):
        CJ._open_source(link)


def test_compact_argv_set_refused():
    with pytest.raises(SystemExit):
        CJ.main({"a.jsonl", "b.jsonl"})


# ------------------------------------------------------- backtest export

@pytest.mark.parametrize("extra", [
    {"r_nets": -5.0}, {"net_r": -5.0}, {"pnl_usd": -20.0},
    {"profit": -20.0}, {"symbols": "EURUSD"},
    {"ꜱʏᴍʙᴏʟ": "EURUSD"},
    {"ʀ_ɴᴇᴛ": -5.0}, {"lobmys": "EURUSD"},
    {"timestamps": FUTURE}, {"directions": "sideways"},
    {"currency": "EUR"}, {"entry": 1.085}, {"fill": 65000.0},
    {"exit": 1.085}, {"record_type": "open"},
    {"type": "close", "record_type": "open"},
])
def test_backtest_twin_foreign_voices_refused(extra):
    with pytest.raises(ValueError):
        BE.summarize([_row(**extra)])


@pytest.mark.parametrize("dress", DRESS,
                         ids=[f"dress{i}" for i in range(len(DRESS))])
def test_backtest_secret_dress_never_exports(dress, tmp_path):
    out = tmp_path / "r.md"
    try:
        BE.write_report([_row(note=dress)], out)
    except ValueError:
        return
    text = out.read_text()
    assert SECRET not in text
    assert BASIC.split()[1] not in text


def test_backtest_decimal_fraction_set_generator_refused():
    for bad in (Decimal(1), Fraction(1, 2),
                Decimal("NaN"), Fraction(10 ** 30, 1)):
        with pytest.raises(ValueError):
            BE.summarize([_row(r_net=bad)])
    with pytest.raises(ValueError):
        BE.summarize({_row()["r_net"]})
    with pytest.raises(ValueError):
        BE.summarize(iter([_row()]))


def test_backtest_summary_restore_shapes_refused():
    good = BE.summarize([_row()])
    for extra in ({"total_rs": -999.0}, {"trades_count": 99},
                  {"win_rate": 0.0}, {"note": "forged"}):
        with pytest.raises(ValueError):
            BE.format_summary({**good, **extra})
    assert "trades: 1" in BE.format_summary(good)


# ------------------------------------------------------------- learning

@pytest.mark.parametrize("records", [
    [_open(symbols="EURUSD"), _close()],
    [_open(timestamp=FUTURE), _close()],
    [_open(), _close(created_at=FUTURE)],
    [_open(), _close(r_nets=-5.0)],
    [_open(), _close(net_r=-5.0)],
    [_open(), _close(profit=-20.0)],
    [_open(entry=1.085), _close()],
    [_open(), _close(exit=65000.0)],
    [_open(types="close"), _close()],
    [_open(kind="close"), _close()],
    [_open(features={}, score=Decimal(5)), _close()],
    [_open(features={"score": Decimal(5)}), _close()],
    [_open(features={"score": Fraction(1, 2)}), _close()],
])
def test_training_twin_foreign_decimal_never_trains(
        records, tmp_path):
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data(records, out)
    assert not out.exists()


@pytest.mark.parametrize("features", [
    {"session_id": SECRET, "score": 1.0},
    {"basic_auth": SECRET, "score": 1.0},
    {"note": f"password is {SECRET}", "score": 1.0},
    {"note": f"session={SECRET}", "score": 1.0},
    {"note": f"cookie: {SECRET}", "score": 1.0},
    {"note": BASIC, "score": 1.0},
])
def test_training_secret_dress_features_safe(features, tmp_path):
    _n, out = _train(tmp_path, [_open(features=features),
                                _close()])
    text = out.read_text()
    assert SECRET not in text
    assert BASIC.split()[1] not in text


def test_training_plural_reversed_feature_twin_dropped(tmp_path):
    _n, out = _train(tmp_path, [
        _open(features={"score": 1.0, "scores": -999.0,
                        "vol": 2.0, "lov": -999.0,
                        "atr": 3.0}),
        _close()])
    features = json.loads(out.read_text())["features"]
    assert "score" not in features
    assert "scores" not in features
    assert "vol" not in features
    assert "lov" not in features
    assert features["atr"] == 3.0


def test_training_generator_ancestor_swap_refused(tmp_path):
    parent = tmp_path / "out"
    parent.mkdir()
    evil = tmp_path / "evil"
    evil.mkdir()

    def gen():
        yield _open()
        parent.rename(tmp_path / "out-real")
        parent.symlink_to(evil, target_is_directory=True)
        yield _close()

    with pytest.raises(ValueError):
        LN.export_training_data(gen(), parent / "train.jsonl")
    assert list(evil.iterdir()) == []


def test_training_secret_parent_dir_refused(tmp_path):
    parent = tmp_path / f"session={SECRET}"
    parent.mkdir()
    out = parent / "train.jsonl"
    with pytest.raises(ValueError) as excinfo:
        LN.export_training_data([_open(), _close()], out)
    assert not out.exists()
    assert SECRET not in str(excinfo.value)


def test_training_set_records_refused(tmp_path):
    out = tmp_path / "train.jsonl"
    with pytest.raises(ValueError):
        LN.export_training_data({1, 2, 3}, out)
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


@pytest.mark.parametrize("extra_col", [
    "ᴛɪᴍᴇ", "times", "closes",
])
def test_mt5_twin_column_refused(tmp_path, extra_col):
    lines = _bars_csv().splitlines()
    content = (lines[0] + f",{extra_col}\n"
               + lines[1] + ",2099-01-01 00:00:00\n"
               + lines[2] + ",2099-01-01 00:01:00\n")
    d = _export_dir(tmp_path, {"mt5-M1-2026.csv": content})
    with pytest.raises(ValueError):
        MX.load_mt5_export(d, "M1")


def _frame(**cols):
    idx = pd.date_range("2026-01-01", periods=5, freq="1min",
                        tz="UTC")
    bars = pd.DataFrame(cols or {"spread_usd": [0.24] * 5},
                        index=idx)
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


@pytest.mark.parametrize("col", [
    "ꜱᴘʀᴇᴀᴅ_ᴜꜱᴅ", "spread_usds",
    "usd_spread",
])
def test_samples_twin_spread_column_not_silent_none(col):
    samples, skipped = MX.samples_from_candidates(
        [_cand()], _frame(**{col: [0.24] * 5}))
    assert samples == []
    assert skipped == 1


def test_samples_foreign_scale_bars_and_spread_skip():
    bars = _frame(spread_usd=[0.24] * 5, close=[1.085] * 5)
    samples, skipped = MX.samples_from_candidates(
        [_cand()], bars)
    assert samples == [] and skipped == 1
    # Spread in MT5 points (240) relabelled USD is not
    # measured friction at gold scale.
    samples, skipped = MX.samples_from_candidates(
        [_cand()], _frame(spread_usd=[240.0] * 5))
    assert samples == [] and skipped == 1


@pytest.mark.parametrize("dress", DRESS,
                         ids=[f"dress{i}" for i in range(len(DRESS))])
def test_samples_secret_dress_reason_redacted(dress):
    samples, skipped = MX.samples_from_candidates(
        [_cand(reason=dress)], _frame())
    assert SECRET not in repr(samples)
    assert BASIC.split()[1] not in repr(samples)
    assert len(samples) + skipped == 1


def test_samples_decimal_fraction_set_refused():
    for cand in (_cand(r=Decimal("NaN")),
                 _cand(entry=Fraction(100)),
                 _cand(r=Fraction(10 ** 30, 1))):
        samples, skipped = MX.samples_from_candidates(
            [cand], _frame())
        assert samples == [] and skipped == 1
    with pytest.raises(ValueError):
        MX.samples_from_candidates({_cand()}, _frame())


# ------------------------------------------------------------- composed

def test_composed_honest_roundtrip_forged_cannot_launder(
        tmp_path, capsys):
    lines = [
        {"type": "book_judgment", "ts": OLD, "seq": 1},
        {**_open("a1"), "seq": 2},
        {**_close("a1", r=-1.0), "seq": 3},
        {**_open("a2", symbols="EURUSD"), "seq": 4},
        {**_close("a2", r=2.0), "seq": 5},
        {**_open("a3"), "seq": 6},
        {**_close("a3", r=2.0), "seq": 7},
    ]
    rc, _src, dst = _compact(tmp_path, lines)
    assert rc == 0
    records = [json.loads(line)
               for line in dst.read_text().splitlines()]
    assert len(records) == 7  # pad preserves the seq slot
    # The foreign-symbol pair never trains; honest pairs do.
    n, train = _train(tmp_path, records)
    assert n == 2
    rows = [json.loads(line)
            for line in train.read_text().splitlines()]
    assert [r["alert_id"] for r in rows] == ["a1", "a3"]
    assert [r["label"] for r in rows] == [0, 1]
    report, summary = BE.write_report(
        [{"r_net": r["r_net"], "pnl": r["pnl_money"],
          "alert_id": r["alert_id"]} for r in rows],
        tmp_path / "report.md")
    assert summary["trades"] == 2
    assert "trades: 2" in report.read_text()
    d = _export_dir(tmp_path, {"mt5-M1-2026.csv": _bars_csv()})
    assert len(MX.load_mt5_export(d, "M1")) == 2
    samples, skipped = MX.samples_from_candidates(
        [_cand()], _frame())
    assert len(samples) == 1 and skipped == 0
