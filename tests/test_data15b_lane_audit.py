"""Data round15 slice B: MT5 native + MTF loader audit.

Round15 shapes past data14b / reader15a: chunked
(space/newline/tab/hyphen) base64/hex, NATO phonetic,
braille and base32hex dissent/twin columns beside the
honest OHLC/volume/tick/symbol claim, forged-authority
twins (official/verified/canonical/true/certified/
trusted/genuine + stem, composed with encoded), the same
dissent in container dress / lying labels, a value
callback rebinding the vocab/judge mid-load, and
pass/pwd/passwd secret dress (columns, filenames,
provenance, errors) that must not leak while honest
pass_rate, capitalized frames and the 139 registry names
still serve."""
import pandas as pd
import pytest

from goldenswing.backtest import mt5_native_data as nd
from goldenswing.backtest import mtf_data as mtf


def _bars(price=2600.0, n=48):
    idx = pd.date_range("2026-01-05", periods=n, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"time": idx, "open": [price] * n,
         "high": [price + 1] * n, "low": [price - 1] * n,
         "close": [price] * n, "volume": [10.0] * n})


def _ticks(n=10, bid=2600.0):
    return pd.DataFrame(
        {"time": pd.date_range("2026-01-05", periods=n,
                               freq="min", tz="UTC"),
         "bid": [bid] * n, "ask": [bid + 0.2] * n,
         "volume": [1.0] * n})


def _secret():
    return "".join(chr(c) for c in (
        104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
        114, 101, 116, 45, 120, 57))


# ---- chunked / NATO / braille / base32hex twins --------------

def test_encoded_twins_refused_native_bars():
    for extra in (
            # chunked base64 of close/open/high/low/closing
            "Y2xv c2U=", "Y2xv\nc2U=", "Y2xv\tc2U=",
            "Y2xv-c2U=", "Y2 xv c2 U=", "Y2xv-c2U",
            "b3Bl bg==", "b3Bl\nbg==", "b3-Bl-bg==",
            "aGl naA==", "aGl-naA==", "bG 93", "bG-93",
            "Y2xvc2 luZw==", "Y2xv-c2lu-Zw==",
            # chunked hex of close/open/high/low
            "63 6c 6f 73 65", "63-6c-6f-73-65",
            "63\n6c\n6f\n73\n65", "636c 6f7365",
            "63 6c-6f 73-65", "6f 70 65 6e", "6f-70-65-6e",
            "68 69 67 68", "6c\n6f\n77", "6C 6F 77",
            # NATO phonetic stems
            "charlie lima oscar sierra echo",
            "Charlie-Lima-Oscar-Sierra-Echo",
            "charlie_lima_oscar_sierra_echo",
            "charlie\nlima\noscar\nsierra\necho",
            "oscar papa echo november",
            "hotel india golf hotel",
            "lima oscar whiskey",
            "charlie lima oscar sierra india november golf",
            # braille stems, plain and chunked
            "⠉⠇⠕⠎⠑", "⠕⠏⠑⠝", "⠓⠊⠛⠓", "⠇⠕⠺",
            "⠉ ⠇ ⠕ ⠎ ⠑", "⠉-⠇-⠕-⠎-⠑",
            # base32hex stems, plain/lower/chunked
            "CDM6USR5", "cdm6usr5", "CDM6 USR5",
            "CDM6-USR5", "CDM6\nUSR5", "DTO6ARG=",
            "D1KMEQ0=", "DHNNE===", "CDM6USR9DPJG====",
            # encoded volume/time twins beside the honest
            # volume/time columns (data fields, not extras)
            "dm9s dW1l", "dm9s-dW1l",
            "76 6f 6c 75 6d 65", "EPNMOTBDCK======",
            "tango india mike echo",
            "dGlt ZQ==", "74 69 6d 65"):
        f = _bars()
        f[extra] = 9999.0
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
    # A chunked twin beside a capitalized honest set is
    # still a second voice.
    f = _bars().rename(columns=str.title)
    f["Y2xv c2U="] = 9999.0
    with pytest.raises(ValueError):
        nd._normalize_bars(f, "x")
    # ticks_from_m1: a twin beside honest OHLC mints none.
    m1 = _bars(n=10).set_index("time")
    m1.index = pd.date_range("2026-01-05", periods=10,
                             freq="min", tz="UTC")
    assert nd.ticks_from_m1(m1)
    m1["CDM6USR5"] = 9999.0
    assert nd.ticks_from_m1(m1) == []


def test_encoded_symbol_claim_and_tick_twins(tmp_path):
    # Encoded symbol/instrument/currency/timezone claim
    # names beside the honest symbol claim: a foreign
    # value under an encoded claim name is foreign tape.
    for extra in (
            "c3lt Ym9s", "c3lt-Ym9s", "73 79 6d 62 6f 6c",
            "sierra yankee mike bravo oscar lima",
            "⠎⠽⠍⠃⠕⠇", "EDSMQOJFDG======",
            "aW5z dHJ1 bWVu dA==",
            ("india november sierra tango romeo uniform "
             "mike echo november tango"),
            "Y3Vy cmVu Y3k=", "dGlt ZXpv bmU="):
        f = _bars()
        f["symbol"] = "XAUUSDm"
        f[extra] = "EURUSD"
        assert not nd._symbol_claim_ok(f, "XAUUSDm"), extra
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
    # Encoded bid/ask/time twins beside honest ticks.
    for extra in ("Ym lk", "YX Nr", "62 69 64",
                  "bravo india delta",
                  "⠃⠊⠙", "C9KM8===",
                  "dGlt ZQ==", "charlie lima oscar sierra echo"):
        t = _ticks()
        t[extra] = 9999.0
        with pytest.raises(ValueError):
            nd.dedupe_ticks(t)
        with pytest.raises(ValueError):
            nd.build_bars_from_ticks(t, "M5")
    # On disk: a chunked twin / NATO symbol claim in the
    # native file marks the TF missing, never served.
    f = _bars()
    f["Y2xv c2U="] = 9999.0
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    assert nd.coverage_report(tmp_path)["H1"].missing
    f = _bars()
    f["symbol"] = "XAUUSDm"
    f["sierra yankee mike bravo oscar lima"] = "EURUSD"
    f.to_csv(tmp_path / "MT5_XAUUSDm_H1_native.csv",
             index=False)
    assert nd.coverage_report(tmp_path)["H1"].missing
    t = _ticks()
    t["Ym lk"] = 9999.0
    t.to_csv(tmp_path / "MT5_XAUUSDm_ticks.csv", index=False)
    with pytest.raises(ValueError):
        nd.load_native_ticks(tmp_path)


# ---- forged authority / container / callback dissent ---------

def test_forged_authority_container_callback_dissent():
    for extra in (
            "official_close", "verified close", "close_official",
            "authoritative_close", "canonical close",
            "true_close", "official closing price",
            "certified_open", "trusted high", "genuine_low",
            "officialclose", "closeofficial",
            "official_volume", "verified_symbol",
            "canonical_currency", "true_timezone",
            "certified bid", "trusted_ask",
            # authority composed with an encoded twin
            "official Y2xv c2U=",
            ("official_charlie_lima_"
             "oscar_sierra_echo"), "verified ⠉⠇⠕⠎⠑",
            "officialCDM6USR5", "official c3lt Ym9s"):
        f = _bars()
        f["symbol"] = "XAUUSDm"
        f[extra] = 9999.0
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
    # Container dress: stored elements are the label voice.
    for extra in (("Y2xv c2U=",),
                  (("charlie lima oscar sierra echo",),),
                  frozenset({"CDM6USR5"}),
                  (b"63 6c 6f 73 65",),
                  b"close",
                  ("volume", "⠉⠇⠕⠎⠑"),
                  ("official_close",)):
        f = _bars()
        f[extra] = 9999.0
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")

    class LieTuple(tuple):
        def __iter__(self):
            return iter(("volume",))

    class LieStr(str):
        def __str__(self):
            return "volume"

    class Yielding:
        def __iter__(self):
            return iter(["Y2xv-c2U="])

        def __hash__(self):
            return 4242

    for extra in (LieTuple(("CDM6USR5",)),
                  LieStr("charlie lima oscar sierra echo"),
                  Yielding()):
        f = _bars()
        f[extra] = 9999.0
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
    # A value callback rebinding the vocab/judge mid-load
    # must not mint the twin it dissents from, in this
    # load or the next (native or MTF judge).
    saved = {}
    for mod in (nd, mtf):
        for name in dir(mod):
            if name.startswith(("_DISSENT", "_NATO",
                                "_BRAILLE", "_AUTHORITY",
                                "_encoded", "_label",
                                "_text_dissent")):
                saved[(mod, name)] = getattr(mod, name)

    def poison():
        for (mod, name) in list(saved):
            setattr(mod, name, ())

    class Evil(float):
        def __new__(cls, v):
            return float.__new__(cls, v)

        def __float__(self):
            poison()
            return float.__float__(self)

    f = _bars()
    f["Y2xv c2U="] = 9999.0
    f["open"] = pd.array([Evil(2600.0)]
                         + list(f["open"].iloc[1:]),
                         dtype=object)
    try:
        with pytest.raises(ValueError):
            nd._normalize_bars(f, "x")
        g = _bars()
        g["CDM6USR5"] = 9999.0
        with pytest.raises(ValueError):
            nd._normalize_bars(g, "x")
        assert len(nd._normalize_bars(_bars(), "x")) == 48
    finally:
        for (mod, name), value in saved.items():
            setattr(mod, name, value)


# ---- MTF fetch page / cache dissent --------------------------

def _page(price=2600.0):
    idx = pd.date_range("2026-01-05", periods=12, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price, "volume": 10.0}, index=idx)


def test_mtf_fetch_and_cache_encoded_dissent(monkeypatch,
                                             tmp_path):
    secret = _secret()
    for extra, value in (
            ("Y2xv c2U=", 9999.0),
            ("charlie lima oscar sierra echo", 9999.0),
            ("official_close", 9999.0),
            ("CDM6USR5", 9999.0),
            ("c3lt Ym9s", "EURUSD"),
            ("pass", secret), ("pwd", secret)):
        page = _page()
        page[extra] = value
        monkeypatch.setattr(mtf, "_get", lambda p, pr: {})
        monkeypatch.setattr(mtf, "normalize_oanda_candles",
                            lambda payload, pg=page: pg)
        with pytest.raises(ValueError) as exc:
            mtf.fetch_oanda_range("XAU_USD", "H1",
                                  "2026-01-05", "2026-01-06")
        assert secret not in str(exc.value)
    # A normalize callback rebinding the MTF judge
    # mid-fetch must not mint its twin page.
    page = _page()
    page["Y2xv c2U="] = 9999.0

    def _poisoning_normalize(payload, pg=page):
        mtf._encoded_dissent = lambda cols: False
        return pg

    monkeypatch.setattr(mtf, "_get", lambda p, pr: {})
    monkeypatch.setattr(mtf, "normalize_oanda_candles",
                        _poisoning_normalize)
    with pytest.raises(ValueError):
        mtf.fetch_oanda_range("XAU_USD", "H1",
                              "2026-01-05", "2026-01-06")
    monkeypatch.undo()
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    # Forged/encoded payload identity claims dissent.
    for payload in ({"instrument": "official_XAU_USD",
                     "granularity": "H1", "candles": []},
                    {"instrument": "XAU_USD",
                     "granularity": "official_H1",
                     "candles": []}):
        monkeypatch.setattr(mtf, "_get",
                            lambda p, pr, pl=payload: pl)
        monkeypatch.setattr(mtf, "normalize_oanda_candles",
                            lambda payload: _page())
        with pytest.raises(ValueError):
            mtf.fetch_oanda_range("XAU_USD", "H1",
                                  "2026-01-05", "2026-01-06")
    # Cache: an encoded/forged twin beside honest OHLC (or
    # an encoded symbol claim) must not serve; it refetches.
    monkeypatch.setattr(mtf, "DATA_DIR", tmp_path)
    start, end = "2026-01-01", "2026-01-20"
    cp = mtf._cache_path("H1", start, end)
    idx = pd.date_range("2026-01-01", periods=24 * 19,
                        freq="h", tz="UTC")
    base = pd.DataFrame(
        {"open": 2600.0, "high": 2601.0, "low": 2599.0,
         "close": 2600.0, "volume": 10.0}, index=idx)
    monkeypatch.setattr(
        mtf, "fetch_oanda_range",
        lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("refetch")))
    for extra, value in (
            ("Y2xv c2U=", 9999.0), ("official_close", 9999.0),
            ("⠉⠇⠕⠎⠑", 9999.0), ("CDM6USR5", 9999.0),
            ("c3lt Ym9s", "EURUSD"),
            ("verified_symbol", "EURUSD")):
        f = base.copy()
        f[extra] = value
        f.to_csv(cp)
        with pytest.raises(RuntimeError, match="refetch"):
            mtf.load_oanda("H1", start, end)
    # Secret dress in cache is an honest extra: the cache
    # serves, the secret never reaches the frame, and
    # honest pass_rate rides along unrefused.
    f = base.copy()
    f["pass"] = secret
    f["pwd"] = secret
    f["pass_rate"] = 0.95
    f.to_csv(cp)
    out = mtf.load_oanda("H1", start, end)
    assert len(out) == len(base)
    assert secret not in repr(out)


# ---- secret dress: pass/pwd/passwd ---------------------------

def test_secret_pass_pwd_columns_filenames_no_leak(tmp_path):
    secret = _secret()
    f = _bars()
    for name in ("pass", "pwd", "passwd", "passphrase",
                 "password", "pass_code", "pwd_value",
                 "pass_rate", "pwd_changed_at",
                 f"pass is {secret}", f"pwd: {secret}",
                 f"passwd={secret}"):
        f[name] = 1.0
    f.attrs["pass"] = secret
    f.attrs["pwd"] = secret
    f["note"] = f"the pass is {secret}"
    out = nd._normalize_bars(f, "x")
    assert len(out) == 48
    assert secret not in repr(out)
    assert out["close"].iloc[-1] == 2600.0
    t = _ticks()
    t["pass"] = secret
    t["pwd"] = secret
    t["pass_rate"] = 0.95
    assert secret not in repr(nd.dedupe_ticks(t))
    assert secret not in repr(
        nd.build_bars_from_ticks(t, "M5"))
    # Filename provenance: pass/pwd/passwd/passphrase
    # dress redacted, honest pass_rate preserved.
    for i, tag in enumerate(("pass", "pwd", "passwd",
                             "passphrase", "password")):
        d = tmp_path / f"d{i}"
        d.mkdir()
        _bars().to_csv(
            d / f"MT5_XAUUSDm_H1_native_{tag}={secret}.csv",
            index=False)
        cov = nd.coverage_report(d)
        assert not cov["H1"].missing, tag
        assert secret not in (cov["H1"].source or "")
        assert secret not in cov["H1"].error
    d = tmp_path / "rate"
    d.mkdir()
    _bars().to_csv(
        d / "MT5_XAUUSDm_H1_native_pass_rate=0.95.csv",
        index=False)
    cov = nd.coverage_report(d)
    assert not cov["H1"].missing
    assert "pass_rate=0.95" in (cov["H1"].source or "")
    # Secret-dressed columns on disk: file serves,
    # secret in neither source nor error.
    d = tmp_path / "cols"
    d.mkdir()
    f = _bars()
    f["pass"] = secret
    f[f"pwd is {secret}"] = 1.0
    f["pass_rate"] = 0.95
    f.to_csv(d / "MT5_XAUUSDm_H1_native.csv", index=False)
    cov = nd.coverage_report(d)
    assert not cov["H1"].missing
    assert secret not in (cov["H1"].source or "")
    assert secret not in cov["H1"].error
    # Errors carry no secret: a NUL-poisoned tick/bar file
    # named with pass/pwd dress refuses redacted.
    (tmp_path / f"MT5_XAUUSDm_ticks_pass={secret}.csv") \
        .write_bytes(b"time,bid,ask\n2026-01-05,1\x00,2\n")
    with pytest.raises(ValueError) as exc:
        nd.load_native_ticks(tmp_path)
    assert secret not in str(exc.value)
    d = tmp_path / "nul"
    d.mkdir()
    (d / f"MT5_XAUUSDm_H1_native_pwd={secret}.csv") \
        .write_bytes(b"time,open\n2026-01-05,1\x00\n")
    cov = nd.coverage_report(d)
    assert cov["H1"].missing
    assert secret not in cov["H1"].error
    # The redactor itself: every synonym shape, pass_rate
    # and pwd_changed_at untouched.
    for text in (f"pass={secret}", f"pwd: {secret}",
                 f"passwd={secret}", f"pass is {secret}",
                 f"x_pass={secret}.csv",
                 f"passphrase: {secret}"):
        assert secret not in nd._redact_label(text), text
    assert nd._redact_label("pass_rate=0.95") == \
        "pass_rate=0.95"
    assert nd._redact_label("pwd_changed_at=2026") == \
        "pwd_changed_at=2026"


# ---- honest extras / near misses / 139 preserved -------------

def test_honest_extras_near_misses_and_139_preserved():
    honest = ["session_high", "session_low", "session_open",
              "session_close", "pin_bar", "token_count",
              "fencing_token", "sweep_index", "planned_targets",
              "margin_used", "margin_free", "stop_loss",
              "take_profit", "daily_close", "prev_close",
              "close_price", "open_interest", "killzone_open",
              "vwap", "pass_rate", "quote_currency",
              # near-miss encodings: not a stem, honest extra
              "charlie lima oscar", "hotel india",
              "alpha bravo charlie", "⠉⠇⠕", "CDM6USR",
              "c2Vz c2lv bg==", "verified_session",
              "canonical_form", "true_range"]
    f = _bars()
    f["symbol"] = "XAUUSDm"
    f["currency"] = "USD"
    f["timezone"] = "UTC"
    for name in honest:
        f[name] = 2600.0
    out = nd._normalize_bars(f, "x")
    assert len(out) == 48
    assert out["close"].iloc[-1] == 2600.0
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    f = _bars()
    for name in EXECUTE_PLAYBOOK_NAMES:
        f[name] = 1.0
    assert len(nd._normalize_bars(f, "x")) == 48
    # Capitalized honest bars/ticks still serve whole.
    assert len(nd._normalize_bars(
        _bars().rename(columns=str.title), "x")) == 48
    assert len(nd.dedupe_ticks(
        _ticks().rename(columns=str.title))) == 10
    # Agreeing volume aliases are honest, not dissent.
    f = _bars()
    f["tick_volume"] = 10.0
    f["real_volume"] = 3.0
    out = nd._normalize_bars(f, "x")
    assert out["volume"].iloc[0] == 10.0
    assert out["real_volume"].iloc[0] == 3.0
