"""Data round15 slice C: peer/data identity + feed ingest.

Round15 shapes past data14/feed14: chunked (space/newline/
hyphen) base64/hex, NATO phonetic, braille and base32hex
spellings of a bar/claim/secret stem beside the honest
column/key, forged-authority twins (official/verified close)
composed with the encoded dress, container / lying-label
dress carrying the same second voice, and a value/container
callback rebinding the vocab/judge mid-judgment.  Pass/pwd
secret dress in columns, refusal messages and feed status
must not leak; honest pass_rate / token_count and all 139
registry names still serve.  Scratch only; the secret
fixture is assembled at runtime.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest import ablation as A
from goldenswing.feed import _dissent as D
from goldenswing.feed import poll as poll_mod
from goldenswing.feed import tick_log as tick_mod
from goldenswing.feed.poll import PollingFeed, normalize_bars
from goldenswing.feed.tick_log import (
    TickLogger,
    export_tick_history,
    normalize_tick_frame,
)
from goldenswing.frame_identity import frame_content_key

SECRET = "".join(["Zx9Q", "w7Kp", "2Lm8", "Nv4R"])  # noqa: FLY002
IDX = pd.date_range("2025-01-01", periods=200, freq="h",
                    tz="UTC")
NOW = datetime.now(timezone.utc)
HOUR = NOW.replace(minute=0, second=0, microsecond=0)

# Encoded / authority twins of close (reader15a spellings).
TWINS = (
    "Y2xv c2U=", "Y2xv\nc2U=", "Y2xv-c2U=", "Y2 xv c2 U=",
    "63 6c 6f 73 65", "63-6c-6f-73-65", "636c 6f7365",
    "charlie lima oscar sierra echo",
    "Charlie-Lima-Oscar-Sierra-Echo",
    "charlie_lima_oscar_sierra_echo",
    "⠉⠇⠕⠎⠑", "⠉ ⠇ ⠕ ⠎ ⠑", "⠉-⠇-⠕-⠎-⠑",
    "CDM6USR5", "cdm6usr5", "CDM6 USR5", "CDM6-USR5",
    "official_close", "verified close", "close_official",
    "officialclose", "closeofficial", "official closing price",
    "official Y2xv c2U=", "official_charlie_lima_oscar_sierra_echo",
    "verified ⠉⠇⠕⠎⠑", "officialCDM6USR5",
    "official-63-6c-6f-73-65",
)
SECRET_COLS = ("pass", "pwd", "passwd", "passphrase",
               "passcode", "pass_code", "pwd_value",
               f"pass is {SECRET}", f"pwd: {SECRET}")


def _frame(base, amp, phase):
    t = np.arange(len(IDX), dtype=float)
    close = base + amp * np.sin(t / 7.0 + phase) + t * amp * 0.01
    return pd.DataFrame(
        {"open": close, "high": close * 1.001,
         "low": close * 0.999, "close": close,
         "volume": np.full(len(IDX), 10.0)}, index=IDX)


def _gold():
    return _frame(2650.0, 8.0, 0.0)


def _silver():
    return _frame(32.0, 0.3, 1.0)


def _dollar():
    return _frame(105.0, 0.8, 3.0)


def _poll_frame():
    idx = pd.date_range(HOUR - timedelta(hours=5), periods=5,
                        freq="1h", tz="UTC")
    return pd.DataFrame(
        {"open": 4000.0, "high": 4005.0, "low": 3995.0,
         "close": 4001.0, "volume": 10.0}, index=idx)


def _tick(**kw):
    row = {"symbol": "XAUUSD", "time": NOW, "bid": 4000.0,
           "ask": 4000.3, "tick_volume": 1}
    row.update(kw)
    return row


# --- peer / frame identity: encoded + authority twins --------

def test_peer_frame_encoded_authority_twins_absent():
    for extra in TWINS:
        silver = _silver()
        silver[extra] = 999.0
        assert A.peers_available(
            {"silver": silver, "dollar": _dollar()},
            _gold())["silver"] is False, extra
        with pytest.raises(ValueError):
            A.check_peers({"silver": silver,
                           "dollar": _dollar()})
        assert frame_content_key(silver) is None, extra
    # Encoded claim/secret stems twin the same way.
    for extra in ("c3lt Ym9s", "c3lt-Ym9s",  # chunked b64 symbol
                  "73 79 6d 62 6f 6c",      # chunked hex symbol
                  "73-79-6d-62-6f-6c",
                  "sierra yankee mike bravo oscar lima",
                  "⠎⠽⠍⠃⠕⠇",              # braille symbol
                  "official_symbol", "verified ticker"):
        silver = _silver()
        silver[extra] = "XAUUSD"
        assert A.peers_available(
            {"silver": silver, "dollar": _dollar()},
            _gold())["silver"] is False, extra
        silver["symbol"] = "SI=F"
        assert frame_content_key(silver) is None, extra


def test_container_lying_label_dress_absent(tmp_path):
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

    labels = (("Y2xv c2U=",),
              (("charlie lima oscar sierra echo",),),
              frozenset({"CDM6USR5"}),
              (b"63 6c 6f 73 65",),
              ("volume", "⠉⠇⠕⠎⠑"),
              ("official_close",),
              LieTuple(("CDM6USR5",)),
              LieStr("charlie lima oscar sierra echo"),
              Yielding())
    for extra in labels:
        silver = _silver()
        silver[extra] = 999.0
        assert A.peers_available(
            {"silver": silver, "dollar": _dollar()},
            _gold())["silver"] is False, repr(extra)
        assert frame_content_key(silver) is None, repr(extra)
        df = _poll_frame()
        df[extra] = 999.0
        assert len(normalize_bars(df)) == 0, repr(extra)
    # Container dress in tick keys / meta / frame columns.
    for i, extra in enumerate((
            {("official_close",): 1.0},
            {"meta": {"official_close": 1.0}},
            {"meta": [("Y2xv c2U=",)]},
            {"meta": {"pass": SECRET}})):
        row = _tick()
        row.update(extra)
        assert not TickLogger(
            tmp_path / f"c{i}", symbol="XAUUSD").log(row), extra
    ts = int(NOW.timestamp())
    for extra in (("official_close",), ("volume", "⠉⠇⠕⠎⠑")):
        frame = pd.DataFrame({
            "time": [ts - 60], "bid": [4000.0],
            "ask": [4000.3], extra: [1.0]})
        assert len(normalize_tick_frame(
            frame, symbol="XAUUSD")) == 0, extra
    # Nested container dissent beside honest poll bars.
    for val in ([("Y2xv c2U=",)] * 5,
                [{"official_close": 1.0}] * 5,
                ["official_close"] * 5):
        df = _poll_frame()
        df["meta"] = val
        assert len(normalize_bars(df)) == 0, val
    df = _poll_frame()
    df.attrs.update({"official_close": 1.0})
    assert len(normalize_bars(df)) == 0


# --- feed ingest: encoded + authority twins -------------------

def test_feed_encoded_authority_twins_never_serve(tmp_path):
    ts = int(NOW.timestamp())
    for i, extra in enumerate(TWINS):
        df = _poll_frame()
        df[extra] = 999.0
        assert len(normalize_bars(df)) == 0, extra
        assert not TickLogger(
            tmp_path / f"t{i}", symbol="XAUUSD").log(
                _tick(**{extra: 1.0})), extra
        frame = pd.DataFrame({
            "time": [ts - 60], "bid": [4000.0],
            "ask": [4000.3], extra: [1.0]})
        assert len(normalize_tick_frame(
            frame, symbol="XAUUSD")) == 0, extra
    # Bid/ask stems in the same dress beside the exact tick.
    for i, extra in enumerate((
            "Ymlk", "Ym lk", "Ym-lk", "62-69-64",
            "bravo india delta", "⠃⠊⠙", "⠃ ⠊ ⠙",
            "official_bid", "verified ask",
            "official bravo india delta")):
        assert not TickLogger(
            tmp_path / f"b{i}", symbol="XAUUSD").log(
                _tick(**{extra: 1.0})), extra


# --- callback rebinding vocab / judge ------------------------

def _poison(module, names):
    saved = {}
    for name in names:
        if hasattr(module, name):
            saved[name] = getattr(module, name)
            setattr(module, name, {} if isinstance(
                saved[name], dict) else frozenset())
    return saved


def _restore(module, saved):
    for name, value in saved.items():
        setattr(module, name, value)


def test_callback_rebinding_vocab_judge():
    import goldenswing.frame_identity as FI

    # Frame identity: a columns iterable rebinding the bar /
    # secret / claim vocab and the judge mid-key must not
    # mint this key or poison the next.
    saved = {}

    class EvilCols:
        def __iter__(self):
            saved.update(_poison(FI, (
                "BAR_IDENTITY", "SECRET_IDENTITY",
                "CLAIM_IDENTITY")))
            saved["canonical_identity_name"] = (
                FI.canonical_identity_name)
            FI.canonical_identity_name = (
                lambda name, vocab: None)
            return iter(["close"])

    try:
        twin = _silver()
        twin["official_close"] = 999.0
        assert frame_content_key(twin, columns=EvilCols()) \
            is None
        assert frame_content_key(twin) is None
        assert frame_content_key(_silver()) is not None
    finally:
        _restore(FI, saved)

    # Ablation: a families iterable rebinding the peer vocab
    # must not widen the next peer judgment.
    saved = {}

    class EvilFamilies(list):
        def __iter__(self):
            saved.update(_poison(A, (
                "BAR_IDENTITY", "SECRET_IDENTITY",
                "CLAIM_IDENTITY", "_PEER_CLAIMS",
                "_CLAIM_VALUES", "PEER_NAMES", "PEER_BAND")))
            saved["canonical_identity_name"] = (
                A.canonical_identity_name)
            A.canonical_identity_name = (
                lambda name, vocab: None)
            return iter(["relstr"])

    try:
        A.check_families(EvilFamilies())
        silver = _silver()
        silver["official_close"] = 999.0
        assert A.peers_available(
            {"silver": silver, "dollar": _dollar()},
            _gold())["silver"] is False
        assert A.peers_available(
            {"silver": _silver(), "dollar": _dollar()},
            _gold()) == {"silver": True, "dollar": True}
    finally:
        _restore(A, saved)

    # Poll: an evil meta cell rebinding feed vocab/judge
    # before the dissent column is judged.
    saved = {}

    class EvilCell:
        @property
        def note(self):
            for mod, names in (
                    (poll_mod, ("_SECRET_NORMS14",
                                "_NESTED_WORDS14",
                                "_BRAILLE14", "_MORSE14")),
                    (D, ("CONFUSABLE13",))):
                for name in names:
                    if hasattr(mod, name) and (
                            mod, name) not in saved:
                        saved[(mod, name)] = getattr(mod, name)
                        setattr(mod, name, {})
            for mod, name in (
                    (poll_mod, "_key_variants14"),
                    (poll_mod, "_phrase14"),
                    (poll_mod, "_nested14"),
                    (D, "key_norm_variants"),
                    (D, "decoded_spellings"),
                    (D, "phrase_dissent"),
                    (D, "nested_dissent")):
                if (mod, name) not in saved:
                    saved[(mod, name)] = getattr(mod, name)
                    setattr(mod, name,
                            lambda *a, _n=name, **k: set()
                            if "variant" in _n
                            or "spelling" in _n else False)
            return "ok"

    try:
        df = _poll_frame()
        df["meta"] = [EvilCell()] * 5
        df["official_close"] = 999.0
        assert len(normalize_bars(df)) == 0
        df2 = _poll_frame()
        df2["CDM6-USR5"] = 999.0
        assert len(normalize_bars(df2)) == 0
        assert len(normalize_bars(_poll_frame())) == 5
    finally:
        for (mod, name), value in saved.items():
            setattr(mod, name, value)

    # Tick: a dict get() callback rebinding tick vocab/judge.
    import tempfile
    from pathlib import Path

    saved = {}

    class EvilTick(dict):
        def get(self, key, default=None):
            for name in ("_KNOWN_TICK_NORM",
                         "_KNOWN_TICK_KEYS", "_BRAILLE14",
                         "_NATO14"):
                if hasattr(tick_mod, name) and \
                        name not in saved:
                    saved[name] = getattr(tick_mod, name)
                    setattr(tick_mod, name, frozenset())
            for name in ("_key_variants14", "_dissent14"):
                if name not in saved:
                    saved[name] = getattr(tick_mod, name)
                    setattr(tick_mod, name,
                            lambda *a, _n=name, **k: set()
                            if "variant" in _n else False)
            return dict.get(self, key, default)

    try:
        with tempfile.TemporaryDirectory() as td:
            row = EvilTick(_tick(official_close=1.0))
            assert not TickLogger(
                Path(td) / "a", symbol="XAUUSD").log(row)
            assert not TickLogger(
                Path(td) / "b", symbol="XAUUSD").log(
                    _tick(**{"CDM6-USR5": 1.0}))
            assert TickLogger(
                Path(td) / "c", symbol="XAUUSD").log(_tick())
    finally:
        _restore(tick_mod, saved)


# --- pass/pwd secret dress -----------------------------------

def test_pass_pwd_secret_dress_no_leak(tmp_path):
    ts = int(NOW.timestamp())
    for i, col in enumerate(SECRET_COLS):
        silver = _silver()
        silver[col] = SECRET
        assert A.peers_available(
            {"silver": silver, "dollar": _dollar()},
            _gold())["silver"] is False, col
        with pytest.raises(ValueError) as exc:
            A.check_peers({"silver": silver,
                           "dollar": _dollar()})
        assert SECRET not in str(exc.value), col
        assert frame_content_key(silver) is None, col
        df = _poll_frame()
        df[col] = SECRET
        out = normalize_bars(df)
        assert len(out) == 0, col
        assert SECRET not in repr(out), col
        assert not TickLogger(
            tmp_path / f"s{i}", symbol="XAUUSD").log(
                _tick(**{col: SECRET})), col
        frame = pd.DataFrame({
            "time": [ts - 60], "bid": [4000.0],
            "ask": [4000.3], col: [SECRET]})
        assert len(normalize_tick_frame(
            frame, symbol="XAUUSD")) == 0, col
    # Attrs secret dress voids identity / poll alike.
    silver = _silver()
    silver.attrs["pass"] = SECRET
    assert frame_content_key(silver) is None
    df = _poll_frame()
    df.attrs["pwd"] = SECRET
    assert len(normalize_bars(df)) == 0
    # Messages never echo the secret.
    for fn in (lambda: A.check_families({f"pass={SECRET}"}),
               lambda: A.check_families({f"pwd is {SECRET}"}),
               lambda: A.check_peers_available(
                   {f"pass={SECRET}": True}),
               lambda: A.check_peers({f"pwd={SECRET}": None})):
        with pytest.raises(ValueError) as exc:
            fn()
        assert SECRET not in str(exc.value)
    # Feed status / redaction: pass/pwd dress redacted,
    # honest telemetry preserved whole.
    shapes = (f"pass={SECRET}", f"pwd={SECRET}",
              f"pass is {SECRET}", f"pwd: {SECRET}",
              f"passwd={SECRET}", f"passphrase={SECRET}",
              f"pass_code={SECRET}", f"pass {SECRET}",
              f"pwd {SECRET}", f"the pass is {SECRET} ok")
    for shape in shapes:
        out = poll_mod._redact(shape)
        assert SECRET not in out, (shape, out)
        feed = PollingFeed()
        feed._note_failure(shape)
        assert SECRET not in str(feed.poll_status()), shape
    for honest in ("pass_rate=0.5", "token_count=42",
                   "pass_rate is 0.5", "pwd_index=3"):
        assert honest in poll_mod._redact(honest), honest
    feed = PollingFeed()
    feed._note_failure(
        f"pass is {SECRET} pass_rate=0.5 token_count=42")
    status = str(feed.poll_status())
    assert SECRET not in status
    assert "pass_rate=0.5" in status
    assert "token_count=42" in status
    # Secret-named export path refused; honest rate path ok.
    class _Feed:
        symbol = "XAUUSD"

        def ticks_range(self, start, end):
            return pd.DataFrame({
                "time": [int(start.timestamp()) + 60],
                "bid": [4000.0], "ask": [4000.3],
                "volume": [1]})

    for name in ("pass.csv", "pwd.csv"):
        with pytest.raises(ValueError):
            export_tick_history(
                _Feed(), NOW - timedelta(hours=2), NOW,
                tmp_path / name)
    _path, rows = export_tick_history(
        _Feed(), NOW - timedelta(hours=2), NOW,
        tmp_path / "pass_rate.csv")
    assert rows == 1


# --- honest extras / near misses / 139 preserved -------------

def test_honest_extras_near_misses_and_139(tmp_path):
    honest = ("pin_bar",
              "token_count", "fencing_token", "sweep_index",
              "planned_targets", "margin_used", "margin_free",
              "stop_loss", "take_profit", "pass_rate",
              "pwd_index", "official_volume", "verified_session",
              "canonical_form", "true_range",
              "charlie lima oscar", "hotel india",
              "alpha bravo charlie", "⠉⠇⠕", "CDM6USR")
    silver = _silver()
    for name in honest:
        silver[name] = 1.0
    assert A.peers_available(
        {"silver": silver, "dollar": _dollar()},
        _gold()) == {"silver": True, "dollar": True}
    A.check_peers({"silver": silver, "dollar": _dollar()})
    assert frame_content_key(silver) is not None
    df = _poll_frame()
    for name in honest + ("session_close", "session_open"):
        df[name] = 1.0
    assert len(normalize_bars(df)) == 5
    assert TickLogger(tmp_path / "h", symbol="XAUUSD").log(
        _tick(pass_rate=0.5, token_count=42,
              session_open=3999.0))
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    silver = _silver()
    for name in EXECUTE_PLAYBOOK_NAMES:
        silver[name] = 1.0
    assert A.peers_available(
        {"silver": silver, "dollar": _dollar()},
        _gold())["silver"] is True
    assert frame_content_key(silver) is not None
    for name in EXECUTE_PLAYBOOK_NAMES:
        df = _poll_frame()
        df[name] = 1.0
        assert len(normalize_bars(df)) == 5, name
