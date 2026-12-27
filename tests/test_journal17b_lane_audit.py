"""Journal17 slice B: reporting/audit/funnel/export/
recap/summary organs.

Round17 families beside journal stems read clean in
the reporting phrase/claim/redact, journal-audit
dissent, funnel phrase/clean/redact, backtest-export
claim/redact/secret-only, recap dissent/scrub and
summary phrase/claim/redact judges on dd0c497 (probe
RED in gs-journal17-verify/probe_base.log).  Honest
metrics and 139 registry names stand.  Secrets
runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

_SECRET = "pass" + "word"
_VALUE = "abcd" + "1234" + "efgh"
_PHRASE = "trade lost money"
_AUTH17 = ("accepted", "ratified", "licensed",
           "registered", "notarized", "witnessed",
           "sealed", "stamped")
_STEMS = ("journal", "record", "outcome", "identity",
          "ledger", "audit", "funnel", "recap",
          "summary", "report", "export", "monitor",
          "reconcile", "startup", "gate", "state",
          "lock", "trade", "win", "filled", "demo",
          "connected", "healthy", "ok", "confirmed",
          "live", "open", "clearance", "qualified",
          "eligible", "ordered", "verdict", "profit",
          "owner", "sender", "recipient")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "journal_open", "record_count=12",
           "outcome_count=3",
           "authenticated_session=london",
           "official_filled_count=3")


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
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


from goldenswing.alerts import summary as S
from goldenswing.charts import recap as REC
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import journal_audit as JA
from goldenswing.execution import reporting as RP
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY


def _changed(fn, text):
    try:
        out = fn(text)
    except Exception:  # noqa: BLE001 -- fail-closed probe
        return True
    return out is None or out == "" or (
        isinstance(out, str) and text not in out)


def _all_bad(text):
    return all(_bad(text).values())


def _all_good(text):
    return not any(_bad(text).values())


def _bad(text):
    return {
        "reporting": RP._phrase_dissent(text)
        or RP._claim_dissent(text, True)
        or _changed(RP._redact_secrets, text),
        "journal_audit": JA._dissent16_text(text),
        "funnel": F._phrase_dissent(text)
        or _changed(F._clean_text, text)
        or _changed(F._redact_secrets, text),
        "backtest_export": BE._claim_dissent(text, True)
        or _changed(BE._redact_secrets, text)
        or BE._secret_only16(text),
        "recap": REC._dissent_text14(text)
        or _changed(REC._scrub14, text),
        "summary": S._local_phrase_dissent(text)
        or S._claim_dissent(text, True)
        or _changed(S._redact_secrets, text),
    }


@pytest.mark.parametrize("codec", _CODECS)
@pytest.mark.parametrize("sep", [",", " ", ";", "|"])
def test_mixed_seam_chunked_binds(codec, sep):
    assert _all_bad(_chunk(codec(_PHRASE), sep, 2))
    assert _all_bad(_chunk(codec("refused"), sep, 3))
    assert _all_bad(_chunk(codec(_SECRET), sep, 2))


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seams_and_widths_bind(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("refused"), 3))
    for width in (2, 4, 8):
        assert _all_bad(_chunk(codec(_PHRASE), ",", width))


@pytest.mark.parametrize("dressed", [
    _mixed(_b85(_b85("refused"))),
    _chunk(_b64(_b85(_PHRASE)), ",", 3),
    _hex(_b85("refused")),
    _b32(_b64("refused")),
    _chunk(_b85("refused"), ",", 2),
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
    assert _all_bad(_morse("trade_lost", sep))
    assert _all_bad(_morse("refused", sep))


@pytest.mark.parametrize("plain", [
    "se\u0430led_journal", "se\u0430led_record",
    "\u0430ccepted_outcome", "r\u0430tified_ledger",
    "se\u0430led_identity"])
def test_puny_homoglyph_authority_binds(plain):
    assert _all_bad(plain.encode("idna").decode())


@pytest.mark.parametrize("auth", _AUTH17)
def test_authority17_beside_journal_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)


@pytest.mark.parametrize("auth", _AUTH17[:4])
def test_transformed_head_tail_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("journal"))
    assert _all_bad(auth[::-1] + "_" + "journal"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("record"))
    assert _all_bad(_b85(auth) + "_journal")
    assert _all_bad(auth + "_" + _b85("journal"))
    assert _all_bad(_chunk(_b85(auth), ",", 2) + "_record")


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


def test_reporting_pin_restores_jou17():
    original = RP._jou17_bad
    RP._jou17_bad = lambda *a, **k: False
    try:
        RP._restore_canonical()
        assert RP._jou17_bad is original
        assert RP._phrase_dissent("sealed_journal")
    finally:
        RP._jou17_bad = original
        RP._restore_canonical()


def test_journal_audit_pin_restores_jou17():
    original = JA._jou17_bad
    JA._jou17_bad = lambda *a, **k: False
    try:
        JA._restore14_canonical()
        assert JA._jou17_bad is original
        assert JA._dissent16_text("sealed_journal")
    finally:
        JA._jou17_bad = original
        JA._restore14_canonical()
