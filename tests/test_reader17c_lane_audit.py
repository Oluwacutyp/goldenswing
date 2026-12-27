"""Reader17c session/indicator audit.

Caesar/atbash labels (round16c: rot13/reversed only),
comma/space-chunked and double encodings, morse-pipe
joins, dressed secret keys (caesar/atbash/comma-chunked
password/token) in context, and indicator header twins
in the same dress (double, comma-chunked b85, caesar/
atbash stems, confirmed_close authority) beside the
honest column.  Honest controls: pass_rate, pwd_index,
token_count, true_range, real_volume, official_session
alone, comma prose, registry 139.  Secrets assembled.
"""
from __future__ import annotations

import base64
import binascii
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import goldenswing.reader.indicators as IND
import goldenswing.reader.session_timeframes as ST
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

S = "".join(["hunt", "er2x"])  # noqa: FLY002
OFF = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)


def _caesar(w, k=1):
    return "".join(chr((ord(c) - 97 + k) % 26 + 97)
                   for c in w)


def _atbash(w):
    return "".join(chr(219 - ord(c)) for c in w)


def _chunk(s, sep=",", k=4):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _ctx(extra):
    sig = {"live_context": dict(extra, honest="keep")}
    ST.attach_session_context(sig, OFF)
    return sig["live_context"]


def test_caesar_atbash_dissent_absent():
    for word in ("long", "short", "filled", "valid", "take"):
        for form in (_caesar(word), _caesar(word, 7),
                     _atbash(word)):
            assert ST.mapping_for(
                OFF, playbook=form).playbook is None, form
            mapping = ST.SessionMapping(
                session="off", killzone=None,
                tags=(form, "honest note"))
            assert form not in mapping.tags, form
            assert "note" not in _ctx({"note": form}), form
    # Honest neighbours: caesar of open is the word stir,
    # atbash of low is old — neither is a claim here.
    ctx = _ctx({"note": "stir", "detail": "old",
                "pass_rate": 0.5, "pwd_index": 2,
                "token_count": 3, "true_range": 1.5,
                "real_volume": 10.0,
                "official_session": "london",
                "prose": "hello, world"})
    assert ctx["note"] == "stir" and ctx["detail"] == "old"
    assert ctx["pass_rate"] == 0.5
    assert ctx["official_session"] == "london"
    assert ctx["prose"] == "hello, world"


def test_comma_double_morsepipe_dissent_and_secret_keys():
    b64 = lambda w: base64.b64encode(w.encode()).decode()
    for form in (_chunk(b64("long")), _chunk(b64("long"),
                                              " ", 3),
                 b64(b64("long")), _chunk(b64(b64("long"))),
                 base64.b32hexencode(b"long").decode(),
                 _chunk(base64.b32hexencode(
                     b"long").decode()),
                 ".-..|---|-.|--.", ".-..¦---|-.¦--.",
                 _chunk(base64.b85encode(b"long").decode(),
                        ",", 3)):
        assert "note" not in _ctx({"note": form}), form
    for key in (_chunk(b64("password")), b64(b64("password")),
                _caesar("password"), _atbash("password"),
                _chunk(base64.b32hexencode(
                    b"token").decode()),
                _caesar("token"), _atbash("session")):
        ctx = _ctx({key: S})
        assert key not in ctx and S not in str(ctx), key
        assert ctx["honest"] == "keep"


def test_indicator_header_twins_new_dress():
    n = 60
    b = 3700.0 + np.sin(np.arange(n) / 50.0) * 20
    base = pd.DataFrame(
        {"open": b, "high": b + 2, "low": b - 2,
         "close": b + 1},
        index=pd.date_range("2026-11-01", periods=n,
                            freq="h", tz="UTC"))
    b64 = lambda w: base64.b64encode(w.encode()).decode()
    twins = (
        b64(b64("close")), _chunk(b64(b64("close"))),
        _chunk(base64.b85encode(b"close").decode(), ",", 3),
        _chunk(base64.a85encode(b"close").decode(), ";", 3),
        _chunk(binascii.b2a_uu(b"close").decode().strip(),
               "|", 3),
        _caesar("close"), _atbash("close"),
        _caesar("closing"), _atbash("closing"),
        "confirmed_close", "accredited_close",
        "-.-.¦.-..¦---¦...¦.",
    )
    for twin in twins:
        df = base.copy()
        df[twin] = 9999.0
        assert IND._header_positions(list(df.columns)) \
            is None, twin
        assert IND._header_ambiguous(list(df.columns)), twin
    # Honest extras keep the frame; true_range computes.
    df = base.copy()
    for name in ("pass_rate", "pwd_index", "token_count",
                 "real_volume", "official_session",
                 "xn--mnchen-3ya", "hello, world", "stir",
                 "old"):
        df[name] = 1.0
    assert IND._header_positions(list(df.columns)) == {
        "open": 0, "high": 1, "low": 2, "close": 3}
    assert not IND._header_ambiguous(list(df.columns))
    tr = IND.true_range(df)
    assert len(tr) == n and np.isfinite(tr.iloc[-1])
    assert len(PLAYBOOK_NAMES) == 139
