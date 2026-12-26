"""Data round16 slice B: fx_ingest + mt5_native_data.

Round16 births past data15a/b: base85/ascii85 (framed,
chunked) / uu / morse / punycode-homoglyph twins,
reversed/rot13/atbash/caesar synonyms, chunk separators
past round15, standard base32, and forged authority
whose claim is a new synonym (real/actual/approved/
validated/authorised/attested/endorsed/sanctioned/
legitimate/legit/officially/accredited/confirmed/
recognized/recognised/vetted/proven), obfuscated,
transformed, encoded or spelled (NATO/morse) beside
the honest column read as honest extras on the fx and
native surfaces.  A permissive injected judge cannot
mint the twin, and a container/copy/value callback
rebinding the native judge machinery mid-load cannot
widen this load or the next.  Honest fields (fx
official/approved_volume, real_volume, true_range,
canonical_form, pass_rate), near misses, exact-hair
band/geometry/spread edges and all 139 registry names
still read clean.  Secrets are runtime-assembled."""
from __future__ import annotations

import base64
import zipfile

import pandas as pd
import pytest

from goldenswing.backtest import fx_ingest as F
from goldenswing.backtest import mt5_native_data as nd

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))


def _fx(extra=None, value=9999.0, n=12):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    f = pd.DataFrame(
        {"open": 1.08, "high": 1.081, "low": 1.079,
         "close": 1.08, "volume": 10.0,
         "spread_price": 0.0002}, index=idx)
    if extra is not None:
        f[extra] = value
    return f


def _bars(extra=None, value=9999.0, n=48):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    f = pd.DataFrame(
        {"time": idx, "open": 2600.0, "high": 2601.0,
         "low": 2599.0, "close": 2600.0, "volume": 10.0})
    if extra is not None:
        f[extra] = value
    return f


def _ticks(extra=None, value=9999.0, n=10):
    t = pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=n,
                               freq="min", tz="UTC"),
         "bid": 2600.0, "ask": 2600.2, "volume": 1.0})
    if extra is not None:
        t[extra] = value
    return t


_TWINS = (
    # base85 / ascii85 (framed, chunked) / uu / base32
    "V{C78Wd", "@r-()AH", "<~@r-()AH~>", "V{C7 8Wd",
    "@r-( )AH", "%8VQO<V4", "$;W!E;@", "'8VQO<VEN9P",
    "MNWG643F", "MNWG_643F", "MNWG/643F", "N5YGK3Q=",
    # chunk separators past round15
    "Y2xv/c2U=", "Y2xv:c2U=", "Y2xv;c2U=", "Y2xv|c2U=",
    "Y2xv,c2U=", "63:6c:6f:73:65", "63/6c/6f/73/65",
    "dm9s/dW1l",  # chunked volume twin (data stem)
    "63|6c|6f|73|65", "63_6c.6f/73:65",
    # morse, plain / slash / unicode dress
    "-.-. .-.. --- ... .", "-.-./.-../---/.../.",
    "−·−· ·−·· −−− ··· ·", "--- .--. . -.",
    # punycode homoglyph twins, symbol-leet stem
    "xn--lose-k6d", "xn--clse-1nd", "(lose",
    # transformed synonyms / stems / price affix
    "gnisolc", "gninepo", "pybfvat", "bcravat",
    "xolhv", "lkvm", "srts", "xolhrmt", "dmptf",
    "dmptjoh", "bknrd", "gnisolc_price", "xolhv_price",
    # authority synonyms, plain / glued / composed
    "real_close", "actual_close", "approved_close",
    "validated_close", "authorised_close",
    "authorized_close", "attested_close",
    "endorsed_close", "sanctioned_close",
    "legitimate_close", "legit_close",
    "officially_close", "accredited_close",
    "confirmed_close", "recognized_close",
    "recognised_close", "vetted_close", "proven_close",
    "approvedclose", "closeapproved", "approved_gnisolc",
    "approved_MNWG643F", "official_V{C78Wd",
    "official -.-. .-.. --- ... .", "official_gnisolc",
    "V{C78Wd_official",
    # obfuscated / transformed / encoded / spelled claim
    "offi\u200bcial_close", "officíal_close",
    "оfficial_close", "0fficial_close", "off1cial_close",
    "laiciffo_close", "bssvpvny_close",
    "b2ZmaWNpYWw=_close", "6f6666696369616c_close",
    ("oscar foxtrot foxtrot india charlie india "
     "alpha lima close"),
    ("oscar foxtrot foxtrot india charlie india "
     "alpha lima charlie lima oscar sierra echo"),
    "--- ..-. ..-. .. -.-. .. .- .-.. / -.-. .-.. --- ... .",
)


# ---- round16 twins: fx canonical / validate / ticks ----------

def test_fx_round16_twins_absent():
    for extra in _TWINS:
        assert len(F._canonical(_fx(extra))) == 0, repr(extra)
    for extra in ("approved_close", "V{C78Wd",
                  "xn--lose-k6d"):
        assert F.validate_frame(
            _fx(extra), "H1")["ok"] is False, repr(extra)
    for extra in (("V{C78Wd",), frozenset({"approved_close"}),
                  (b"-.-. .-.. --- ... .",),
                  ("note", "xn--lose-k6d")):
        assert len(F._canonical(_fx(extra))) == 0, repr(extra)
    # Identity claim in round16 dress beside the honest claim.
    for extra in ("approved_symbol", "real_symbol",
                  base64.b85encode(b"symbol").decode(),
                  "xn--ymbol-g2e",
                  "... -.-- -- -... --- .-.."):
        g = _fx(extra, "GBPUSD")
        g["symbol"] = "EURUSD"
        assert F._claim_dissent(g), repr(extra)
        assert len(F._canonical(g)) == 0, repr(extra)
    # Bid/ask twin in tick dress mints no bars.
    idx = pd.date_range("2026-01-05", periods=120,
                        freq="min", tz="UTC")
    ticks = pd.DataFrame({"bid": 1.08, "ask": 1.0802},
                         index=idx)
    assert len(F.bars_from_ticks(ticks, "M5")) > 0
    for extra in (base64.b85encode(b"bid").decode(),
                  "approved_bid", "-... .. -.."):
        t = ticks.copy()
        t[extra] = 9.9
        with pytest.raises(ValueError):
            F.bars_from_ticks(t, "M5")


def test_fx_csv_and_manifest_round16_dissent(tmp_path):
    head = ("time,open,high,low,close,volume,"
            "real_volume,spread")
    rows = "".join(
        f"2026-01-05 {h:02d}:00:00,1.08,1.081,1.079,1.08,"
        f"10,0,10,9999\n" for h in range(12))
    for extra in ("approved_close", "V{C78Wd",
                  "xn--lose-k6d"):
        with pytest.raises(ValueError):
            F.load_mt5_export_csv(
                _Stream((head + f",{extra}\n" + rows).encode()))
    base = ('{"kind":"export_fx","symbols":{"EURUSD":'
            '{"broker_symbol":"EURUSD","point":0.00001,'
            '"digits":5,"bars":{"H1":{"count":12}}}}}')
    member = head + "\n" + "".join(
        f"2026-01-05 {h:02d}:00:00,1.08,1.081,1.079,1.08,"
        f"10,0,10\n" for h in range(12))

    def bundle(text, name):
        p = tmp_path / name
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("manifest.json", text)
            z.writestr("mt5-EURUSD-H1-x.csv", member)
        return p

    for i, extra in enumerate([
            # duplicate point in round16 dress
            '"approved_point":0.5',
            f'"{base64.b85encode(b"point").decode()}":0.5',
            '"MNWG643F":0.5',  # base32 close beside symbols
            # secret key in round16 dress
            (f'"{base64.b85encode(b"token").decode()}":'
             f'"{SECRET}"'),
            f'"approved_token":"{SECRET}"',
    ]):
        if "point" in extra or "aBpd" in extra:
            text = base.replace(
                '"point":0.00001', '"point":0.00001,' + extra)
        elif "MNWG" in extra:
            text = base.replace(
                '"digits":5', '"digits":5,"close":1,' + extra)
        else:
            text = base[:-1] + "," + extra + "}"
        with pytest.raises(ValueError) as exc:
            F.load_export_fx(bundle(text, f"b{i}.zip"))
        assert SECRET not in str(exc.value), extra
    # Honest manifest still serves whole.
    frames, _ = F.load_export_fx(bundle(base, "ok.zip"))
    assert len(frames["EURUSD"]["H1"]) == 12


class _Stream:
    def __init__(self, raw):
        self.raw = raw

    def read(self, n=-1):
        return self.raw


# ---- round16 twins: native bars / ticks / files --------------

def test_native_round16_twins_refused(tmp_path):
    for extra in _TWINS:
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars(extra), "x")
    for extra in (("V{C78Wd",), frozenset({"approved_close"}),
                  (b"-.-. .-.. --- ... .",), b"close"):
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars(extra), "x")
    # Encoded symbol claim beside the honest claim.
    for extra in ("approved_symbol", "real_symbol",
                  base64.b85encode(b"symbol").decode(),
                  "xn--ymbol-g2e",
                  "... -.-- -- -... --- .-.."):
        f = _bars(extra, "EURUSD")
        f["symbol"] = "XAUUSDm"
        assert not nd._symbol_claim_ok(f, "XAUUSDm"), extra
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
    # Bid/ask/time twins beside honest ticks.
    for extra in (base64.b85encode(b"bid").decode(),
                  "approved_bid", "-... .. -..",
                  base64.b85encode(b"ask").decode(),
                  "approved_time"):
        with pytest.raises(ValueError):
            nd.dedupe_ticks(_ticks(extra))
        with pytest.raises(ValueError):
            nd.build_bars_from_ticks(_ticks(extra), "M5")
    # On disk: a round16 twin marks the TF missing; a tick
    # twin refuses loud, never served.
    _bars("approved_close").to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv", index=False)
    assert nd.coverage_report(tmp_path)["H1"].missing
    _ticks("approved_bid").to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path)
    # ticks_from_m1 mints nothing over a round16 twin.
    m1 = _bars(n=10).set_index("time")
    m1.index = pd.date_range("2026-01-05", periods=10,
                             freq="min", tz="UTC")
    assert nd.ticks_from_m1(m1)
    m1["V{C78Wd"] = 9999.0
    assert nd.ticks_from_m1(m1) == []


# ---- capability mint: injected judge cannot wave twins -------

def test_injected_judge_cannot_mint(tmp_path):
    permissive = lambda cols: False
    with pytest.raises(ValueError):
        nd._normalize_bars(_bars("approved_close"), "x",
                           _judge=permissive)
    with pytest.raises(ValueError):
        nd.dedupe_ticks(_ticks("approved_bid"),
                        _judge=permissive)
    with pytest.raises(ValueError):
        nd.build_bars_from_ticks(_ticks("approved_bid"),
                                 "M5", _judge=permissive)
    f = _bars("approved_symbol", "EURUSD")
    f["symbol"] = "XAUUSDm"
    assert not nd._symbol_claim_ok(f, "XAUUSDm",
                                   _judge=permissive)
    m1 = _bars(n=10).set_index("time")
    m1.index = pd.date_range("2026-01-05", periods=10,
                             freq="min", tz="UTC")
    m1["approved_close"] = 9999.0
    assert nd.ticks_from_m1(m1, _judge=permissive) == []
    _bars("approved_close").to_csv(
        tmp_path / "MT5_XAUUSDm_H1_native.csv", index=False)
    assert nd.coverage_report(
        tmp_path, _judge=permissive)["H1"].missing
    _ticks("approved_bid").to_csv(
        tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path, _judge=permissive)
    # fx respelled judge / redactor injection likewise.
    assert F._respelled_dup(
        ["close", "approved_close"],
        _norm=lambda c: c) is True
    assert SECRET not in F._redact(
        f"pass is {SECRET}", _base=lambda t: t,
        _dress=None, _honest=None)


# ---- callback / container mutation cannot widen the judge ----

def test_native_callback_mutation_cannot_widen():
    names = ("_respelled_dup", "_norm_name",
             "_canonical_columns", "_clean_numeric",
             "_CLAIM_NORMS", "_parse_times",
             "_encoded_dissent", "_text_dissent",
             "_AUTHORITY_WORDS", "_DISSENT_STEMS")
    saved = {n: getattr(nd, n) for n in names}

    def poison():
        nd._respelled_dup = lambda cols: False
        nd._norm_name = lambda c: str(c).lower()
        nd._canonical_columns = lambda df: df
        nd._CLAIM_NORMS = {}
        nd._encoded_dissent = lambda cols: False
        nd._text_dissent = lambda text: False
        nd._AUTHORITY_WORDS = frozenset()
        nd._DISSENT_STEMS = frozenset()

    class EvilLabel:
        def __iter__(self):
            poison()
            return iter(["note"])

        def __hash__(self):
            return 424242

    class EvilFrame(pd.DataFrame):
        @property
        def _constructor(self):
            return EvilFrame

        def copy(self, deep=True):
            poison()
            return pd.DataFrame.copy(self, deep=deep)

    class EvilFloat(float):
        def __float__(self):
            poison()
            return float.__float__(self)

    try:
        # Container label poisons mid-judge: the OPEN twin
        # beside it still refuses, this load and the next.
        f = _bars()
        f["extra_a"] = 1.0
        f["OPEN"] = 9999.0
        f.columns = list(f.columns[:-2]) + [EvilLabel(),
                                            "OPEN"]
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars("OPEN"), "x")
        assert len(nd._normalize_bars(_bars(), "x")) == 48
        for n, v in saved.items():
            assert getattr(nd, n) == v, n
        # Subclass copy probe poisons: same refusal.
        with pytest.raises(ValueError):
            nd._normalize_bars(EvilFrame(_bars("OPEN")), "x")
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars("approved_close"), "x")
        assert len(nd._normalize_bars(_bars(), "x")) == 48
        # Value callback poisons mid-load: next load still
        # judges round16 dress, honest still serves.
        f = _bars("approved_close")
        f["open"] = pd.array(
            [EvilFloat(2600.0)] + list(f["open"].iloc[1:]),
            dtype=object)
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
        with pytest.raises(ValueError):
            nd._normalize_bars(_bars("V{C78Wd"), "x")
        assert len(nd._normalize_bars(_bars(), "x")) == 48
        for n, v in saved.items():
            assert getattr(nd, n) == v, n
    finally:
        for n, v in saved.items():
            setattr(nd, n, v)


def test_fx_callback_mutation_round16_twin():
    saved = {n: getattr(F, n) for n in
             ("_claim_dissent", "_clean_numeric",
              "_round15_identity", "_AUTHORITY_WORDS")}

    class EvilLabel:
        def __iter__(self):
            F._claim_dissent = lambda df: False
            F._round15_identity = lambda text: None
            F._AUTHORITY_WORDS = frozenset()
            return iter(["note"])

        def __hash__(self):
            return 424243

    try:
        g = _fx()
        g["extra_a"] = 1.0
        g["approved_close"] = 9999.0
        g.columns = list(g.columns[:-2]) + [
            EvilLabel(), "approved_close"]
        assert len(F._canonical(g)) == 0
        assert len(F._canonical(_fx("V{C78Wd"))) == 0
        assert len(F._canonical(_fx())) == 12
        for n, v in saved.items():
            assert getattr(F, n) is v, n
    finally:
        for n, v in saved.items():
            setattr(F, n, v)


# ---- honest extras / near misses / hairs / 139 preserved -----

def test_honest_near_misses_hairs_and_139_preserved():
    honest_fx = ["official_volume", "approved_volume",
                 "real_volume", "legit_volume",
                 "confirmed_volume", "true_range",
                 "canonical_form", "validated_session",
                 "primary_close", "source_close",
                 "session_close", "prev_close",
                 "close_price", "open_interest", "pass_rate",
                 "pwd_changed_at", "xn--volume-",
                 "xn--mnchen-3ya", "old", "stir", "gnisol",
                 "xolh", "charlie lima oscar"]
    g = _fx()
    for name in honest_fx:
        g[name] = 1.0
    assert len(F._canonical(g)) == 12
    assert len(F._canonical(
        _fx().rename(columns=str.title))) == 12
    # Native doctrine (data15b): authority+volume is a
    # second voice there; the rest of the honest set serves.
    honest_nd = [n for n in honest_fx
                 if n not in ("official_volume",
                              "approved_volume",
                              "legit_volume",
                              "confirmed_volume")]
    f = _bars()
    f["symbol"] = "XAUUSDm"
    for name in honest_nd:
        f[name] = 2600.0
    assert len(nd._normalize_bars(f, "x")) == 48
    assert len(nd._normalize_bars(
        _bars().rename(columns=str.title), "x")) == 48
    assert len(nd.dedupe_ticks(
        _ticks().rename(columns=str.title))) == 10
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    wide = pd.concat(
        [_fx(), pd.DataFrame(
            1.0, index=_fx().index,
            columns=list(EXECUTE_PLAYBOOK_NAMES))], axis=1)
    assert len(F._canonical(wide)) == 12
    f = _bars()
    for name in EXECUTE_PLAYBOOK_NAMES:
        f[name] = 1.0
    assert len(nd._normalize_bars(f, "x")) == 48
    # Exact hairs: band edge honest, a hair below foreign;
    # geometry hair inside tolerance serves, past it refuses;
    # spread == close is measured, a hair above is unknown.
    edge = _bars()
    edge[["open", "high", "low", "close"]] = 50.0
    assert nd._scale_ok_frame(
        nd._normalize_bars(edge, "x"), "XAUUSDm") is True
    edge[["open", "high", "low", "close"]] = 49.999999
    assert nd._scale_ok_frame(
        nd._normalize_bars(edge, "x"), "XAUUSDm") is False
    f = _bars()
    f.loc[0, "high"] = 2600.0 - 5e-10
    assert len(nd._normalize_bars(f, "x")) == 48
    f.loc[0, "high"] = 2600.0 - 2e-9
    with pytest.raises(ValueError):
        nd._normalize_bars(f, "x")
    g = _fx()
    g["spread_price"] = 1.08
    assert F._canonical(g)["spread_price"].iloc[0] == 1.08
    g["spread_price"] = 1.08 + 1e-12
    assert pd.isna(F._canonical(g)["spread_price"].iloc[0])
    # Secret dress stays an honest extra, never in the record.
    g = _fx()
    g["pass"] = SECRET
    g["note"] = f"pwd: {SECRET}"
    out = F._canonical(g)
    assert len(out) == 12
    assert SECRET not in repr(out)
    f = _bars()
    f["pass"] = SECRET
    assert SECRET not in repr(nd._normalize_bars(f, "x"))
