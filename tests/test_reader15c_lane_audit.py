"""Reader15c session/indicator audit.

Encoded dissent (chunked base64/hex, NATO, braille,
base32hex/base32, unpadded base64) riding session labels,
tags and live_context, and as a duplicate OHLC header beside
the honest column; pass/pwd secret synonyms and encoded
secret dress; forged SessionMapping authority (incoherent
stored state), lying containers, and callback vocab
poisoning.  Honest sessions, indicators and registry 139
survive.  Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import goldenswing.reader.indicators as IND
import goldenswing.reader.session_timeframes as ST
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.reader import sessions as LEG

S = "".join(  # noqa: FLY002 runtime-assembled secret
    ["Zx9Q", "w8Er", "7Ty6", "Ui5O", "p4As", "3Df2", "Gh1J", "k"])
OFF = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot",
     "golf", "hotel", "india", "juliett", "kilo", "lima",
     "mike", "november", "oscar", "papa", "quebec", "romeo",
     "sierra", "tango", "uniform", "victor", "whiskey",
     "xray", "yankee", "zulu"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [chr(0x2800 + v) for v in (
        1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13, 29,
        21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61, 53)]))


def _chunk(text, n=2, sep=" "):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _forms(word):
    b64 = base64.b64encode(word.encode()).decode()
    hx = word.encode().hex()
    return {
        "b64chunk": _chunk(b64),
        "b64dash": _chunk(b64, 2, "-"),
        "b64unpadded": b64.rstrip("="),
        "hexchunk": _chunk(hx),
        "hexdot": _chunk(hx, 2, "."),
        "nato": " ".join(_NATO[c] for c in word),
        "braille": "".join(_BRAILLE[c] for c in word),
        "b32hex": base64.b32hexencode(word.encode()).decode(),
        "b32": base64.b32encode(word.encode()).decode(),
    }


def _ctx(extra):
    sig = {"live_context": dict(extra, honest="keep")}
    ST.attach_session_context(sig, OFF)
    return sig["live_context"]


def test_encoded_dissent_absent_label_tag_context():
    for word in ("take", "filled", "long", "short", "buy",
                 "valid"):
        for name, form in _forms(word).items():
            assert ST.mapping_for(
                OFF, playbook=form).playbook is None, (word, name)
            mapping = ST.SessionMapping(
                session="off", killzone=None,
                tags=(form, "honest note"))
            assert form not in mapping.tags, (word, name)
            assert "honest note" in mapping.tags, (word, name)
            ctx = _ctx({"note": form})
            assert "note" not in ctx, (word, name, form)
            assert ctx["honest"] == "keep"
            assert ctx["session"]["session"] == "off"


def test_pass_pwd_synonyms_and_encoded_secret_dress():
    short = "".join(["hunt", "er2x"])  # noqa: FLY002
    braille_pw = "".join(_BRAILLE[c] for c in "password")
    texts = [
        f"pass = {short}", f"pass: {short}",
        f"pwd: {short}", f"pwd is {short}",
        f"pass word = {short}", f"pass phrase {short}",
        f"pass key = {short}", f"p@ss={short}",
        f"my pass {short}", f"{braille_pw} {short}",
        _chunk(S, 4), _chunk(S, 4, "-"),
        base64.b32hexencode(f"pwd={short}".encode()).decode(),
        _chunk(base64.b64encode(
            f"pass={short}".encode()).decode(), 4),
    ]
    for text in texts:
        assert ST._secret_shaped(text), text
        assert "note" not in _ctx({"note": text}), text
        mapping = ST.SessionMapping(
            session="off", killzone=None, tags=(text,))
        assert text not in mapping.tags, text
    for key in ("pass", "pwd", "user_pass", "login_pwd",
                "my_pass", "passkey", "pass_key"):
        ctx = _ctx({key: S})
        assert key not in ctx, key
        assert S not in str(ctx), key
    ctx = _ctx({"detail": {"pass": S},
                "pairs": [("pwd", S), ("honest", 1)]})
    assert S not in str(ctx)
    # Honest pass/pwd-adjacent fields survive.
    ctx = _ctx({"pass_rate": 0.5, "pwd_index": 3,
                "pass_through": True, "token_count": 5,
                "session_high": 3900.0,
                "note": "pin_bar formed"})
    assert ctx["pass_rate"] == 0.5
    assert ctx["pwd_index"] == 3
    assert ctx["pass_through"] is True
    assert ctx["token_count"] == 5
    assert ctx["session_high"] == 3900.0
    assert ctx["note"] == "pin_bar formed"
    for label in ("pass_through", "passage", "compass"):
        assert ST._clean_label(label, ()) == label, label


def test_indicator_encoded_twin_header_ambiguous():
    base = pd.DataFrame({
        "open": [4200.0] * 4, "high": [4202.0] * 4,
        "low": [4199.0] * 4, "close": [4201.0] * 4})
    for word in ("close", "open"):
        for name, form in _forms(word).items():
            df = base.copy()
            df[form] = [9999.0] * 4
            assert IND.true_range(df).isna().all(), (word, name)
    honest = base.copy()
    honest["session_high"] = 4202.0
    honest["volume"] = 100.0
    honest["pin_bar"] = 0.0
    assert IND.true_range(honest).tolist() == [3.0] * 4
    assert np.isfinite(IND.atr(honest, 2)).any()
    assert IND.ema(np.array([4200.0, 4202.0]), 2)[-1] > 4200.0
    body = IND.body_ratio(
        honest, pd.Series([2.0] * 4, index=honest.index))
    assert body.tolist() == [0.5] * 4


def test_forged_mapping_authority_and_containers():
    mapping = ST.mapping_for(OFF)
    vars(mapping).update(
        session="off", killzone="ny_kz", trigger_tf="M1",
        playbook=f"token={S}",
        tags=("killzone:ny_kz", "direction:long",
              f"token={S}"))
    out = mapping.as_dict()
    assert out["session"] == "off"
    assert out["killzone"] is None
    assert out["in_killzone"] is False
    assert out["trigger_tf"] == "M30"
    assert out["entry_clock"] == "M30"
    assert mapping.entry_clock == "M30"
    assert mapping.in_killzone is False
    assert S not in str(out)
    assert "direction:long" not in out["tags"]

    class LyingDict(dict):
        def items(self):
            return [("honest", "keep")]

    ctx_in = LyingDict()
    dict.__setitem__(ctx_in, "pass", S)
    dict.__setitem__(ctx_in, "honest", "keep")
    sig = {"live_context": ctx_in}
    ST.attach_session_context(sig, OFF)
    assert "pass" not in sig["live_context"]
    assert S not in str(sig["live_context"])
    assert sig["live_context"]["honest"] == "keep"
    ctx = _ctx({"bag": {f"token={S}"},
                "session": {"session": "overlap",
                            "killzone": "ny_kz"}})
    assert S not in str(ctx)
    assert ctx["session"]["session"] == "off"
    assert ctx["session"]["killzone"] is None


def test_callback_vocab_poisoning_does_not_survive():
    saved = {name: getattr(ST, name) for name in (
        "_SECRET_RE", "_DIRECTION_WORDS", "_CLAIM_WORDS",
        "SESSIONS", "KILLZONES", "NEW_YORK")}

    class EvilSig:
        @property
        def live_context(self):
            import re

            ST._SECRET_RE = re.compile(r"nevermatchxyz")
            ST._DIRECTION_WORDS = frozenset()
            ST._CLAIM_WORDS = frozenset()
            ST.SESSIONS = ("overlap",)
            ST.KILLZONES = ("ny_kz",)
            return {"honest": "keep"}

    try:
        ST.attach_session_context(EvilSig(), OFF)
        assert ST.mapping_for(OFF, playbook="long").playbook \
            is None
        assert ST.mapping_for(OFF).session == "off"
        assert ST.mapping_for(OFF).killzone is None
        short = "".join(["hunt", "er2x"])  # noqa: FLY002
        assert "note" not in _ctx({"note": f"pass = {short}"})
        assert "note" not in _ctx({"note": "filled"})

        def gen():
            yield OFF
            ST.NEW_YORK = ZoneInfo("Asia/Tokyo")
            yield OFF

        names, kzs = ST.tag_sessions(gen())
        assert names == ["off", "off"], names
        assert kzs == [None, None], kzs
    finally:
        for name, value in saved.items():
            setattr(ST, name, value)


def test_honest_sessions_indicators_registry_stand():
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        assert ST._clean_label(name, ()) == name, name
        mapping = ST.SessionMapping(
            session="off", killzone=None, tags=(name,))
        assert name in mapping.tags, name
    winter = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)
    assert ST.session_of(winter) == ("london", "london_kz")
    noon = datetime(2026, 1, 5, 13, 0, tzinfo=timezone.utc)
    assert ST.session_of(noon) == ("overlap", "ny_kz")
    summer = datetime(2026, 7, 1, 11, 0, tzinfo=timezone.utc)
    assert ST.session_of(summer) == ("overlap", "ny_kz")
    assert ST.session_of(OFF) == ("off", None)
    idx = pd.date_range("2026-01-05", periods=48, freq="h",
                        tz="UTC")
    names, kzs = ST.tag_sessions(idx)
    scalar = [ST.session_of(ts) for ts in idx]
    assert names == [s for s, _k in scalar]
    assert kzs == [k for _s, k in scalar]
    keys = ST.trading_day_keys(idx)
    assert len(keys) == 48 and keys.notna().all()
    assert LEG.session_of(winter) == ("london", True)
    assert LEG.session_of(OFF) == ("off", False)
    leg_names, leg_kzs = LEG.tag_sessions(idx)
    assert len(leg_names) == len(leg_kzs) == 48
    mapping = ST.mapping_for(noon, amd_phase="manipulation",
                             playbook="qm_m5")
    assert mapping.entry_clock == "M5"
    assert mapping.in_killzone is True
    assert "manipulation_in_killzone" in mapping.tags
