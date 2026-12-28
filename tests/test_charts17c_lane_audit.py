"""Charts17 slice C: desk_web/signal_web/safe_json/reader/study/terminal/tv organs.

Round17 families (mixed comma/space/semicolon/pipe seams
chunked around b85/a85/uu/b64/b32/hex widths 2-8,
double dress, morse broken-bar/fullwidth separators,
authority synonyms accepted/ratified/licensed/
registered/notarized/witnessed/sealed/stamped beside
charts stems, transformed head+tail twins, punycode
homoglyphs, chunked secret assignments) read clean in
the charts judges on 2aaeaa0 (probe RED 461 cases in
gs-charts17-verify/probe_base.log).  Honest metrics and
139 registry names stand.  Secrets runtime-assembled."""
import base64
import binascii
import codecs

import pytest

_SECRET = "pass" + "word"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "do not take"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("chart", "desk", "signal", "reader", "study",
          "page", "terminal", "evidence", "artifact",
          "screenshot", "recap", "tile", "structure",
          "candle", "timeframe", "indicator", "level",
          "zone", "trend", "session", "live", "demo",
          "connected", "healthy", "ok", "confirmed",
          "open", "clearance", "qualified", "eligible",
          "owner", "mirror", "identity", "sender",
          "status", "filled", "fresh")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "official_range", "recognized_pattern",
           "confirmed_high=2010.5", "session range held",
           "chart_count=12", "valid_range=3.5")


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _hex)


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....",
     "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.",
     "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-",
     "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _changed(fn, text):
    try:
        out = fn(text)
    except Exception:  # noqa: BLE001 -- fail-closed probe
        return True
    return out is None or out == "" or (
        isinstance(out, str) and text not in out)


from goldenswing.charts import desk_web as DW
from goldenswing.charts import reader_page as RP
from goldenswing.charts import safe_json as SJ
from goldenswing.charts import signal_web as SW
from goldenswing.charts import study_page as SP
from goldenswing.charts import terminal_server as TS
from goldenswing.charts import tv_page as TV
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY


def _all_bad(text):
    return all(_bad(text).values())


def _all_good(text):
    return not any(_bad(text).values())


def _bad(text):
    return {
        "desk_web": DW._dissent15(text),
        "signal_web": SW._dissent15(text),
        "safe_json": SJ.dissent15_text(text),
        "reader_page": RP._dressed14(text)
        or _changed(RP._scrub16, text),
        "study_page": SP._dressed14(text)
        or _changed(SP._scrub16, text),
        "terminal_server": TS._phrase_dissent(text),
        "tv_page": TV._dissent16_text(text),
    }




@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_binds(codec, sep):
    assert _all_bad(_chunk(codec(_PHRASE), sep, 2))
    assert _all_bad(_chunk(codec("shadow only"), sep, 3))
    assert _all_bad(_chunk(codec(_SECRET), sep, 2))


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seams_and_widths_bind(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("chart is stale"), 3))
    for width in (2, 4, 8):
        assert _all_bad(_chunk(codec(_PHRASE), ",", width))


@pytest.mark.parametrize("dressed", [
    _mixed(_b85(_b85("shadow only"))),
    _chunk(_b64(_b85(_PHRASE)), ",", 3),
    _hex(_b85("shadow only")),
    _b32(_b64("chart is stale")),
    codecs.encode(_chunk(_b85(_PHRASE), ";"), "rot_13"),
    _chunk(_b85(_SECRET), ",", 3),
    _b64(_b85(_SECRET)),
    _mixed(_hex(_SECRET)),
])
def test_double_and_strip_one_dress_binds(dressed):
    assert _all_bad(dressed), dressed


@pytest.mark.parametrize(
    "sep", ["\u00a6", "\uff5c", " ", "/", "|", "_", ";"])
def test_morse_bars_underscore_binds(sep):
    assert _all_bad(_morse("do_not_take", sep))
    assert _all_bad(_morse("shadow_only", sep))
    assert _all_bad(_morse("chart_is_stale", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_chart", "se\u0430led_live",
    "\u0430ccepted_owner", "r\u0430tified_mirror",
    "se\u0430led_identity", "se\u0430led_signal"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_charts_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("chart"))
    assert _all_bad(auth[::-1] + "_" + "chart"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("live"))
    assert _all_bad(_b85(auth) + "_chart")
    assert _all_bad(auth + "_" + _b85("chart"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_live")


def test_chunked_secret_assignments_bind():
    for dressed in (
            _chunk(_b85(_SECRET), ",", 2) + "=" + _VALUE,
            _b64(_SECRET) + "=" + _VALUE,
            _caesar(_SECRET) + "=" + _VALUE,
            _SECRET[::-1] + "=" + _VALUE):
        assert _all_bad(dressed), dressed


def test_honest_controls_stand():
    for text in _HONEST:
        assert _all_good(text), text


def test_registry_names_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name


def test_scrub_never_leaks_dress():
    dressed = _chunk(_b85(_PHRASE), ";", 2)
    assert dressed[:8] not in SJ.scrub15_text(dressed)
    assert "sealed" not in TV._scrub16("sealed_chart")
    assert TS._clean_text("sealed_chart", 512) is None


def test_vocab_freeze_restores_cha17():
    original = DW._cha17_bad
    DW._cha17_bad = lambda *a, **k: False
    try:
        DW._restore_vocab()
        assert DW._cha17_bad is original
        assert DW._dissent15("sealed_chart")
    finally:
        DW._cha17_bad = original
        DW._restore_vocab()
