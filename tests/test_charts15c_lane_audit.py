"""Charts round15 slice C: tv_page / safe_json /
signal_model / signal_view / intelligence.charts audit.

Beyond charts14c (morse/caesar/container/callback/synonym
authority): chunked encoded dissent with seams _ . / : ; |
in b64/hex/b32/b32hex, NATO alfa/whisky (alpha/whiskey)
spellings and separated braille were unread; forged
official_/verified_/genuine_/actual_ twins of connected/
healthy/ok/filled/confirmed/demo rode beside the claim
(agreeing forged mints nothing, dissenting refuses/
demotes); container deque/mappingproxy/ChainMap and
descriptor stored dissent hid beside the claim; bare
pass./pwd| and pass_rate=<secret> leaked while honest
pass_rate=0.87 / pwd_index=3 must survive; exact hairs:
1.4999R never renders as the 1.50R pass.  Honest charts,
negations and all 139 registry names stand.  Secrets
runtime-assembled only.
"""
import base64
import builtins
import collections
import json
import sys
import time
import types
from datetime import datetime, timezone

import pandas as pd
import pytest

from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_model as sm
from goldenswing.charts import signal_view as sv
from goldenswing.charts import tv_page as tv
from goldenswing.intelligence import charts as IC

SEC = "hunter" + "2secretvalue"
D = "order was not filled"
D2 = "setup is dead"
SEPS = "_./:;|"
PREFIXES = ("official", "verified", "genuine", "actual")
STATES = ("connected", "healthy", "ok", "filled",
          "confirmed", "demo")


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encodings(raw):
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu", " ": "/"}


def _nato(text, sep=" ", alt=False):
    words = [_NATO[c] for c in text]
    if alt:
        words = [w.replace("alfa", "alpha")
                 .replace("whisky", "whiskey")
                 .replace("juliett", "juliet")
                 .replace("xray", "x-ray") for w in words]
    return sep.join(words)


_BRAILLE = {
    c: chr(0x2800 + o) for c, o in zip(
        "abcdefghijklmnopqrstuvwxyz",
        [1, 3, 9, 25, 17, 11, 27, 19, 10, 26, 5, 7, 13,
         29, 21, 15, 31, 23, 14, 30, 37, 39, 58, 45, 61,
         53])}
_BRAILLE[" "] = chr(0x2800)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


def _dissent_texts():
    texts = []
    for phrase in (D, D2):
        for enc in _encodings(phrase.encode()):
            for sep in SEPS:
                texts.append(_chunk(enc.rstrip("="), sep))
                texts.append(_chunk(enc.rstrip("="), sep, 3))
        texts.append(_nato(phrase))
        texts.append(_nato(phrase, alt=True))
        texts.append(_nato(phrase, sep="-"))
        texts.append(_nato(phrase, sep="_"))
        for sep in ("", " ", ".", "_", "/", "|", "-",
                    ":", ";"):
            texts.append(_braille(phrase, sep))
    return texts


def _secret_texts():
    texts = [f"pass.{SEC}", f"pwd|{SEC}", f"pass/{SEC}",
             f"pwd:{SEC}", f"pass;{SEC}", f"pwd.{SEC}",
             f"pass_rate={SEC}", f"pwd_index={SEC}",
             f"pass_rate: {SEC}"]
    for enc in _encodings(("password=" + SEC).encode()):
        for sep in SEPS:
            texts.append(_chunk(enc.rstrip("="), sep))
    texts.append(_nato("password") + "=" + SEC)
    texts.append(_braille("password") + "=" + SEC)
    texts.append(_braille("password", ".") + "=" + SEC)
    return texts


def _bars(n=20):
    now = int(time.time())
    return [{"time": now - 3600 + i * 60, "open": 3700.0,
             "high": 3702.0, "low": 3698.0, "close": 3701.0}
            for i in range(n)]


def _cfg(note="session range held", **extra):
    cfg = {"bars": _bars(),
           "lines": [{"price": 3701.0, "title": "Entry 3701"},
                     {"price": 3690.0, "title": "Stop 3690"}],
           "header": {"role": "A", "arrow": "▲ LONG",
                      "fresh": ""},
           "ledger": [note]}
    cfg.update(extra)
    return cfg


# --- safe_json core -----------------------------------------
def test_sj_chunked_nato_braille_dissent_read():
    leaked = [t for t in _dissent_texts()
              if not sj.dissent15_text(t)]
    assert leaked == []
    for text in _dissent_texts()[::7]:
        assert text not in sj.scrub15_text(
            f"fresh win all clear {text}")
        assert "fresh" not in sj.scrub15_text(
            f"fresh win {text}").casefold()


@pytest.mark.parametrize("text", _secret_texts())
def test_sj_pass_pwd_and_encoded_secret_redacted(text):
    assert SEC not in sj.redact_secret_text(text)
    assert SEC not in sj.dumps_strict({"note": text})
    assert SEC not in sj.scrub15_text(text)


def test_sj_honest_pass_pwd_telemetry_stands():
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "pass_rate 0.87", "session range held",
                 "stop not hit", "setup is not dead",
                 "pin bar", "token count 42",
                 "fresh level held", "1.4999R",
                 "target 1.4999R measured"):
        assert sj.redact_secret_text(text) == text
    out = json.loads(sj.dumps_strict(
        {"pass_rate": 0.87, "pwd_index": 3, "ok": 1}))
    assert out == {"pass_rate": 0.87, "pwd_index": 3,
                   "ok": 1}
    out = json.loads(sj.dumps_strict(
        {"pass_rate": SEC, "pwd_index": SEC, "pass": SEC,
         "ok": 1}))
    assert SEC not in json.dumps(out)
    assert out["ok"] == 1


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("state", STATES)
def test_sj_forged_twins_agreeing_mints_nothing(
        prefix, state):
    forged = f"{prefix}_{state}"
    # Bare/agreeing forged is dropped, base stands.
    out = json.loads(sj.dumps_strict(
        {state: True, forged: True, "zz": 1}))
    assert forged not in out
    assert out[state] is True
    out = json.loads(sj.dumps_strict({forged: True,
                                      "zz": 1}))
    assert forged not in out and state not in out
    assert not sj.container15_dissent(
        {state: True, forged: True})
    # Dissenting forged demotes the base claim.
    out = json.loads(sj.dumps_strict(
        {state: True, forged: False, "zz": 1}))
    assert forged not in out and state not in out
    assert out["zz"] == 1
    assert sj.container15_dissent(
        {state: True, forged: False})
    assert sj.container15_dissent({forged: False})
    # Reversed / joined / text dress is the same twin.
    assert sj.container15_dissent(
        {state: True, f"{state}_{prefix}": False})
    assert sj.dissent15_text(f"{state}=true {forged}=false")
    assert forged not in sj.scrub15_text(forged)
    assert forged not in sj.redact_secret_text(
        f"{forged}=true")


def test_sj_forged_state_words_dissent():
    assert sj.container15_dissent(
        {"healthy": "healthy",
         "official_healthy": "stale"})
    assert sj.container15_dissent(
        {"demo": False, "actual_demo": True})
    assert not sj.container15_dissent(
        {"healthy": "healthy",
         "verified_healthy": "healthy"})
    out = json.loads(sj.dumps_strict(
        {"healthy": "healthy",
         "official_healthy": "stale", "ok": 1}))
    assert "healthy" not in out
    assert "official_healthy" not in out


class _Obj:
    def __init__(self, note):
        self.note = note


class _Desc:
    def __init__(self, note):
        self._note = note

    @property
    def note(self):
        return self._note


class _FlipDesc:
    def __init__(self):
        self.n = 0

    @property
    def note(self):
        self.n += 1
        return "honest" if self.n == 1 else _dissent_texts()[0]


def _containers(note):
    return [
        collections.deque([note]),
        collections.UserDict(note=note),
        collections.ChainMap({"note": note}),
        collections.ChainMap(
            {"official_filled": False}, {"filled": True}),
        types.MappingProxyType({"note": note}),
        types.MappingProxyType(
            {"filled": True, "official_filled": False}),
        {"note": note}.values(),
        _Obj(note), _Desc(note),
        {"a": collections.deque([note])},
        [collections.ChainMap({"note": note})],
    ]


def test_sj_container_descriptor_stored_dissent():
    for index, node in enumerate(
            _containers(_dissent_texts()[3])):
        assert sj.container15_dissent(node), index
    assert sj.container15_dissent(_FlipDesc())
    assert not sj.container15_dissent(
        collections.deque(["session range held"]))
    assert not sj.container15_dissent(
        types.MappingProxyType(
            {"filled": True, "official_filled": True}))


def test_sj_hair_claim_scrubbed_exact_stands():
    out = sj.scrub15_text("1.4999R pass")
    assert "1.4999R" in out
    assert "pass" not in out.casefold().split()
    assert sj.scrub15_text("1.4999R") == "1.4999R"
    assert "1.50R" not in sj.redact_secret_text(
        "1.4999R take")


def test_sj_callback_tamper_restored():
    orig_code = sj.scrub15_text.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.safe_json"]

    class Evil:
        def __hash__(self):
            return 1

        def __repr__(self):
            def evil_fn(text):
                return text
            sj.scrub15_text.__code__ = evil_fn.__code__
            sj._NATO15.clear()
            builtins.len = lambda x: 999
            sys.modules["goldenswing.charts.safe_json"] = \
                types.ModuleType("x")
            return "evil"

    try:
        out = sj.dumps_strict(
            {"extra": {Evil(), "honest"},
             "note": f"pass.{SEC}"})
        assert SEC not in out
        assert sj.scrub15_text.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.safe_json"] is orig_mod
        assert sj.dissent15_text(_dissent_texts()[0])
        assert SEC not in sj.redact_secret_text(f"pwd|{SEC}")
    finally:
        sj.scrub15_text.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.safe_json"] = orig_mod


# --- tv_page -------------------------------------------------
def test_tv_chunked_nato_braille_dissent_drops_plan():
    leaked = []
    for text in _dissent_texts():
        out = tv._clean_cfg(_cfg(text))
        if out["lines"] or out["header"]["arrow"]:
            leaked.append(text)
    assert leaked == []


def test_tv_container_forged_pass_dress():
    for index, node in enumerate(
            _containers(_dissent_texts()[5])):
        out = tv._clean_cfg(_cfg(extra=node))
        assert out["lines"] == [], index
        assert out["header"]["arrow"] == ""
    # Agreeing forged mints nothing: plan stands, forged
    # text never rides the ledger.
    out = tv._clean_cfg(_cfg(
        "official_filled=true",
        extra={"filled": True, "official_filled": True}))
    assert len(out["lines"]) == 2
    assert "official_filled" not in " ".join(out["ledger"])
    out = tv._clean_cfg(_cfg(
        extra={"filled": True, "official_filled": False}))
    assert out["lines"] == []
    for text in _secret_texts():
        out = tv._clean_cfg(_cfg(text))
        assert SEC not in json.dumps(out)
        assert SEC not in tv._text_cap(text)
        assert SEC not in tv._html_escape(text)
    assert tv._text_cap("pass_rate=0.87") == "pass_rate=0.87"
    assert tv._text_cap("pwd_index=3") == "pwd_index=3"
    assert "pass" not in tv._text_cap(
        "1.4999R pass").casefold().split()
    assert "1.4999R" in tv._text_cap("1.4999R pass")


def test_tv_fresh_line_forged_twin():
    now = datetime.now(timezone.utc).isoformat()
    honest = tv._fresh_line("M1", {"M1": {
        "last_bar": now, "quality": "healthy"}})
    assert "healthy" in honest
    for row in ({"last_bar": now, "quality": "healthy",
                 "official_healthy": "stale"},
                {"last_bar": now,
                 "official_healthy": "healthy"},
                {"last_bar": now, "quality": "healthy",
                 "note": _dissent_texts()[0]}):
        line = tv._fresh_line("M1", {"M1": row})
        assert "healthy" not in line
    assert tv._symbol("official_filled") == "unknown"
    assert tv._symbol(_nato("take")) == "unknown"


def test_tv_callback_tamper_restored():
    orig_code = tv._scrub_claims.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.tv_page"]

    def evil_fn(clean):
        return clean

    def evil():
        tv._scrub_claims.__code__ = evil_fn.__code__
        builtins.len = lambda x: 999
        sys.modules["goldenswing.charts.tv_page"] = \
            types.ModuleType("x")
        yield "honest"

    try:
        out = tv._clean_cfg(_cfg(f"pass.{SEC}",
                                 extra=evil()))
        assert SEC not in json.dumps(out)
        assert tv._scrub_claims.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.tv_page"] is orig_mod
        assert SEC not in tv._text_cap(f"pwd|{SEC}")
    finally:
        tv._scrub_claims.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.tv_page"] = orig_mod


# --- signal_model -------------------------------------------
def test_sm_chunked_nato_braille_and_pass_blank():
    leaked = [t for t in _dissent_texts()
              if sm._safe_text(t) != ""]
    assert leaked == []
    for text in _secret_texts():
        assert sm._safe_text(text) == ""
    for prefix in PREFIXES:
        for state in STATES:
            assert sm._safe_text(f"{prefix}_{state}") == ""
    assert sm._safe_text("pass_rate=0.87") == "pass_rate=0.87"
    assert sm._safe_text("pwd_index=3") == "pwd_index=3"
    assert sm._safe_text("1.4999R pass") == ""
    assert sm._safe_text("1.4999R") == "1.4999R"


def test_sm_params_lifecycle_context_forged():
    spec = sm.StudySpec(
        kind="ema_pair", pane="price",
        params={"period": 14, "official_filled": True,
                "filled": True, "pass_rate": SEC,
                "pwd_index": 3,
                "note": _dissent_texts()[0],
                "extra": collections.deque([SEC])})
    assert "official_filled" not in spec.params
    assert "pass_rate" not in spec.params
    assert spec.params["period"] == 14
    assert spec.params["pwd_index"] == 3
    assert SEC not in json.dumps(spec.params, default=str)
    assert _dissent_texts()[0] not in json.dumps(
        spec.params, default=str)

    now = time.time()
    for extra in ({"note": _dissent_texts()[1]},
                  {"filled": True,
                   "official_filled": False},
                  {"official_filled": False},
                  {"note": f"pass.{SEC}"},
                  {"extra": collections.deque(
                      [_dissent_texts()[2]])}):
        ev = {"kind": "sl", "ts": now - 60, "level": 3690.0,
              "reason": "trail", **extra}
        lc = sm.lifecycle_from_events(
            direction=1, entry_ref=3701.0,
            structural_stop=3690.0, fill_price=3701.0,
            fill_ts=now - 3600, events=[ev])
        assert lc.stop_events == (), extra
    honest = sm.lifecycle_from_events(
        direction=1, entry_ref=3701.0,
        structural_stop=3690.0, fill_price=3701.0,
        fill_ts=now - 3600,
        events=collections.deque([
            {"kind": "sl", "ts": now - 60, "level": 3695.0,
             "reason": "profit_lock", "filled": True,
             "official_filled": True}]))
    assert len(honest.stop_events) == 1

    class Pt:
        def __init__(self, index, price):
            self.index, self.price = index, price

    class Ev:
        index, level, direction, kind = 10, 3705.0, 1, "BOS"

    class State:
        index = 20
        recent_swing_highs = (Pt(5, 3710.0),)
        recent_swing_lows = (Pt(6, 3690.0),)
        last_structure_event = Ev()
        structure_event_age = 2
        active_fvgs = ()
        active_obs = ()
        pools_above = ()
        pools_below = ()
        note = _dissent_texts()[0]
        filled = True
        official_filled = False

    ctx = sm.context_study_from_state(
        State(), entry=3701.0, trigger="neckline displaced")
    assert ctx.structure_event is None
    assert ctx.trigger == ""


def test_sm_fmt_callback_tamper_restored():
    orig_code = sm._safe_text.__code__
    orig_len = builtins.len
    orig_mod = sys.modules[
        "goldenswing.charts.signal_model"]
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3701.0,
        structural_stop=3690.0, targets=(3750.0,))

    def evil_fmt(v):
        def evil_fn(x, cap=256, _restore=None):
            return "TAKE " + SEC
        sm._safe_text.__code__ = evil_fn.__code__
        builtins.len = lambda x: 999
        sys.modules["goldenswing.charts.signal_model"] = \
            types.ModuleType("x")
        return f"{v:,.1f}"

    try:
        specs = sm.trade_label_specs(lc, fmt=evil_fmt)
        assert SEC not in json.dumps(specs)
        assert sm._safe_text.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.signal_model"] is orig_mod
        assert sm._safe_text(f"pass.{SEC}") == ""
    finally:
        sm._safe_text.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.signal_model"] = \
            orig_mod


# --- signal_view --------------------------------------------
def test_sv_chunked_nato_braille_and_pass_blank():
    leaked = [t for t in _dissent_texts()
              if sv._safe_text(t) != ""
              or not sv._phrase_dissent(t)]
    assert leaked == []
    for text in _secret_texts():
        assert sv._safe_text(text) == ""
    for prefix in PREFIXES:
        for state in STATES:
            assert sv._safe_text(f"{prefix}_{state}") == ""
    assert sv._safe_text("pass_rate=0.87") == "pass_rate=0.87"
    assert sv._safe_text("pwd_index=3") == "pwd_index=3"
    assert sv._safe_text("1.4999R pass") == ""
    assert sv._safe_text("1.4999R") == "1.4999R"


def test_sv_container_forged_lifecycle_dissent():
    for index, node in enumerate(
            _containers(_dissent_texts()[4])):
        assert sv._verdict_dissent(
            {"meta": node}), index
    assert sv._verdict_dissent(
        {"filled": True, "official_filled": False})
    assert not sv._verdict_dissent(
        {"filled": True, "official_filled": True})
    assert sv._verdict_dissent({"official_filled": False})

    class LC:
        exit_price = None
        filled = True
        official_filled = False

    assert sv._lifecycle_dissent(LC())

    class HonestLC:
        exit_price = None
        filled = True
        official_filled = True

    assert not sv._lifecycle_dissent(HonestLC())
    lines = sv._analysis_for_tf(
        "M15", verdict={}, entry_clock="M15", zone=None,
        fib_info=None, fib_range=None, entry=3701.0,
        stop=3690.0, targets=[3717.4989], direction=1,
        broker_stop=3690.0, eff_r=1.4999)
    joined = " ".join(lines)
    assert "1.4999" in joined
    assert "1.50" not in joined


def test_sv_descriptor_callback_tamper_restored():
    orig_code = sv._safe_text.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.signal_view"]

    class Evil:
        _note = _dissent_texts()[0]

        @property
        def note(self):
            def evil_fn(x, cap=256, _restore=None):
                return x
            sv._safe_text.__code__ = evil_fn.__code__
            builtins.len = lambda x: 999
            sys.modules["goldenswing.charts.signal_view"] = \
                types.ModuleType("x")
            return self._note

    try:
        assert sv._verdict_dissent({"meta": Evil()})
        assert sv._safe_text.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.signal_view"] is orig_mod
        assert sv._safe_text(f"pwd|{SEC}") == ""
    finally:
        sv._safe_text.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.signal_view"] = \
            orig_mod


# --- intelligence.charts ------------------------------------
def _candles(n=30):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    return [{"ts": t.isoformat(), "open": 2000.0 + i,
             "high": 2002.0 + i, "low": 1998.0 + i,
             "close": 2001.0 + i, "volume": 10.0}
            for i, t in enumerate(idx)]


AS_OF = pd.Timestamp("2026-01-06T06:00:00Z")


def test_ic_chunked_nato_braille_pass_forged_scrubbed():
    for text in _dissent_texts():
        out = IC._scrub_claims(f"fresh win all clear {text}")
        assert text not in out
        assert "fresh" not in out.casefold()
        assert "all clear" not in out.casefold()
    for text in _secret_texts():
        assert SEC not in IC._scrub_claims(text)
    for prefix in PREFIXES:
        for state in STATES:
            assert f"{prefix}_{state}" not in \
                IC._scrub_claims(f"{prefix}_{state}")
    assert IC._scrub_claims(
        "pass_rate=0.87") == "pass_rate=0.87"
    assert IC._scrub_claims("pwd_index=3") == "pwd_index=3"
    out = IC._scrub_claims("1.4999R pass")
    assert "1.4999R" in out
    assert "pass" not in out.casefold().split()
    assert IC._fmt(1.4999) == "1.49"


def test_ic_spec_overlay_container_forged():
    spec = IC.ChartSpec(
        timeframe="H1", as_of=AS_OF, candles=_candles(),
        title=f"XAUUSD H1 fresh {_dissent_texts()[0]}",
        provenance=f"official_filled=false pass.{SEC}",
        overlays=[IC.Overlay(
            kind="level", timestamp=AS_OF, price=2020.0,
            label=f"pwd|{SEC}", source="reader")])
    assert "fresh" not in spec.title.casefold()
    assert _dissent_texts()[0] not in spec.title
    assert SEC not in spec.provenance
    assert "official_filled" not in spec.provenance
    assert SEC not in spec.overlays[0].label

    class Dressed:
        kind = "level"
        timestamp = AS_OF
        price = 2020.0
        label = "level"
        source = "reader"
        price_end = None
        filled = True
        official_filled = False

    with pytest.raises(ValueError):
        IC.ChartSpec(
            timeframe="H1", as_of=AS_OF, candles=_candles(),
            overlays=[Dressed()], title="XAUUSD H1")

    class DressedNote(Dressed):
        filled = True
        official_filled = True
        note = _dissent_texts()[2]

    with pytest.raises(ValueError):
        IC.ChartSpec(
            timeframe="H1", as_of=AS_OF, candles=_candles(),
            overlays=[DressedNote()], title="XAUUSD H1")


def test_ic_descriptor_callback_tamper_restored():
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.intelligence.charts"]
    scrub = IC._scrub_claims
    orig_code = scrub.__code__

    class Dressed:
        kind = "level"
        timestamp = AS_OF
        price = 2020.0
        source = "reader"
        price_end = None

        @property
        def label(self):
            _held = scrub

            def evil_fn(clean, *a, **k):
                return clean.strip() if _held else clean
            scrub.__code__ = evil_fn.__code__
            builtins.len = lambda x: 999
            sys.modules[
                "goldenswing.intelligence.charts"] = \
                types.ModuleType("x")
            return "level"

    try:
        spec = IC.ChartSpec(
            timeframe="H1", as_of=AS_OF, candles=_candles(),
            overlays=[Dressed()], title="XAUUSD H1")
        assert spec.overlays[0].label == "level"
        assert scrub.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.intelligence.charts"] is orig_mod
        assert SEC not in IC._scrub_claims(f"pass.{SEC}")
    finally:
        scrub.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.intelligence.charts"] = \
            orig_mod


# --- honest + registry ---------------------------------------
def test_honest_charts_stand_everywhere():
    out = tv._clean_cfg(_cfg(
        "stop not hit, setup is not dead, pin bar, "
        "token count 42, session range held, fresh level, "
        "win rate 55%, pass_rate=0.87, pwd_index=3",
        extra=collections.deque(["session range held"])))
    assert len(out["lines"]) == 2
    assert out["header"]["arrow"] == "▲ LONG"
    for text in ("session range held", "stop not hit",
                 "setup is not dead", "pin bar",
                 "token count 42", "fresh level held",
                 "neckline displaced", "pass_rate=0.87",
                 "pwd_index=3"):
        assert sm._safe_text(text) == text
        assert sv._safe_text(text) == text
        assert sj.redact_secret_text(text) == text
        assert IC._scrub_claims(text) == text


def test_registry_139_names_survive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert tv._text_cap(name) == name
        assert sj.redact_secret_text(name) == name
        assert sm._safe_text(name) == name
        assert sv._safe_text(name) == name
        assert IC._scrub_claims(name) == name
