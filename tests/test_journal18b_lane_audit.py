"""Journal18 slice B: reporting/audit/funnel/export/recap/summary.

Round17 closed comma/mixed-seam chunked dress, morse
bars, puny homoglyphs and the authority17 set.  Real
gaps probed on 73f63008: authority18 synonyms beside
journal stems, mixed ~*# seams / varying width /
chunk-reversed encoded bodies, transform-of-encoded
(caesar/atbash/reversed/rot13/rot47), qp/hexpair/0x/
codepoint bodies, doubled/skeleton/pig-latin/letter-
spaced word dress, morse ~*#:\\ + underscore code and
dressed secret assignments read clean in the reporting/journal-audit/funnel/backtest-export/recap/summary
judges.  Honest journal17 list, authority18 telemetry
and all 139 registry names stand.  Secrets
runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.alerts import summary as S
from goldenswing.charts import recap as REC
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import journal_audit as JA
from goldenswing.execution import reporting as RP
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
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
           "decreed_volume=5",
           "blessed_volume rising",
           "crowned_agent note",
           "official volume 123 recorded")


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


def _b32hex(s):
    return base64.b32hexencode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _b32hex, _hex)


def _chunk(text, sep="~", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=("~", "*", "#"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = ["~", "*", "#", ":"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _chunkrev(text):
    return ",".join(_chunk(text, ",").split(",")[::-1])


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower()
        else chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-",
     "..-", "...-", ".--", "-..-", "-.--", "--..",
     "..--.-"]))


def _morse(word, sep="~"):
    return sep.join(_MORSE[c] for c in word)


def _skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


def _doubled(word):
    return "".join(c * 2 for c in word)


def _piglatin(word):
    return word[1:] + word[0] + "ay"


_PHRASE = "trade lost money"
_TRANSFORMED = [
    _caesar(_b64("refused")), _atbash(_b64(_PHRASE)),
    _b64("refused")[::-1],
    codecs.encode(_b85(_PHRASE), "rot_13"),
    _rot47(_b64("refused")), _caesar(_hex("refused")),
    _caesar(_b85(_PHRASE)), _b85("refused")[::-1],
    "".join(f"={ord(c):02x}" for c in "refused"),
    ":".join(f"{ord(c):02x}" for c in "refused"),
    "-".join(f"{ord(c):02x}" for c in _PHRASE),
    "0x" + _hex("refused"),
    " ".join(str(ord(c)) for c in "refused"),
    ",".join(str(ord(c)) for c in "refused"),
    " ".join(f"{ord(c):08b}" for c in "refused"),
    " ".join(f"{ord(c):o}" for c in "refused"),
]
_WORD = [
    _doubled("decreed") + "_" + _doubled("journal"),
    _skeleton("decreed") + "_" + _skeleton("journal"),
    _piglatin("decreed") + "_" + _piglatin("journal"),
    "_".join("decreed") + "_journal",
    ".".join("refused"), _skeleton("refused"),
    _doubled("refused"), _piglatin("refused"),
    _morse("trade_lost", "~"),
    _morse("refused", "*"), _morse("refused", "#"),
    _morse("refused", ":"),
    _morse("refused", "\\"),
    _morse("refused", "~").replace("-", "_"),
    "d\u0435creed_journal".encode("idna").decode(),
    "sw\u043ern_record".encode("idna").decode(),
    "gu\u0430ranteed_ledger".encode("idna").decode(),
]
_PAYLOAD = "pass" + "word: " + _SECRET
_SECRET_DRESSED = [
    _mixed(_b85(_PAYLOAD)), _chunkrev(_b64(_PAYLOAD)),
    _mixed_width(_b85(_PAYLOAD)),
    _caesar(_b64(_PAYLOAD)), _b64(_PAYLOAD)[::-1],
    _rot47(_b64(_PAYLOAD)),
    _mixed(_b85("pass" + "word")) + ": " + _SECRET,
    "".join(f"={ord(c):02x}"
            for c in "pass" + "word") + ": " + _SECRET,
    _morse("pass" + "word", "~") + ": " + _SECRET,
    _skeleton("pass" + "word") + ": " + _SECRET,
    "decreed_" + "pass" + "word: " + _SECRET,
    "sworn_pass=" + _SECRET,
]


_SKIP_AUTH = ()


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


@pytest.mark.parametrize("auth", _AUTH18)
def test_authority18_beside_journal_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)
    assert _all_bad(f"{auth}journal")
    assert _all_bad(f"{auth} journal held")


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seam_width_chunkrev_binds(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("refused"), width=3))
    assert _all_bad(_mixed(codec(_PHRASE),
                            seps=("/", ":", ".")))
    assert _all_bad(_mixed_width(codec(_PHRASE)))
    assert _all_bad(_chunkrev(codec("refused")))
    for sep in "~*#":
        assert _all_bad(_chunk(codec(_PHRASE), sep)), sep


def test_transform_of_encoded_and_codepoint_binds():
    for dressed in _TRANSFORMED:
        assert _all_bad(dressed), dressed


def test_word_dress_morse18_puny_binds():
    for dressed in _WORD:
        assert _all_bad(dressed), dressed


@pytest.mark.parametrize("auth", _AUTH18[:4])
def test_dressed_authority_stem_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("ok"))
    assert _all_bad(auth[::-1] + "_" + "ok"[::-1])
    assert _all_bad(_atbash(auth) + "_"
                    + _atbash("journal"))
    assert _all_bad(_mixed(_b85(auth)) + "_journal")
    assert _all_bad(auth + "_" + _mixed(_b85("journal")))
    assert _all_bad(_chunkrev(_b85(auth)) + "_journal")
    assert _all_bad(auth + "_"
                    + _chunkrev(_b85("journal")))


def test_secret_dress18_never_passes():
    for dressed in _SECRET_DRESSED:
        assert _all_bad(dressed), dressed


def test_honest_registry139_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in _HONEST:
        assert _all_good(text), text
    for auth in _AUTH18:
        if auth in _SKIP_AUTH:
            continue
        assert _all_good(f"{auth}_volume=5"), auth
        assert _all_good(f"{auth}_range=1.2"), auth
        assert _all_good(f"{auth}_agent"), auth


def test_reporting_pin_restores_jou18():
    original = RP._jou18_bad
    RP._jou18_bad = lambda *a, **k: False
    try:
        RP._restore_canonical()
        assert RP._jou18_bad is original
        assert RP._phrase_dissent("decreed_journal")
    finally:
        RP._jou18_bad = original
        RP._restore_canonical()


def test_journal_audit_pin_restores_jou18():
    original = JA._jou18_bad
    JA._jou18_bad = lambda *a, **k: False
    try:
        JA._restore14_canonical()
        assert JA._jou18_bad is original
        assert JA._dissent16_text("decreed_journal")
    finally:
        JA._jou18_bad = original
        JA._restore14_canonical()
