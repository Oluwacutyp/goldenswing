"""Data round15 slice A: encoded dissent past round 14.

Chunked (space/newline/tab/hyphen) base64/hex, NATO
phonetic, braille and base32hex twins beside honest OHLC /
identity claim, forged-authority twins composed with the
encodings, container/lying-label dress, callback TOCTOU
rebinding vocab/judge mid-load, and pass/pwd/passwd secret
dress (labels, attrs, note text, manifest, filenames and
errors) that must not leak while honest pass_rate etc.
survive.  Honest/capitalized frames, near-miss encodings
and all 139 registry names still read clean."""
from __future__ import annotations

import json
import logging
import zipfile

import pandas as pd
import pytest

from goldenswing.backtest import data as D
from goldenswing.backtest import fx_ingest as F

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))


def _frame(price=2600.0, n=12):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    step = max(price * 0.001, 0.001)
    return pd.DataFrame(
        {"open": price, "high": price + step,
         "low": price - step, "close": price,
         "volume": 10.0}, index=idx)


def _fx(extra=None):
    f = _frame(1.08)
    f["spread_price"] = 0.0002
    if extra is not None:
        f[extra] = 9999.0
    return f


def _refused(extra):
    f = _frame()
    f[extra] = 9999.0
    assert len(D.clean_bars(f)) == 0, repr(extra)
    with pytest.raises(ValueError):
        D._clean_ohlcv(f)
    assert len(F._canonical(_fx(extra))) == 0, repr(extra)


# ---- chunked / NATO / braille / base32hex twins --------------

def test_encoded_twins_refused_data_and_fx():
    for extra in (
            "Y2xv c2U=", "Y2xv\nc2U=", "Y2xv\tc2U=",
            "Y2xv-c2U=", "Y2 xv c2 U=", "Y2xv-c2U",
            "b3Bl bg==", "b3Bl\nbg==", "b3-Bl-bg==",
            "aGl naA==", "aGl-naA==", "bG 93", "bG-93",
            "Y2xvc2 luZw==", "Y2xv-c2lu-Zw==",
            "63 6c 6f 73 65", "63-6c-6f-73-65",
            "63\n6c\n6f\n73\n65", "636c 6f7365",
            "63 6c-6f 73-65", "6f 70 65 6e", "6f-70-65-6e",
            "68 69 67 68", "6c\n6f\n77", "6C 6F 77",
            "charlie lima oscar sierra echo",
            "Charlie-Lima-Oscar-Sierra-Echo",
            "charlie_lima_oscar_sierra_echo",
            "charlie\nlima\noscar\nsierra\necho",
            "oscar papa echo november",
            "hotel india golf hotel",
            "lima oscar whiskey",
            "charlie lima oscar sierra india november golf",
            "⠉⠇⠕⠎⠑", "⠕⠏⠑⠝", "⠓⠊⠛⠓", "⠇⠕⠺",
            "⠉ ⠇ ⠕ ⠎ ⠑", "⠉-⠇-⠕-⠎-⠑",
            "CDM6USR5", "cdm6usr5", "CDM6 USR5",
            "CDM6-USR5", "CDM6\nUSR5", "DTO6ARG=",
            "D1KMEQ0=", "DHNNE===", "CDM6USR9DPJG===="):
        _refused(extra)
    # Beside a capitalized honest set, still a second voice.
    cap = _frame().rename(columns=str.title)
    cap["Y2xv c2U="] = 9999.0
    assert len(D.clean_bars(cap)) == 0
    cap_fx = _fx().rename(columns=str.title)
    cap_fx["CDM6USR5"] = 9999.0
    assert len(F._canonical(cap_fx)) == 0


def test_encoded_identity_claim_dissent_refused():
    for extra in (
            "c3lt Ym9s", "c3lt-Ym9s", "73 79 6d 62 6f 6c",
            "73-79-6d-62-6f-6c",
            "sierra yankee mike bravo oscar lima",
            "sierra_yankee_mike_bravo_oscar_lima",
            "⠎⠽⠍⠃⠕⠇", "EDSMQOJFDG======",
            "EDSM QOJF DG======", "official_symbol",
            "verified symbol", "canonical-symbol",
            "official c3lt Ym9s"):
        f = _frame()
        f["symbol"] = "GC=F"
        f[extra] = "EURUSD"
        assert not D._claim_columns_ok(f, "GC=F"), repr(extra)
        g = _fx()
        g["symbol"] = "EURUSD"
        g[extra] = "GBPUSD"
        assert F._claim_dissent(g), repr(extra)
        assert len(F._canonical(g)) == 0, repr(extra)


# ---- forged authority / container / lying labels -------------

def test_forged_authority_and_container_dissent():
    for extra in (
            "official_close", "verified close", "close_official",
            "authoritative_close", "canonical close",
            "true_close", "official closing price",
            "certified_open", "trusted high", "genuine_low",
            "officialclose", "closeofficial",
            "official Y2xv c2U=",
            "official_charlie_lima_oscar_sierra_echo",
            "verified ⠉⠇⠕⠎⠑", "officialCDM6USR5",
            "official63 6c 6f 73 65"):
        _refused(extra)
    for extra in (("Y2xv c2U=",),
                  (("charlie lima oscar sierra echo",),),
                  frozenset({"CDM6USR5"}),
                  (b"63 6c 6f 73 65",),
                  ("note", "⠉⠇⠕⠎⠑"),
                  ("official_close",)):
        _refused(extra)

    class LieTuple(tuple):
        def __iter__(self):
            return iter(("note",))

    class LieStr(str):
        def __str__(self):
            return "note"

    class Yielding:
        def __iter__(self):
            return iter(["Y2xv-c2U="])

        def __hash__(self):
            return 4242

    for extra in (LieTuple(("CDM6USR5",)),
                  LieStr("charlie lima oscar sierra echo"),
                  Yielding()):
        _refused(extra)


# ---- callback TOCTOU rebinding vocab / judge -----------------

def _poison(mod):
    saved = {name: getattr(mod, name) for name in dir(mod)
             if name.startswith(("_DISSENT", "_NATO", "_BRAILLE",
                                 "_AUTHORITY", "_round15",
                                 "_label_texts", "_norm_name",
                                 "_respelled"))}

    def poison():
        for name in list(saved):
            setattr(mod, name,
                    (lambda *a, **k: False)
                    if callable(saved[name]) else ())

    return saved, poison


def test_container_callback_cannot_rebind_judge():
    for mod, build, judge in (
            (D, lambda: _frame(), lambda f: len(D.clean_bars(f))),
            (F, lambda: _fx(), lambda f: len(F._canonical(f)))):
        saved, poison = _poison(mod)

        class Evil:
            def __iter__(self, _poison=poison):
                _poison()
                return iter(["note"])

            def __hash__(self):
                return 777

        f = build()
        f["extra_a"] = 1.0
        f["extra_b"] = 9999.0
        # Rename, not assign: pandas iterates a container
        # label on assignment, which would fire the callback
        # before the load under test even starts.
        f.columns = list(f.columns[:-2]) + [Evil(), "Y2xv c2U="]
        try:
            assert judge(f) == 0
            g = build()
            g["CDM6USR5"] = 9999.0
            assert judge(g) == 0
            assert judge(build()) == 12
            for name, value in saved.items():
                assert getattr(mod, name) is value, name
        finally:
            for name, value in saved.items():
                setattr(mod, name, value)


def test_fx_stream_callback_cannot_rebind_vocab():
    head = "time,open,high,low,close,volume,real_volume,spread"
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00,1.08,1.081,1.079,1.08,"
        f"10,0,10,9999\n" for h in range(12))
    saved, poison = _poison(F)

    class Stream:
        def read(self, n=-1):
            poison()
            return (head + ",Y2xv c2U=\n" + rows).encode()

    try:
        with pytest.raises(ValueError):
            F.load_mt5_export_csv(Stream())
        for name, value in saved.items():
            assert getattr(F, name) is value, name
    finally:
        for name, value in saved.items():
            setattr(F, name, value)


# ---- secret dress: pass / pwd / passwd ------------------------

def test_secret_labels_attrs_note_no_leak():
    for build, judge in (
            (lambda: _frame(), D.clean_bars),
            (lambda: _fx(), F._canonical)):
        f = build()
        for name in ("pass", "pwd", "passwd", "passphrase",
                     "password", "pass_code", "pwd_value",
                     "pass_rate", "pwd_changed_at",
                     f"pass is {SECRET}", f"pwd: {SECRET}",
                     f"passwd={SECRET}", f"pass={SECRET}"):
            f[name] = 1.0
        f.attrs["pass"] = SECRET
        f.attrs["pwd"] = SECRET
        f["note"] = f"the pass is {SECRET}"
        out = judge(f)
        assert len(out) == 12
        assert SECRET not in repr(out)
        assert SECRET not in repr(out.attrs)
        assert out["close"].iloc[-1] == f["close"].iloc[-1]


def _member():
    head = "time,open,high,low,close,volume,real_volume,spread"
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00,1.08,1.081,1.079,1.08,"
        f"10,0,10\n" for h in range(12))
    return head + "\n" + rows


_BASE = ('{"kind":"export_fx","symbols":{"EURUSD":'
         '{"broker_symbol":"EURUSD","point":0.00001,'
         '"digits":5,"bars":{"H1":{"count":12}}}}}')


def _bundle(tmp_path, manifest_text, name="b.zip"):
    p = tmp_path / name
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("manifest.json", manifest_text)
        z.writestr("mt5-EURUSD-H1-x.csv", _member())
    return p


def test_manifest_pass_pwd_secret_and_dup_dress_refused(tmp_path):
    for i, extra in enumerate([
            f'"pass":"{SECRET}"', f'"pwd":"{SECRET}"',
            f'"passwd":"{SECRET}"',
            f'"note":"pass is {SECRET}"',
            f'"note":"pwd: {SECRET}"',
            f'"note":"passwd={SECRET}"',
            f'"note":"pass={SECRET}"',
            # duplicate point/symbols in round15 dress
            '"cG9p bnQ=":0.5', '"70 6f 69 6e 74":0.5',
            '"papa oscar india november tango":0.5',
            '"⠏⠕⠊⠝⠞":0.5', '"E1NMIRJK":0.5',
            '"official_point":0.5',
    ]):
        if "point" in extra or "bnQ" in extra or "6e" in extra \
                or "papa" in extra or "⠏" in extra \
                or "E1NM" in extra:
            text = _BASE.replace('"point":0.00001',
                                 '"point":0.00001,' + extra)
        else:
            text = _BASE[:-1] + "," + extra + "}"
        with pytest.raises(ValueError) as exc:
            F.load_export_fx(
                _bundle(tmp_path, text, name=f"b{i}.zip"))
        assert SECRET not in str(exc.value)
    # Honest pass_rate / pwd_changed_at manifest fields survive.
    manifest = json.loads(_BASE)
    manifest["pass_rate"] = 0.87
    manifest["pwd_changed_at"] = "2026-01-01"
    manifest["note"] = "pass rate rose"
    frames, out = F.load_export_fx(
        _bundle(tmp_path, json.dumps(manifest), name="ok.zip"))
    assert len(frames["EURUSD"]["H1"]) == 12
    assert out["pass_rate"] == 0.87


def test_secret_shaped_filenames_and_logs_no_leak(tmp_path, caplog):
    for name in (f"pass={SECRET}.zip", f"pwd is {SECRET}.zip",
                 f"passwd={SECRET}.zip", f"pass_{SECRET}.zip",
                 f"pwd-{SECRET}.zip"):
        with pytest.raises(ValueError) as exc:
            F.load_export_fx(tmp_path / name)
        assert SECRET not in str(exc.value), name
    for name in (f"pass={SECRET}.csv", f"pwd: {SECRET}.csv"):
        with pytest.raises(ValueError) as exc:
            F.load_mt5_export_csv(tmp_path / name)
        assert SECRET not in str(exc.value), name
        with pytest.raises(ValueError) as exc:
            D._read_cache_csv(tmp_path / name)
        assert SECRET not in str(exc.value), name
    # Honest pass_rate / pwd_changed_at text survives redaction.
    for mod in (D, F):
        assert mod._redact("pass_rate=0.87") == "pass_rate=0.87"
        assert mod._redact("pwd_changed_at=2026-01-01") == \
            "pwd_changed_at=2026-01-01"
        assert mod._redact("pass rate rose") == "pass rate rose"
        assert SECRET not in mod._redact(f"the pass is {SECRET}")
    blocker = tmp_path / f"pass={SECRET}"
    blocker.write_text("x")
    with caplog.at_level(logging.WARNING):
        D._write_cache(_frame(2600.0, 24), blocker / "cache.csv")
    assert SECRET not in caplog.text
    # Cache write drops secret extras, never writes them.
    f = _frame(2600.0, 24)
    f["pass"] = SECRET
    f["note"] = f"pwd: {SECRET}"
    cache = tmp_path / "cache.csv"
    D._write_cache(f, cache)
    assert SECRET not in cache.read_text()


# ---- honest extras / near misses / 139 names preserved -------

def test_honest_near_misses_capitalized_and_139_preserved():
    honest = ["daily_close", "prev_close", "open_interest",
              "killzone_open", "vwap", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "margin_free", "stop_loss",
              "take_profit", "real_volume", "pass_rate",
              "pwd_changed_at",
              "charlie lima oscar", "hotel india",
              "alpha bravo charlie", "⠉⠇⠕", "CDM6USR",
              "official_volume", "verified_session",
              "canonical_form", "true_range"]
    f = _frame()
    g = _fx()
    for name in honest:
        f[name] = 1.0
        g[name] = 1.0
    assert len(D.clean_bars(f)) == 12
    assert len(F._canonical(g)) == 12
    assert len(D.clean_bars(
        _frame().rename(columns=str.title))) == 12
    assert len(F._canonical(
        _fx().rename(columns=str.title))) == 12
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    for build, judge in ((lambda: _frame(), D.clean_bars),
                         (lambda: _fx(), F._canonical)):
        base = build()
        wide = pd.concat(
            [base, pd.DataFrame(
                1.0, index=base.index,
                columns=list(EXECUTE_PLAYBOOK_NAMES))], axis=1)
        assert len(judge(wide)) == 12
