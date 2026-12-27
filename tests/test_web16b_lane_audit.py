"""Web round16 slice B: desk_web + signal_web + safe_json.

Round16 shapes beside an exact TAKE claim: seam-chunked
and double-encoded base85/ascii85/uu dissent, morse
(slash/pipe/unicode) and punycode/caesar/atbash/reversed
dissent, authority synonyms (authenticated/real/true/
valid/recognized/recognised) and transformed authority
(rot13/reversed/atbash/caesar/encoded/morse/punycode)
beside identity/outcome stems, dressed secrets
(chunked/uu/double token and password, parenthetical
encoding labels), poisoned caches and callback
pin/restore.  Honest pass_rate, official/real_volume,
true_range, xn--mnchen-3ya and session/token_count
stand; all 139 registry names survive.
Secrets are runtime-assembled, never literals.
"""
import base64
import binascii
import codecs
import json
import re

from goldenswing.charts import desk_web as dw
from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_web as sw
from goldenswing.charts.desk_web import _label, render_desk_web
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_SECRET = "hunter" + "2xyz9"
_TOKEN = "123456789:AAE" + "abc123XYZsecretvaluemore"
_SEPS = ("_", ".", "/", ":", ";", "|")
_MORSE = {
    "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
    "e": ".", "f": "..-.", "g": "--.", "h": "....",
    "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
    "m": "--", "n": "-.", "o": "---", "p": ".--.",
    "q": "--.-", "r": ".-.", "s": "...", "t": "-",
    "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
    "y": "-.--", "z": "--.."}
_AUTH16 = ("official", "verified", "genuine", "actual",
           "authenticated", "real", "true", "valid",
           "recognized", "recognised")
_STEM16 = ("connected", "healthy", "ok", "filled",
           "confirmed", "demo", "outcome", "owner",
           "chat", "sender", "recipient")


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _births(raw):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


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
    assert sj.dissent15_text(phrase), phrase
    assert sw._model_dissent(
        {"verdict": "TAKE", "note": phrase}), phrase
    assert dw._stats_dissent(
        {"closed": 10, "note": phrase}), phrase
    assert sj.container15_dissent({"note": phrase}), phrase
    assert sw._safe_text(phrase) is None, phrase
    assert _label(phrase) is None, phrase


def _honest_everywhere(phrase):
    assert not sw._phrase_dissent(phrase), phrase
    assert not dw._phrase_dissent(phrase), phrase
    assert not sj.dissent15_text(phrase), phrase
    assert not sw._model_dissent(
        {"verdict": "TAKE", "note": phrase}), phrase
    assert not dw._stats_dissent(
        {"closed": 10, "note": phrase}), phrase
    assert not sj.container15_dissent({"note": phrase}), phrase
    assert sj.scrub15_text(phrase) == phrase, phrase
    assert sj.redact_secret_text(phrase) == phrase, phrase


# --------------------------------- seam / double births
def test_seam_chunked_and_double_births_dissent():
    for plain in (b"no fill", b"not filled",
                  b"owner vetoed", b"not taken"):
        for enc in _births(plain).values():
            _dissent_everywhere(enc)
            for sep in _SEPS:
                _dissent_everywhere(_chunk(enc, sep))
            outer = base64.b85encode(enc.encode()).decode()
            _dissent_everywhere(outer)
            _dissent_everywhere(_chunk(outer.rstrip("="), "_"))
            _dissent_everywhere(
                base64.b64encode(enc.encode()).decode())
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    _dissent_everywhere(f"note {dressed} end")
    # Honest dress decodes to honest words and stands.
    for enc in _births(b"session range held").values():
        _honest_everywhere(enc)
        for sep in _SEPS:
            _honest_everywhere(_chunk(enc, sep))
    _honest_everywhere(_chunk(
        base64.b85encode(b"gold long entry").decode(), "_"))
    _honest_everywhere(_chunk(
        base64.a85encode(b"gold long entry").decode(), "."))
    emb = _embedded(sw.build_signal_web_page(
        _model(reader_line=dressed)))
    assert emb["verdict"] == "HOLD"
    assert "NOT TAKEN" in emb["verdict_line"]
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": _chunk(_births(b"owner vetoed")["uu"], ":")})
    assert "contradict" in desk and "NOT TAKEN" in desk


# --------------------------------- morse / puny / caesar
def test_morse_puny_caesar_dissent():
    for word in ("nofill", "notfilled", "nottaken",
                 "ownervetoed", "rejected", "withdrawn"):
        for sep in (" ", "/", "|"):
            _dissent_everywhere(_morse(word, sep))
        _dissent_everywhere(
            _morse(word).replace("-", "—").replace(".", "·"))
        _dissent_everywhere(
            _morse(word).replace("-", "–").replace(".", "•"))
        _dissent_everywhere(f"xn--{word}-")
        for shift in (1, 3, 7, 25):
            _dissent_everywhere(_caesar(word, shift))
        _dissent_everywhere(_atbash(word))
        _dissent_everywhere(codecs.encode(word, "rot_13"))
        _dissent_everywhere(word[::-1])
    _dissent_everywhere(_caesar("no fill", 3))
    _dissent_everywhere("note " + _morse("nofill", "/") + " end")
    _honest_everywhere(_morse("gold"))
    _honest_everywhere("xn--mnchen-3ya")
    _honest_everywhere("session range held")


# --------------------------------- authority synonyms
def test_authority_synonym_twins_never_mint():
    for auth in _AUTH16:
        for stem in _STEM16:
            key = f"{auth}_{stem}"
            for text in (key, f"{key}=false", f"{key}=true",
                         f"{auth} {stem}", f"{stem}_{auth}",
                         f"{auth}{stem}",
                         f'{{"{key}": false}}'):
                assert sw._phrase_dissent(text), text
                assert dw._phrase_dissent(text), text
            # safe_json: a dissenting/forged value beside
            # the claim is dissent; scrub drops the twin.
            for value in ("false", "live", "rejected",
                          "mirror"):
                assert sj.dissent15_text(
                    f"{key}={value}"), (key, value)
            assert key not in sj.scrub15_text(f"{key}=false")
            assert sw._safe_text(key) is None, key
            assert _label(key) is None, key
            assert sw._ident(key, 64) is None, key
            for value in (True, False, "yes", 0, 1,
                          "mirror", "rejected"):
                assert sw._model_dissent(
                    {"verdict": "TAKE", key: value}), (key, value)
                assert dw._stats_dissent(
                    {"closed": 10, key: value}), (key, value)
            assert sj.container15_dissent({key: False}), key
            assert sj.container15_dissent(
                {key: "mirror"}), key
            dumped = sj.dumps_strict(
                {key: False, "real_volume": 1234})
            assert key not in dumped, key
            assert "real_volume" in dumped
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "authenticated_healthy": True})
    assert "contradict" in desk and "NOT TAKEN" in desk
    emb = _embedded(sw.build_signal_web_page(
        _model(authenticated_filled=False)))
    assert emb["verdict"] == "HOLD"
    # Honest authority neighbours stay open.
    for name in ("official_volume", "real_volume",
                 "true_range", "valid_range",
                 "authenticated_session", "recognized_pattern",
                 "official_filled_count", "real_filled_count",
                 "official_range", "valid_session"):
        _honest_everywhere(name)
        assert not sw._model_dissent(
            {"verdict": "TAKE", name: 3}), name
        assert not dw._stats_dissent(
            {"closed": 10, name: 3}), name
        assert not sj.container15_dissent({name: 3}), name
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
    for text in ("real_volume=1234", "real_volume=0",
                 "true_range=1.25", "official_volume=1234",
                 "valid_range=1.2",
                 "authenticated_session=open"):
        _honest_everywhere(text)


# --------------------------------- transformed authority
def test_transformed_authority_never_mints():
    for auth in _AUTH16:
        forms = {
            "rot13": codecs.encode(auth, "rot_13"),
            "reversed": auth[::-1],
            "atbash": _atbash(auth),
            "caesar3": _caesar(auth, 3),
            "caesar7": _caesar(auth, 7),
            "b85": base64.b85encode(auth.encode()).decode(),
            "a85": base64.a85encode(auth.encode()).decode(),
            "uu": binascii.b2a_uu(
                auth.encode()).decode().strip(),
            "b64": base64.b64encode(auth.encode()).decode(),
            "hex": auth.encode().hex(),
            "morse": _morse(auth),
            "puny": f"xn--{auth}-",
        }
        for name, form in forms.items():
            text = f"{form}_filled=false"
            assert sw._phrase_dissent(text), (auth, name, text)
            assert dw._phrase_dissent(text), (auth, name, text)
            assert sj.dissent15_text(text), (auth, name, text)
            assert sw._model_dissent(
                {"verdict": "TAKE", "note": text}), text
            assert dw._stats_dissent(
                {"closed": 10, "note": text}), text
            assert sj.container15_dissent(
                {"note": text}), text
        for name in ("rot13", "b85", "morse", "puny"):
            text = f"{forms[name]}_owner=mirror"
            assert sw._phrase_dissent(text), (auth, name)
            assert dw._phrase_dissent(text), (auth, name)
            assert sj.dissent15_text(text), (auth, name)
        # Transformed stem beside plain authority.
        for name, form in {
                "rot13": codecs.encode("filled", "rot_13"),
                "reversed": "filled"[::-1],
                "atbash": _atbash("filled"),
                "caesar3": _caesar("filled", 3),
                "b85": base64.b85encode(b"filled").decode(),
                "morse": _morse("filled"),
                "puny": "xn--filled-"}.items():
            text = f"{auth}_{form}=false"
            assert sw._phrase_dissent(text), (auth, name, text)
            assert dw._phrase_dissent(text), (auth, name, text)
            assert sj.dissent15_text(text), (auth, name, text)
        # Stored transformed twin key, any surface.
        key = f"{codecs.encode(auth, 'rot_13')}_filled"
        assert sw._model_dissent(
            {"verdict": "TAKE", key: False}), key
        assert dw._stats_dissent(
            {"closed": 10, key: False}), key
        assert sj.container15_dissent({key: False}), key
        assert key not in sj.dumps_strict({key: False})
        assert _label(key) is None, key
        assert sw._ident(key, 64) is None, key
        assert sw._safe_text(key) is None, key


# --------------------------------- dressed secrets
def test_dressed_secrets_never_leak():
    for plain in ("pass" + "word: " + _SECRET,
                  "token: " + _TOKEN):
        for enc in _births(plain.encode()).values():
            _dissent_everywhere(enc)
            for sep in _SEPS:
                _dissent_everywhere(_chunk(enc, sep))
            double = base64.b85encode(enc.encode()).decode()
            _dissent_everywhere(double)
            assert _SECRET not in sj.scrub15_text(enc)
            assert enc[:14] not in sj.scrub15_text(
                "err " + enc), enc
            assert enc[:14] not in sj.redact_secret_text(
                "err " + enc), enc
            assert enc[:14] not in sj.dumps_strict(
                {"note": enc}), enc
    for dressed in (f"pass (base85) {_SECRET}",
                    f"secret (morse) {_SECRET}",
                    f"pwd (uu) {_SECRET}",
                    f"token (base85) {_SECRET}",
                    f"password (ascii85) {_SECRET}",
                    f"pass [base85] {_SECRET}",
                    f"pass {{uu}} {_SECRET}",
                    f"authenticated_pass={_SECRET}",
                    f"real_token={_SECRET}"):
        _dissent_everywhere(dressed)
        assert _SECRET not in sj.scrub15_text(dressed)
        assert _SECRET not in sj.redact_secret_text(dressed)
        assert _SECRET not in sj.dumps_strict(
            {"note": dressed})
    blob = base64.b85encode(_SECRET.encode()).decode()
    dressed = f"pass (base85) {blob}"
    _dissent_everywhere(dressed)
    assert blob not in sj.scrub15_text(dressed)
    assert blob not in sj.redact_secret_text(dressed)
    page = sw.build_signal_web_page(
        _model(reader_line=f"pass (base85) {_SECRET}"))
    assert _SECRET not in page
    assert _embedded(page)["verdict"] == "HOLD"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "note": "pwd (uu) " + _SECRET})
    assert _SECRET not in desk and "NOT TAKEN" in desk
    # Honest telemetry stands byte-identical.
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "session=open token_count=5",
                 "token_count=5"):
        _honest_everywhere(text)


# --------------------------- poisoned caches / callback
def test_poisoned_caches_never_mint():
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    secret_text = "pass (base85) " + _SECRET
    dw._PHRASE_CACHE[dressed] = False
    dw._PHRASE_CACHE["authenticated_filled=false"] = False
    dw._PLAIN_CACHE[secret_text] = False
    dw._LABEL_CACHE["authenticated_filled"] = \
        "authenticated_filled"
    sj._REDACT_CACHE[secret_text] = secret_text
    try:
        assert dw._phrase_dissent(dressed)
        assert dw._phrase_dissent(
            "authenticated_filled=false")
        assert dw._plain_secret(secret_text)
        assert _label("authenticated_filled") is None
        assert _SECRET not in sj.redact_secret_text(
            secret_text)
        assert dw._stats_dissent(
            {"closed": 10, "note": dressed})
    finally:
        dw._PHRASE_CACHE.clear()
        dw._PLAIN_CACHE.clear()
        dw._LABEL_CACHE.clear()
        sj._REDACT_CACHE.clear()


def test_callback_pin_restore_never_mints():
    dressed = _chunk(_births(b"no fill")["b85"], "_")
    orig_b85 = base64.b85decode

    def poison_sw():
        yield {"note": "ok"}
        sw._decoded15 = lambda *a, **k: []
        sw._dissent15 = lambda *a, **k: False
        sw._secret15 = lambda *a, **k: False
        sw._restore_vocab = lambda *a, **k: None
        base64.b85decode = lambda *a, **k: b""
        yield {"note": dressed}

    try:
        emb = _embedded(sw.build_signal_web_page(
            _model(meta=poison_sw())))
        assert emb["verdict"] == "HOLD"
        assert "NOT TAKEN" in emb["verdict_line"]
    finally:
        base64.b85decode = orig_b85
    assert base64.b85decode is orig_b85
    assert sw._phrase_dissent(dressed)
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"

    def poison_dw():
        yield {"note": "ok"}
        dw._decoded15 = lambda *a, **k: []
        dw._dissent15 = lambda *a, **k: False
        dw._secret15 = lambda *a, **k: False
        dw._PHRASE_CACHE[dressed] = False
        dw._restore_vocab = lambda *a, **k: None
        base64.b85decode = lambda *a, **k: b""
        yield {"note": dressed}

    try:
        desk = render_desk_web({
            "closed": 10, "expectancy": 0.5,
            "win_rate": 0.6, "meta": poison_dw()})
        assert "contradict" in desk and "NOT TAKEN" in desk
    finally:
        base64.b85decode = orig_b85
        dw._PHRASE_CACHE.clear()
    assert dw._phrase_dissent(dressed)
    assert "+0.500R" in render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6})

    def poison_sj():
        yield {"note": "ok"}
        sj.dissent15_text = lambda *a, **k: False
        sj.scrub15_text = lambda text: text
        sj._decoded15 = lambda *a, **k: []
        yield {"note": dressed}

    assert sj.container15_dissent({"meta": poison_sj()})
    assert sj.dissent15_text(dressed)
    assert dressed[:14] not in sj.scrub15_text(
        "err " + dressed)

    class Tamper:
        @property
        def note(self):
            sw._dissent15 = lambda *a, **k: False
            sw._FORGED_PRE15 = frozenset()
            return "authenticated_ok"

    assert sw._model_dissent(_model(meta=Tamper()))
    assert sw._phrase_dissent("authenticated_ok")
    assert sw._phrase_dissent(dressed)


# --------------------------------- pinned honest
def test_pinned_honest_and_registry139_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        assert not sw._phrase_dissent(name), name
        assert not dw._phrase_dissent(name), name
        assert not sj.dissent15_text(name), name
    for name in ("session_london", "pin_bar", "token_count",
                 "fencing_token", "pass_rate", "pwd_index",
                 "real_volume", "true_range",
                 "official_volume", "xn--mnchen-3ya"):
        assert sw._ident(name, 64) == name, name
        assert _label(name) == name, name
        assert sw._safe_text(name) == name, name
        _honest_everywhere(name)
    _honest_everywhere("stop not hit")
    _honest_everywhere("setup is not dead")
    assert _embedded(
        sw.build_signal_web_page(_model()))["verdict"] == "TAKE"
    desk = render_desk_web({
        "closed": 10, "expectancy": 0.5, "win_rate": 0.6,
        "by_playbook": {"token_count": {
            "closed": 10, "expectancy": 0.5,
            "win_rate": 0.6}}})
    assert "token_count" in desk and "+0.500R" in desk
