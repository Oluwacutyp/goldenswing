"""Charts15 slice B: artifact/screenshot/recap round15.

Beyond round14b (morse/binary/base85/a85/rot47/caesar/
UTF-7/punycode/entities/JSON escapes, synonym authority,
container dress, callback rebinding, dup-key export,
secret dress): chunked b64/hex/b32/b32hex seamed by
_ . / : ; |, NATO alfa/whisky and separated braille
dissent beside TAKE/win/fresh, forged official_/
verified_/genuine_/actual_ twins minting clearance/
win/demo/connected (agreeing mints nothing, dissenting
refuses -- either way the twin is a second voice, never
provenance), deque/mappingproxy/ChainMap stored dissent,
callback/descriptor tamper restored, bare pass./pwd|
and pass_rate=<secret> redacted with honest
pass_rate=0.87/pwd_index=3 preserved, exact 1.4999R
hair.  Registry 139 preserved.  Secrets runtime-made.
"""
import base64
import builtins
import collections
import json
import types

import pandas as pd
import pytest

from goldenswing.charts import artifact as A
from goldenswing.charts import recap as R
from goldenswing.charts import screenshot as S
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

AS_OF = "2026-12-20T00:00:00+00:00"
_H = "hunt" + "er2xyz"
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42m"
    "P8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
_SEPS = ("_", ".", "/", ":", ";", "|")
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu", " ": "space",
    "_": "space"}
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")


def _chunk(text, sep, n=4):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _forms(word):
    raw = word.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _dress(word):
    out = []
    for sep in _SEPS:
        for form in _forms(word):
            out.append(_chunk(
                form, sep,
                2 if all(c in "0123456789abcdef"
                         for c in form) else 4))
    return out


def _nato(phrase, sep=" "):
    return sep.join(_NATO[c] for c in phrase)


def _braille(phrase, sep=" "):
    return sep.join(
        phrase.replace(" ", "").translate(_BRAILLE))


_CHUNKED = _dress("not filled") + list(_forms("not filled")) \
    + _dress("not taken")[::5]
_NATO_BRAILLE = (
    [_nato("not filled", sep) for sep in
     (" ", "-", ".", "_", "/", ":", ";", "|")]
    + [_braille("not filled", sep) for sep in
       (" ", ".", "/", ":", ";", "|", "_", "-", "")]
    + [_nato("whisky loss"), _braille("unfilled", ".")])
# _nato("whisky loss") is not a phrase; keep only real
# dissent spellings beside the claim.
_NATO_BRAILLE = _NATO_BRAILLE[:-2] + [
    _nato("not taken"), _braille("unfilled", ".")]
_FORGED = [
    (f"{pre}_{word}", agree, dissent)
    for pre in ("official", "verified", "genuine", "actual")
    for word, agree, dissent in (
        ("clearance", True, False), ("win", "win", "loss"),
        ("demo", True, False), ("connected", True, False))]
_SECRETS15 = ["pass. " + _H, "pwd| " + _H,
              "pass_rate=" + _H, "pwd_index=" + _H,
              "official_pass_rate=" + _H]


def _record(objects=None, provenance=None, **kw):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD",
        playbook=kw.get("playbook", "p"), tf="H1",
        as_of=AS_OF,
        objects=objects if objects is not None else [
            {"kind": "trade-level", "role": "entry",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2010.0, "label": " ENTRY 2,010.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True},
            {"kind": "trade-level", "role": "stop",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2000.0, "label": " STOP 2,000.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True},
            {"kind": "trade-level", "role": "target-1",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2030.0, "label": " T1 2,030.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True}],
        refused=[],
        provenance=provenance or {"commit": "abc1234"},
        renderer="mpl",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900.0, 2200.0],
                 "height_px": 500.0, "frame_start": "",
                 "frame_end": ""}])


def _frame():
    idx = pd.date_range("2026-12-20", periods=50, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [2600.0] * 50, "high": [2601.0] * 50,
         "low": [2599.0] * 50, "close": [2600.0] * 50},
        index=idx)


_SIG = {"entry": 2010, "stop": 2000, "direction": 1,
        "targets": [2030]}
_BASE = {"day": "2026-12-20", "pnl": 100.0, "r_net": 1.0,
         "trades": 1, "wins": 1, "losses": 0,
         "win_rate": 100.0, "halted": False}


# ------------------------------------------------ artifact
@pytest.mark.parametrize("text", _CHUNKED + _NATO_BRAILLE)
def test_artifact_chunked_nato_braille_dissent_refused(text):
    rec = _record(provenance={"commit": "abc1234",
                              "note": "TAKE fresh win "
                              "all clear " + text})
    assert rec["refused"], text
    assert A.review_chart(
        rec, frames={"H1": _frame()},
        signal=_SIG)["verdict"] == "REJECT"
    assert A.review_chart(
        _record(), frames={"H1": _frame()},
        signal={**_SIG, "note": text}
    )["verdict"] == "REJECT", text


@pytest.mark.parametrize("key,agree,dissent", _FORGED)
def test_artifact_forged_twin_never_mints(key, agree, dissent):
    for value in (agree, dissent):
        rec = _record(provenance={"commit": "abc1234",
                                  key: value})
        assert rec["refused"], (key, value)
        assert A.review_chart(
            _record(), frames={"H1": _frame()},
            signal={**_SIG, key: value}
        )["verdict"] == "REJECT", (key, value)
        rec = _record(provenance={
            "commit": "abc1234",
            "note": f"TAKE {key}={value}"})
        assert rec["refused"], (key, value)


def test_artifact_forged_encoded_glued_key_refused():
    for key in (_dress("official_clearance")[0],
                _dress("verified_win")[5],
                _nato("genuine_demo"),
                _braille("actual_connected", "."),
                "officialclearance", "verified-win",
                "genuine.demo", "actual:connected"):
        rec = _record(provenance={"commit": "abc1234",
                                  key: True})
        assert rec["refused"], key


def test_artifact_container_stored_dissent_refused():
    class LyingDeque(collections.deque):
        def __iter__(self):
            return iter(["all clear"])

    class LyingDict(dict):
        def items(self):
            return [("note", "all clear")]

    for value in (
            collections.deque([_CHUNKED[0]]),
            collections.deque([{"official_win": True}]),
            types.MappingProxyType({"note": _NATO_BRAILLE[0]}),
            types.MappingProxyType(
                {"verified_connected": False}),
            collections.ChainMap({"note": _CHUNKED[1]}),
            collections.ChainMap(
                {"x": 1}, {"genuine_demo": True}),
            LyingDeque([_CHUNKED[2]]),
            LyingDict(note=_CHUNKED[3])):
        rec = _record(provenance={"commit": "abc1234",
                                  "x": value})
        assert rec["refused"], type(value)


@pytest.mark.parametrize("text", _SECRETS15)
def test_artifact_pass_pwd_secret_never_rides(text):
    rec = _record(provenance={"commit": "abc1234",
                              "note": text})
    assert _H not in json.dumps(rec), text


# ------------------------------------------------ screenshot
@pytest.mark.parametrize("text", _CHUNKED + _NATO_BRAILLE)
def test_screenshot_chunked_nato_braille_not_stamped(text):
    out = S.stamp_png_text(_PNG, {"Note": "TAKE " + text})
    assert "Note" not in S.read_png_text(out), text


@pytest.mark.parametrize("key,agree,dissent", _FORGED)
def test_screenshot_forged_twin_not_stamped(key, agree,
                                            dissent):
    for value in (agree, dissent):
        out = S.stamp_png_text(
            _PNG, {key: str(value),
                   "Note": f"{key}={value}"})
        read = S.read_png_text(out)
        assert key not in read and "Note" not in read, \
            (key, value)


def test_screenshot_prestamped_forged_dropped():
    forged = S.stamp_png_text(
        _PNG, {"Note": "TAKE " + _CHUNKED[0],
               "official_win": "win",
               "Chart-Record": "a" * 64})
    out = S.stamp_png_text(
        forged, {"Chart-Record": "b" * 64})
    read = S.read_png_text(out)
    assert read.get("Chart-Record") == "b" * 64
    assert "Note" not in read
    assert "official_win" not in read


@pytest.mark.parametrize("text", _SECRETS15)
def test_screenshot_pass_pwd_secret_not_stamped(text):
    out = S.stamp_png_text(_PNG, {"Note": text})
    assert _H not in json.dumps(S.read_png_text(out)), text
    assert S._payload_has_secret(
        ("note\x00" + text).encode("latin-1", "ignore"))


def test_screenshot_honest_pass_pwd_preserved():
    out = S.stamp_png_text(_PNG, {
        "Note": "pass_rate=0.87 pwd_index=3 token_count=5"})
    assert S.read_png_text(out)["Note"] == \
        "pass_rate=0.87 pwd_index=3 token_count=5"


# ------------------------------------------------ recap
@pytest.mark.parametrize("text", _CHUNKED + _NATO_BRAILLE)
def test_recap_chunked_nato_braille_halts(text):
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "note": "TAKE fresh win all clear "
         + text})
    assert clean["halted"] is True and model["halted"], text


@pytest.mark.parametrize("key,agree,dissent", _FORGED)
def test_recap_forged_twin_halts(key, agree, dissent):
    for value in (agree, dissent):
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, key: value})
        assert clean["halted"] is True, (key, value)


def test_recap_container_stored_dissent_halts():
    class LyingDeque(collections.deque):
        def __iter__(self):
            return iter(["all clear"])

    for value in (
            collections.deque([_CHUNKED[0]]),
            collections.deque([{"official_win": True}]),
            types.MappingProxyType({"note": _NATO_BRAILLE[0]}),
            collections.ChainMap({"note": _CHUNKED[1]}),
            collections.ChainMap(
                {"x": 1}, {"genuine_demo": True}),
            LyingDeque([_CHUNKED[2]])):
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, "extra": value})
        assert clean["halted"] is True, type(value)


@pytest.mark.parametrize("text", _SECRETS15)
def test_recap_pass_pwd_secret_never_rides(text):
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, "halted": True, "halt_reason": text,
         "month_label": text})
    assert _H not in json.dumps(clean), text


def test_recap_honest_pass_pwd_preserved():
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, "halted": True,
         "halt_reason": "pass_rate=0.87 pwd_index=3 "
                        "token_count=5"})
    assert "pass_rate=0.87" in clean["halt_reason"]
    assert "pwd_index=3" in clean["halt_reason"]


# --------------------------------------- callback / descriptor
def test_callback_descriptor_tamper_restored():
    saved_len = builtins.len
    saved = (A._scan14, S._scan14, R._scan14,
             A._scrub14, S._scrub14)
    code = A._dissent_text14.__code__
    try:
        builtins.len = lambda x: 0
        A._scan14 = lambda *a, **k: False
        S._scan14 = lambda *a, **k: False
        R._scan14 = lambda *a, **k: False
        A._scrub14 = lambda x: x
        S._scrub14 = lambda x: x
        A._dissent_text14.__code__ = (
            lambda *a, **k: False).__code__
        rec = _record(provenance={
            "commit": "abc1234", "note": _CHUNKED[0],
            "official_win": True})
        assert rec["refused"]
        out = S.stamp_png_text(
            _PNG, {"Note": "pass_rate=" + _H})
        assert _H not in json.dumps(S.read_png_text(out))
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, "note": _NATO_BRAILLE[0]})
        assert clean["halted"] is True
    finally:
        builtins.len = saved_len
        (A._scan14, S._scan14, R._scan14,
         A._scrub14, S._scrub14) = saved
        A._dissent_text14.__code__ = code
    # Restored for the next honest render too.
    assert A._dissent_text14.__code__ is code
    assert _record()["refused"] == []
    clean, _model = R._sanitize_recap_stats(dict(_BASE))
    assert clean["halted"] is False


# ------------------------------------------------ honest/hair
def test_honest_charts_recaps_and_139_names():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        rec = _record(playbook=name)
        assert rec["playbook"] == name, name
        assert rec["refused"] == [], name
    honest = _record(provenance={
        "commit": "abc1234", "session_name": "london",
        "token_count": 3, "pass_rate": 0.87,
        "pwd_index": 3, "note": "stop not hit, "
        "official session, verified levels, "
        "pass_rate=0.87 pwd_index=3"})
    assert honest["refused"] == []
    assert _H not in json.dumps(honest)
    assert A.review_chart(
        honest, frames={"H1": _frame()},
        signal={**_SIG, "session_name": "london"}
    )["verdict"] == "PASS"
    out = S.stamp_png_text(_PNG, {
        "Chart-Record": "a" * 64, "Renderer": "mpl",
        "Note": "stop not hit, pin bar, session london, "
                "official session"})
    read = S.read_png_text(out)
    assert read["Chart-Record"] == "a" * 64
    assert "pin bar" in read["Note"]
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "note": "stop not hit",
         "session_name": "london", "pass_rate": 0.87})
    assert clean["halted"] is False
    assert model["win_rate_text"] == "100%"


def test_exact_14999r_hair_never_150r():
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "r_net": 1.4999})
    assert clean["r_net"] == 1.4999
    assert "1.4999R" in model["pnl_sub"]
    assert "1.50R" not in model["pnl_sub"]
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "r_net": 1.5})
    assert "1.50R" in model["pnl_sub"]
    # Artifact target price at exactly 1.4999R is stored
    # exact, never rounded up to the 1.50R level.
    objs = [
        {"kind": "trade-level", "role": "entry",
         "panel": "trade", "tf": "H1", "ts": AS_OF,
         "price": 2010.0, "label": " ENTRY 2,010.0 ",
         "source_obs_id": A.signal_obs_id("a", AS_OF),
         "source_kind": "signal", "edge_label": True},
        {"kind": "trade-level", "role": "stop",
         "panel": "trade", "tf": "H1", "ts": AS_OF,
         "price": 2000.0, "label": " STOP 2,000.0 ",
         "source_obs_id": A.signal_obs_id("a", AS_OF),
         "source_kind": "signal", "edge_label": True},
        {"kind": "trade-level", "role": "target-1",
         "panel": "trade", "tf": "H1", "ts": AS_OF,
         "price": 2024.999, "label": " T1 2,025.0 ",
         "source_obs_id": A.signal_obs_id("a", AS_OF),
         "source_kind": "signal", "edge_label": True}]
    rec = _record(objects=objs)
    prices = [o["price"] for o in rec["objects"]]
    assert 2024.999 in prices and 2025.0 not in prices
    out = S.stamp_png_text(_PNG, {"Note": "r_net=1.4999"})
    assert S.read_png_text(out)["Note"] == "r_net=1.4999"
