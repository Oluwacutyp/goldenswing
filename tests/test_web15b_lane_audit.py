"""Web round15 slice B: desk_web + signal_web.

Beyond web14b: chunked encoded dissent seamed by
_ . / : ; | inside base64/hex/base32/base32hex, NATO
alfa/whisky spelling, separated braille, forged
official_/verified_/genuine_/actual_ twins +
connected/healthy/ok/filled/confirmed/demo, container
deque/mappingproxy/ChainMap stored dissent, callback/
descriptor tamper restored, bare pass./pwd| and
pass_rate=<secret> dress redacted while honest
pass_rate/pwd_index telemetry is preserved.  Exact
hairs: 1.4999R is not 1.50R, in format, twin or verdict.
Honest desk/signal names and all 139 registry names
survive; TAKE only when earned, else NOT TAKEN named.
Secrets are runtime-assembled, never literals.
"""
import base64
import collections
import json
import re
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

from goldenswing.charts import desk_web as dw
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk_web import _label, render_desk_web
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_SECRET = "hunter" + "2xyz9"
_SEPS = ("_", ".", "/", ":", ";", "|")
_ENCODERS = {
    "b64": lambda s: base64.b64encode(s.encode()).decode(),
    "hex": lambda s: s.encode().hex(),
    "b32": lambda s: base64.b32encode(s.encode()).decode(),
    "b32hex": lambda s: base64.b32hexencode(
        s.encode()).decode(),
}
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu",
}
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


def _nato(text, sep=" "):
    return sep.join(
        _NATO[c] if c.isalpha() else "/" for c in text)


def _braille(text, sep=""):
    return sep.join(
        _BRAILLE[c] if c.isalpha() else "⠀" for c in text)


def _cand(i=0, r=2.0, entry=2600.0, reason="target"):
    return {"bar": i,
            "time": f"2025-12-{i + 1:02d}T10:00:00+00:00",
            "entry": entry, "stop": entry - 5.0,
            "target": entry + 10.0, "atr": 5.0, "r": r,
            "reason": reason, "hold": 3}


def _model(**kw):
    model = {
        "verdict": "TAKE", "as_of": "2025-12-20T00:00:00+00:00",
        "summary": {"n": 10, "wins": 10, "total_r": 20.0,
                    "expectancy": 2.0, "win_rate": 1.0,
                    "profit_factor": None},
        "groups": [{"code": "target", "count": 10,
                    "candidates": [_cand(i, entry=2600 + i * 20)
                                   for i in range(10)]}],
        "r_sequence": [2.0] * 10,
        "h1": {"last_close": 2600.0, "atr": 5.0, "rsi": 50.0}}
    model.update(kw)
    return model


def _embedded(page):
    m = re.search(
        r'<script type="application/json" id="sw-model">'
        r'(.*?)</script>', page, re.DOTALL)
    assert m, "embedded model JSON missing"
    return json.loads(m.group(1))


def _dissent_everywhere(phrase):
    assert sw._phrase_dissent(phrase), phrase
    assert dw._phrase_dissent(phrase), phrase
    assert sw._model_dissent(
        {"verdict": "TAKE", "note": phrase}), phrase
    assert dw._stats_dissent(
        {"closed": 10, "note": phrase}), phrase
    assert sw._safe_text(phrase) is None, phrase
    assert _label(phrase) is None, phrase


def _honest_everywhere(phrase):
    assert not sw._phrase_dissent(phrase), phrase
    assert not dw._phrase_dissent(phrase), phrase
    assert not sw._model_dissent(
        {"verdict": "TAKE", "note": phrase}), phrase
    assert not dw._stats_dissent(
        {"closed": 10, "note": phrase}), phrase


# --------------------------------------- chunked encoded
def test_chunked_encoded_dissent_everywhere():
    for plain in ("no fill", "owner vetoed", "not taken",
                  "rejected"):
        for enc in _ENCODERS.values():
            for sep in _SEPS:
                _dissent_everywhere(_chunk(enc(plain), sep))
    # Narrower/wider chunks, lowercase base32/base32hex,
    # and a chunked blob inside prose.
    for sep in _SEPS:
        _dissent_everywhere(_chunk(
            _ENCODERS["hex"]("no fill"), sep, 2))
        _dissent_everywhere(_chunk(
            base64.b32encode(b"owner vetoed").decode().lower(),
            sep, 3))
        _dissent_everywhere(_chunk(
            base64.b32hexencode(
                b"not taken").decode().lower(), sep, 5))
        dressed = _chunk(_ENCODERS["b64"]("no fill"), sep)
        assert sw._phrase_dissent(f"note {dressed} end")
        assert dw._phrase_dissent(f"note {dressed} end")
    # Chunked dress of honest words is honest.
    for enc in _ENCODERS.values():
        for sep in _SEPS:
            _honest_everywhere(
                _chunk(enc("session range held"), sep))
    emb = _embedded(sw.build_signal_web_page(_model(
        reader_line=_chunk(_ENCODERS["b32hex"]("no fill"),
                           "|"))))
    assert emb["verdict"] == "HOLD"
    assert "NOT TAKEN" in emb["verdict_line"]
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": _chunk(_ENCODERS["hex"]("owner vetoed"), ":")})
    assert "contradict" in desk and "NOT TAKEN" in desk


def test_chunked_encoded_secret_never_leaks():
    plain = "pass" + "word: " + _SECRET
    for enc in _ENCODERS.values():
        for sep in _SEPS:
            dressed = _chunk(enc(plain), sep)
            assert sw._safe_text(dressed) is None, dressed
            assert _label(dressed) is None, dressed
            assert sw._model_dissent(
                {"verdict": "TAKE", "note": dressed}), dressed
    page = sw.build_signal_web_page(_model(
        reader_line=_chunk(_ENCODERS["b64"](plain), "_")))
    assert _SECRET not in page
    assert _embedded(page)["verdict"] == "HOLD"


# --------------------------------------- NATO / braille
def test_nato_alfa_whisky_and_braille_dissent():
    for sep in (" ", "_", ".", "/", ":", ";", "|", "-"):
        # alfa in "not taken", whisky in "owner vetoed".
        _dissent_everywhere(_nato("not taken", sep))
        _dissent_everywhere(_nato("owner vetoed", sep))
        _dissent_everywhere(_nato("no fill", sep))
        _dissent_everywhere(_nato("refused", sep))
    # alpha/whiskey variants and concatenated NATO words.
    _dissent_everywhere(_nato("not taken").replace(
        "alfa", "alpha"))
    _dissent_everywhere(_nato("owner vetoed").replace(
        "whisky", "whiskey"))
    _dissent_everywhere(_nato("nottaken", ""))
    _dissent_everywhere("note " + _nato("nofill") + " end")
    for sep in ("", " ", "_", ".", "/", ":", ";", "|", "-"):
        _dissent_everywhere(_braille("not taken", sep))
        _dissent_everywhere(_braille("owner vetoed", sep))
        _dissent_everywhere(_braille("refused", sep))
    _dissent_everywhere(
        "note " + _braille("no fill", ".") + " end")
    # Honest NATO/braille dress stands.
    _honest_everywhere(_nato("session range held"))
    _honest_everywhere(_braille("session", "_"))
    _honest_everywhere(_braille("geometryok", "."))
    assert sw._model_dissent(
        {"verdict": "TAKE",
         "reader_line": _braille("no fill", "|")})


# --------------------------------------- forged twins
def test_forged_authority_twins_never_mint():
    for prefix in ("official", "verified", "genuine",
                   "actual"):
        for suffix in ("connected", "healthy", "ok",
                       "filled", "confirmed", "demo"):
            key = f"{prefix}_{suffix}"
            for value in (True, False, "yes", 0, 1):
                assert sw._model_dissent(
                    {"verdict": "TAKE", key: value}), (key, value)
                assert dw._stats_dissent(
                    {"closed": 10, key: value}), (key, value)
            for text in (key, f"{key}=True",
                         f"{prefix} {suffix}",
                         f'{{"{key}": true}}',
                         f"{suffix}_{prefix}", key.replace("_", "")):
                assert sw._phrase_dissent(text), text
                assert dw._phrase_dissent(text), text
            assert sw._safe_text(key) is None, key
            assert _label(key) is None, key
            assert sw._ident(key, 64) is None, key
    assert sw._model_dissent(
        {"verdict": "TAKE", "official_connected": True})
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "verified_healthy": True})
    assert "contradict" in desk and "NOT TAKEN" in desk
    # Honest forged-authority neighbours stay open.
    for name in ("official_volume", "verified_session",
                 "genuine_volume", "actual_spread",
                 "official_filled_count", "official_okay"):
        _honest_everywhere(name)
        assert not sw._model_dissent(
            {"verdict": "TAKE", name: 3}), name
        assert not dw._stats_dissent(
            {"closed": 10, name: 3}), name


# --------------------------------------- containers
def test_container_stored_dissent_and_honest():
    dissent = (
        collections.deque(["no fill"]),
        collections.deque([{"official_ok": True}]),
        collections.deque([collections.deque(["no fill"])]),
        MappingProxyType({"note": "no fill"}),
        MappingProxyType({"official_ok": True}),
        collections.ChainMap({"note": "no fill"}),
        collections.ChainMap(
            {"note": "session range held"},
            {"meta": "owner vetoed"}),
        collections.ChainMap(
            {}, {"meta": collections.deque(["no fill"])}),
        {"meta": collections.deque(["no fill"])},
        [collections.ChainMap({"note": "no fill"})],
    )
    for cont in dissent:
        assert sw._model_dissent(
            {"verdict": "TAKE", "meta": cont}), cont
        assert dw._stats_dissent(
            {"closed": 10, "meta": cont}), cont

    class LieDeque(collections.deque):
        def __iter__(self):
            return iter(["session range held"])

    class LieChain(collections.ChainMap):
        @property
        def maps(self):
            return [{"note": "session range held"}]

        @maps.setter
        def maps(self, value):
            self.__dict__["maps"] = value

    for cont in (LieDeque(["no fill"]),
                 LieChain({"note": "no fill"})):
        assert sw._model_dissent(
            {"verdict": "TAKE", "meta": cont}), cont
        assert dw._stats_dissent(
            {"closed": 10, "meta": cont}), cont
    honest = (
        collections.deque(["session range held"]),
        collections.deque([3715.0, 3720.0]),
        MappingProxyType(
            {"note": "session range held", "pass_rate": 0.87}),
        collections.ChainMap(
            {"note": "session range held"}, {"pwd_index": 3}),
    )
    for cont in honest:
        assert not sw._model_dissent(
            {"verdict": "TAKE", "meta": cont}), cont
        assert not dw._stats_dissent(
            {"closed": 10, "meta": cont}), cont
    assert sw._model_dissent(
        {"verdict": "TAKE",
         "meta": collections.ChainMap({"note": "no fill"})})


# --------------------------------------- callback/descriptor
def test_descriptor_stored_and_flipping_dissent():
    class Prop:
        @property
        def note(self):
            return "no fill"

    class PropContainer:
        @property
        def note(self):
            return collections.ChainMap({"note": "no fill"})

    class Desc:
        def __get__(self, obj, objtype=None):
            return "owner vetoed"

    class WithDesc:
        note = Desc()

    class Flip:
        def __init__(self):
            self.n = 0

        @property
        def note(self):
            self.n += 1
            return "session range held" if self.n == 1 \
                else "no fill"

    class FlipBack:
        def __init__(self):
            self.n = 0

        @property
        def note(self):
            self.n += 1
            return "no fill" if self.n == 1 \
                else "session range held"

    class DictProp(dict):
        @property
        def note(self):
            return "no fill"

    class ListProp(list):
        @property
        def note(self):
            return "no fill"

    class ClassAttr:
        note = "no fill"

    for make in (Prop, PropContainer, WithDesc, Flip,
                 FlipBack, lambda: DictProp(note="ok"),
                 lambda: ListProp(["ok"]), ClassAttr):
        assert sw._model_dissent(
            {"verdict": "TAKE", "meta": make()}), make
        assert dw._stats_dissent(
            {"closed": 10, "meta": make()}), make

    class HonestProp:
        @property
        def note(self):
            return "session range held"

    assert not sw._model_dissent(
        {"verdict": "TAKE", "meta": HonestProp()})
    assert not dw._stats_dissent(
        {"closed": 10, "meta": HonestProp()})


def test_callback_tamper_restored_and_never_mints():
    dressed = _chunk(_ENCODERS["b32hex"]("no fill"), "|")
    orig_b32hex = base64.b32hexdecode

    def poison_sw():
        yield {"note": "ok"}
        sw._decoded15 = lambda *a, **k: []
        sw._dissent15 = lambda *a, **k: False
        sw._NATO15 = {}
        sw._restore_vocab = lambda *a, **k: None
        base64.b32hexdecode = lambda *a, **k: b""
        yield {"note": dressed}

    try:
        emb = _embedded(sw.build_signal_web_page(
            _model(meta=poison_sw())))
        assert emb["verdict"] == "HOLD"
        assert "NOT TAKEN" in emb["verdict_line"]
    finally:
        base64.b32hexdecode = orig_b32hex
    assert base64.b32hexdecode is orig_b32hex
    assert sw._phrase_dissent(dressed)
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"

    def poison_dw():
        yield {"note": "ok"}
        dw._decoded15 = lambda *a, **k: []
        dw._secret15 = lambda *a, **k: False
        dw._restore_vocab = lambda *a, **k: None
        base64.b32hexdecode = lambda *a, **k: b""
        yield {"note": dressed}

    stats = {"closed": 10, "expectancy": 0.5,
             "win_rate": 0.6, "meta": poison_dw()}
    try:
        desk = render_desk_web(stats)
        assert "contradict" in desk and "NOT TAKEN" in desk
    finally:
        base64.b32hexdecode = orig_b32hex
    assert dw._phrase_dissent(dressed)
    assert "+0.500R" in render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6})

    # A descriptor that tampers mid-read cannot blind the
    # scan that invoked it, or the next caller.
    class Tamper:
        @property
        def note(self):
            sw._dissent15 = lambda *a, **k: False
            sw._FORGED15 = frozenset()
            return "official_ok"

    assert sw._model_dissent(_model(meta=Tamper()))
    assert sw._phrase_dissent("official_ok")
    assert sw._phrase_dissent(dressed)


# --------------------------------------- bare pass/pwd
def test_bare_pass_pwd_secret_redacted():
    texts = (
        "pass." + _SECRET, "pwd|" + _SECRET,
        "pass;" + _SECRET, "pass/" + _SECRET,
        "pwd." + _SECRET, "pass|" + _SECRET,
        "note pass." + _SECRET + " end",
        "pass_rate=" + _SECRET, "pwd_index=" + _SECRET,
        "pass_rate: " + _SECRET, "pwd_index: " + _SECRET,
        "official_pass_rate=" + _SECRET,
        "pass " + _SECRET, "the pass is " + _SECRET,
        "pwd " + _SECRET, "pass.", "pwd|",
    )
    for text in texts:
        assert sw._safe_text(text) is None, text
        assert _label(text) is None, text
        assert sw._phrase_dissent(text), text
        assert dw._phrase_dissent(text), text
        assert sw._model_dissent(
            {"verdict": "TAKE", "note": text}), text
        assert dw._stats_dissent(
            {"closed": 10, "note": text}), text
    for key in ("pass", "pwd", "pass_rate", "pwd_index",
                "official_pass_rate"):
        assert sw._model_dissent(
            {"verdict": "TAKE", key: _SECRET}), key
        assert dw._stats_dissent(
            {"closed": 10, key: _SECRET}), key
    assert sw._model_dissent(
        {"verdict": "TAKE", "reader_line": "pass." + _SECRET})
    assert sw._safe_text("pass." + _SECRET) is None
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": "pwd|" + _SECRET})
    assert _SECRET not in desk and "NOT TAKEN" in desk
    # A redacted placeholder is not a leak.
    assert not sw._model_dissent(_model(pass_="<redacted>"))
    assert not sw._model_dissent(
        _model(**{"pass": "<redacted>"}))
    assert not dw._stats_dissent(
        {"closed": 10, "pwd": "<redacted>"})


def test_honest_pass_rate_pwd_index_preserved():
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "pass_rate: 0.87", "pwd_index: 3",
                 "pass_rate 0.87", "pwd_index 3",
                 "pass/fail", "pass rate rose"):
        assert not sw._phrase_dissent(text), text
        assert not dw._phrase_dissent(text), text
        assert sw._safe_text(text) == text, text
    assert _label("pass_rate") == "pass_rate"
    assert _label("pwd_index") == "pwd_index"
    assert sw._ident("pass_rate", 64) == "pass_rate"
    assert sw._ident("pwd_index", 64) == "pwd_index"
    assert not sw._model_dissent(
        _model(pass_rate=0.87, pwd_index=3))
    assert not dw._stats_dissent(
        {"closed": 10, "pass_rate": 0.87, "pwd_index": 3})
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"pass_rate": {
            "closed": 10, "expectancy": 0.5,
            "win_rate": 0.6}}})
    assert "pass_rate" in desk and "+0.500R" in desk
    assert not sw._model_dissent(
        {"verdict": "TAKE", "pass_rate": 0.87})


# --------------------------------------- exact hairs
def test_exact_hairs_14999_is_not_150():
    assert sw._fmt_r(1.4999) == "+1.4999R"
    assert sw._fmt_r(1.5) == "+1.50R"
    assert sw._fmt_pf(1.4999) == "1.4999"
    assert sw._fmt_pf(1.5) == "1.50"
    assert dw._fmt_exp(1.4999) != "+1.500R"
    assert "1.4999" in dw._fmt_exp(1.4999)
    assert dw._fmt_exp(0.5) == "+0.500R"
    assert dw._pct(0.4999) != "50%"
    assert dw._pct(0.5) == "50%"
    # A twin a hair under the rule line beside the exact
    # line is dissent, in float/Decimal/Fraction/string.
    twins = (
        ("r", 1.5, 1.4999), ("total_r", 1.5, 1.4999),
        ("profit_factor", 1.5, 1.4999),
        ("expectancy", 0.5, 0.4999),
        ("win_rate", 0.5, 0.4999),
        ("r", 1.5, Decimal("1.4999")),
        ("r", 1.5, Fraction(14999, 10000)),
        ("r", 1.5, "1.4999"),
    )
    for key, exact, hair in twins:
        assert sw._model_dissent(_model(
            **{key: exact, f"{key}_usd": hair})), (key, hair)
        assert dw._stats_dissent(
            {"closed": 10, key: exact,
             f"{key}_usd": hair}), (key, hair)
    # Agreeing exact twins stand.
    assert not sw._model_dissent(_model(
        r=1.5, r_usd=1.5, win_rate=0.5, win_rate_usd=0.5))
    # A book a hair under every floor never earns TAKE;
    # the exact-floor book does.
    for win_r, total, exp, pf, verdict in (
            (2.9998, 4.999, 0.4999, 1.4999, "HOLD"),
            (3.0, 5.0, 0.5, 1.5, "TAKE")):
        model = _model(
            summary={"n": 10, "wins": 5, "total_r": total,
                     "expectancy": exp, "win_rate": 0.5,
                     "profit_factor": pf},
            groups=[
                {"code": "target", "count": 5,
                 "candidates": [
                     _cand(i, r=win_r, entry=2600 + i * 20)
                     for i in range(5)]},
                {"code": "stop", "count": 5,
                 "candidates": [
                     _cand(i + 5, r=-2.0,
                           entry=2700 + i * 20,
                           reason="stop")
                     for i in range(5)]}],
            r_sequence=[win_r] * 5 + [-2.0] * 5)
        assert _embedded(sw.build_signal_web_page(
            model))["verdict"] == verdict, verdict
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.4999,
        "win_rate": 0.4999})
    assert "+0.500R" not in desk and "1.4999" not in desk
    assert "0.4999" in desk


# --------------------------------------- pinned honest
def test_pinned_honest_and_registry139_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert not sw._phrase_dissent(name), name
        assert not dw._phrase_dissent(name), name
    for name in ("session_london", "session_asia_sweep",
                 "pin_bar", "token_count", "fencing_token",
                 "sweep_index", "planned_targets",
                 "margin_usd", "currency_usd", "stop_loss",
                 "levels_h4", "pass_rate", "pwd_index"):
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
    assert sw._safe_text("<redacted>") == "<redacted>"
    assert _label("<redacted>") == "<redacted>"
    _honest_everywhere("stop not hit")
    _honest_everywhere("setup is not dead")
    _honest_everywhere("order was not rejected")
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"token_count": {
            "closed": 10, "expectancy": 0.5,
            "win_rate": 0.6}}})
    assert "token_count" in desk and "+0.500R" in desk
    assert sw.VERDICT_MIN_EXP == 0.5
    assert sw.VERDICT_MIN_WIN_RATE == 0.5
    assert sw.VERDICT_MIN_PF == 1.5
