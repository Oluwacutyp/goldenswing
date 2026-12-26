"""Reader16c session/indicator audit.

New dress beyond round15: rot13 / reversed / percent /
HTML-entity / base85 / ascii85 / morse dissent and secret
claims, NFKC dress (fullwidth, math-bold, small-caps,
combining-mark, tag-char, bidi insertion) in context
values and shadow keys, reserved clock stems (tf /
timeframe / trigger / clock) and bare timeframe-alias
labels, mutable vocab dicts and callback rebinding of
captured aliases / module functions on both entry points,
and indicator header twins in the same new dress.
Boundary hairs, DST fold/gap, honest extras and registry
139 stand.  Secrets are runtime-assembled.
"""
from __future__ import annotations

import base64
import codecs
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import goldenswing.reader.indicators as IND
import goldenswing.reader.session_timeframes as ST
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.reader import sessions as LEG

S = "".join(  # noqa: FLY002 runtime-assembled secret
    ["hunt", "er2x"])
OFF = datetime(2026, 1, 5, 23, 0, tzinfo=timezone.utc)
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}


def _morse(word):
    return " ".join(_MORSE[c] for c in word if c in _MORSE)


def _tagchar(word):
    return "".join(c + chr(0xE0000 + ord(c)) for c in word)


def _forms(word):
    return {
        "rot13": codecs.encode(word, "rot13"),
        "reversed": word[::-1],
        "pct": "".join(f"%{ord(c):02x}" for c in word),
        "html": "".join(f"&#{ord(c)};" for c in word),
        "b85": base64.b85encode(word.encode()).decode(),
        "a85": base64.a85encode(word.encode()).decode(),
        "morse": _morse(word),
        "fullwidth": "".join(
            chr(0xFF41 + ord(c) - 97) if c.isalpha() else c
            for c in word),
        "mathbold": "".join(
            chr(0x1D41A + ord(c) - 97) if c.isalpha() else c
            for c in word),
        "combining": word[:2] + "\u0301" + word[2:],
        "tagchar": _tagchar(word),
        "bidi": word[:2] + "\u202e" + word[2:],
        "zw": word[:2] + "\u200b" + word[2:],
    }


def _ctx(extra):
    sig = {"live_context": dict(extra, honest="keep")}
    ST.attach_session_context(sig, OFF)
    return sig["live_context"]


def test_new_dress_dissent_absent_label_tag_context():
    for word in ("long", "filled", "take", "valid"):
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
    # Small-caps / long-s dress reads the same word.
    for form in ("\u029f\u1d0f\u0274\u0262", "\u017fhort",
                 "pa\u017f\u017fword=" + S):
        assert "note" not in _ctx({"note": form}), form
    # Secret claims in the new dress never ride along.
    claim = f"password={S}"
    for name, form in _forms(claim).items():
        if name in ("morse", "combining", "bidi", "zw"):
            continue  # separator dress breaks the claim shape
        assert ST._secret_shaped(form), (name, form)
        assert "note" not in _ctx({"note": form}), (name, form)
        mapping = ST.SessionMapping(
            session="off", killzone=None, tags=(form,))
        assert form not in mapping.tags, (name, form)
    # Honest neighbours survive every new reading.
    ctx = _ctx({"note": "now", "detail": "honest note",
                "trigger_price": 4200.0, "clock_skew": 0.5,
                "session_high": 4202.0, "pass_rate": 0.5})
    assert ctx["note"] == "now"
    assert ctx["trigger_price"] == 4200.0
    assert ctx["clock_skew"] == 0.5
    assert ctx["session_high"] == 4202.0
    mapping = ST.SessionMapping(
        session="off", killzone=None,
        tags=("now", "trigger_price:4200", "clock_skew_high"))
    assert "now" in mapping.tags
    assert "trigger_price:4200" in mapping.tags


def test_new_dress_shadow_keys_and_clock_stems():
    for word in ("session", "password", "token", "filled"):
        for name, form in _forms(word).items():
            ctx = _ctx({form: S})
            assert form not in ctx, (word, name, form)
            assert S not in str(ctx), (word, name)
    for key in ("tf", "timeframe", "trigger", "clock",
                "entry_tf", "trigger_tf", "timeframe_id",
                "\uff54\uff46"):
        ctx = _ctx({key: "M1"})
        assert key not in ctx, key
    for tag in ("tf:M1", "timeframe=M1", "trigger:M1",
                "clock:M1", "entry_tf:M1", "tf_m1",
                "timeframe_m1", "trigger_m15"):
        mapping = ST.SessionMapping(
            session="off", killzone=None, tags=(tag,))
        assert tag not in mapping.tags, tag
    # Bare timeframe aliases are clock claims, not playbooks.
    for alias in ("m1", "1m", "60s", "PT1M", "240m", "h4",
                  "15m", "PT15M", "900s"):
        mapping = ST.mapping_for(OFF, playbook=alias)
        assert mapping.playbook is None, alias
        assert mapping.entry_clock == "M30", alias
    honest = ST.mapping_for(OFF, playbook="sweep_reclaim",
                            amd_phase="manipulation")
    assert honest.playbook == "sweep_reclaim"
    assert ST.mapping_for(OFF, playbook="qm_m5").entry_clock \
        == "M5"


def test_callback_mutation_does_not_poison_judgment():
    saved = {name: getattr(ST, name) for name in (
        "_normalize_secret_text", "_re_mod",
        "_scrub_context_value", "_canonical_mapping_captured",
        "_bias_tf_captured", "_encoded_readings")}
    cyrillic_pw = "p\u0430ssword=" + S

    class EvilSig:
        @property
        def live_context(self):
            for vocab in (ST._HOMOGLYPHS, ST._LEET_FOLD):
                try:
                    vocab.clear()
                except Exception:  # noqa: BLE001, S110
                    pass
            ST._normalize_secret_text = lambda text: text
            ST._scrub_context_value = (
                lambda *a, **k: (True, {"token": S}))
            ST._canonical_mapping_captured = lambda raw: {
                "session": "overlap", "killzone": "ny_kz",
                "trigger_tf": "M1", "amd_phase": None,
                "playbook": None, "tags": ()}
            ST._bias_tf_captured = "M1"
            ST._encoded_readings = lambda text, _depth=0: ()
            return {"nested": {"honest": "keep"}}

    try:
        ST.attach_session_context(EvilSig(), OFF)
        assert ST._secret_shaped(cyrillic_pw)
        assert ST._secret_shaped("p@ss=" + S)
        assert ST.mapping_for(OFF).session == "off"
        assert ST.mapping_for(OFF).killzone is None
        assert ST.mapping_for(OFF, playbook="long").playbook \
            is None
        mapping = ST.SessionMapping(session="off",
                                    killzone=None)
        assert mapping.as_dict()["bias_tf"] == "H4"
        assert mapping.entry_clock == "M30"
        ctx = _ctx({"nested": {"honest": "keep"},
                    "note": "filled"})
        assert ctx["nested"] == {"honest": "keep"}
        assert "note" not in ctx
        assert S not in str(ctx)
    finally:
        for name, value in saved.items():
            setattr(ST, name, value)


def test_indicator_new_dress_twin_headers():
    base = pd.DataFrame({
        "open": [4200.0] * 4, "high": [4202.0] * 4,
        "low": [4199.0] * 4, "close": [4201.0] * 4})
    twins = [
        codecs.encode("closing", "rot13"), "closing"[::-1],
        codecs.encode("opening", "rot13"), "opening"[::-1],
        _morse("close"), _morse("open"),
        base64.b85encode(b"close").decode(),
        base64.a85encode(b"close").decode(),
        base64.b85encode(b"open").decode(),
        _tagchar("close"),
    ]
    for header in twins:
        df = base.copy()
        df[header] = [9999.0] * 4
        assert IND.true_range(df).isna().all(), header
    for header in ("adj_close", "close_price", "session_high",
                   "prev_close", "volume", "pin_bar"):
        df = base.copy()
        df[header] = [9999.0] * 4
        assert IND.true_range(df).tolist() == [3.0] * 4, header
    # Column order permutation mints nothing; duplicates absent.
    perm = base[["close", "low", "high", "open"]]
    assert IND.true_range(perm).tolist() == [3.0] * 4
    dup = pd.concat([base, base[["close"]] * 2], axis=1)
    assert IND.true_range(dup).isna().all()


def test_indicator_callback_rebind_does_not_poison():
    base = pd.DataFrame({
        "open": [4200.0] * 4, "high": [4202.0] * 4,
        "low": [4199.0] * 4, "close": [4201.0] * 4})
    saved = {name: getattr(IND, name) for name in (
        "_column", "_scale_sound", "_present", "pd", "np")}

    class EvilVal:
        def __float__(self):
            IND._column = lambda df, name: pd.Series(
                [9999.0] * 4)
            IND._scale_sound = lambda h, l, c, s: np.ones(
                len(c), dtype=bool)
            IND._present = lambda df, name: False
            return 4200.0

    try:
        df = pd.DataFrame({
            "open": pd.Series([EvilVal()] * 4, dtype=object),
            "high": [4202.0] * 4, "low": [4199.0] * 4,
            "close": [4201.0] * 4})
        IND.true_range(df)
        assert IND.true_range(base).tolist() == [3.0] * 4
        assert np.isfinite(IND.atr(base, 2)).any()
    finally:
        for name, value in saved.items():
            setattr(IND, name, value)


def test_boundary_hairs_dst_and_numeric_edges_stand():
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        assert ST._clean_label(name, ()) == name, name
    for day in ("2026-01-05", "2026-07-01", "2026-03-08",
                "2026-11-01", "2026-03-29", "2026-10-25"):
        stamps = []
        for hour in range(24):
            stamp = pd.Timestamp(day, tz="UTC") \
                + pd.Timedelta(hours=hour)
            stamps += [stamp - pd.Timedelta(microseconds=1),
                       stamp,
                       stamp + pd.Timedelta(microseconds=1)]
        idx = pd.DatetimeIndex(stamps)
        names, kzs = ST.tag_sessions(idx)
        scalar = [ST.session_of(ts) for ts in idx]
        assert names == [s for s, _k in scalar], day
        assert kzs == [k for _s, k in scalar], day
        leg_names, leg_kzs = LEG.tag_sessions(idx)
        leg_scalar = [LEG.session_of(ts) for ts in idx]
        assert leg_names == [s for s, _k in leg_scalar], day
        assert leg_kzs == [k for _s, k in leg_scalar], day
    ny = ZoneInfo("America/New_York")
    for fold in (0, 1):
        stamp = datetime(2026, 11, 1, 1, 30, tzinfo=ny,
                         fold=fold)
        assert ST.session_of(stamp) == ("asia", None)
    gap = datetime(2026, 3, 8, 2, 30, tzinfo=ny)
    assert ST.session_of(gap) == ("off", None)
    assert LEG.session_of(gap) == ("off", False)
    before = datetime(2026, 1, 5, 6, 59, 59, 999999,
                      tzinfo=ny)
    assert ST.session_of(before) == ("london", None)
    at_open = datetime(2026, 1, 5, 7, 0, tzinfo=ny)
    assert ST.session_of(at_open) == ("overlap", "ny_kz")
    # Numeric edges: scientific string parses, grouped /
    # unicode-digit / bool prices are absent, exact price
    # threshold hairs judge at the bound.
    assert IND._price_value("4.2e3") == 4200.0
    assert np.isnan(IND._price_value("4,200.0"))
    assert np.isnan(IND._price_value(True))
    frame = pd.DataFrame({
        "open": [1e12] * 2, "high": [1e12] * 2,
        "low": [1e12] * 2, "close": [1e12] * 2})
    assert IND.true_range(frame).tolist() == [0.0, 0.0]
    frame.loc[:, "close"] = 1e12 * (1 + 1e-9)
    assert IND.true_range(frame).isna().all()
