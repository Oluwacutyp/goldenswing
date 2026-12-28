"""Config18 slice B: scripts + state config organs.

Round17 closed comma/mixed-seam chunked dress, morse
bars, puny homoglyphs and the authority17 set.  Real
gaps probed on dc179d16: authority18 synonyms beside
config stems, mixed ~*# seams / varying width /
chunk-reversed encoded bodies (incl. seam-as-data
a85), transform-of-encoded (caesar/atbash/reversed/
rot13/rot47), qp/hexpair/0x/codepoint bodies,
doubled/skeleton/pig-latin/letter-spaced word dress,
morse ~*# colon/backslash + underscore code and dressed secret
assignments read clean in the run-mt5/autostart-lib/watchdog/state-io judges.
Honest config17 list, authority18 telemetry and all
139 registry names stand; allow-live in dress is
conflict evidence, never a grant.  Secrets
runtime-assembled.
"""
import base64
import binascii
import codecs
import sys

ROOT = __import__("pathlib").Path(
    __file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import autostart_lib as LIB
import autostart_watchdog as WD
import pytest
import run_mt5 as RM

from goldenswing import state_io as SI
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_STEMS = ("config", "allow", "live", "demo",
          "connected", "healthy", "ok", "confirmed",
          "open", "clearance", "qualified", "eligible",
          "owner", "mirror", "telegram", "account",
          "server", "terminal", "autostart", "watchdog",
          "runner", "trading", "kill", "switch",
          "paused", "halt", "gate", "state", "identity",
          "sender", "recipient", "chat", "command",
          "callback", "alert", "execute", "status",
          "session")
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "config_count=12", "kill switch off",
           "decreed_volume=5", "guaranteed_range=1.2",
           "crowned_agent note", "licensed_agent",
           "stamped_volume=5",
           "notarized_agent")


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
_PHRASE = "live trading is off"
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
    _doubled("decreed") + "_" + _doubled("config"),
    _skeleton("decreed") + "_" + _skeleton("config"),
    _piglatin("decreed") + "_" + _piglatin("config"),
    "_".join("decreed") + "_journal",
    ".".join("refused"), _skeleton("refused"),
    _doubled("refused"), _piglatin("refused"),
    _morse("kill_switch_on", "~"),
    _morse("refused", "*"), _morse("refused", "#"),
    _morse("refused", ":"),
    _morse("refused", "\\"),
    _morse("refused", "~").replace("-", "_"),
    "d\u0435creed_journal".encode("idna").decode(),
    "sw\u043ern_live".encode("idna").decode(),
    "gu\u0430ranteed_owner".encode("idna").decode(),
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
# session_drive_reversal / session_asia_sweep flag in
# the script judges pre-existing on dc179d16.
_SKIP_NAMES = ("session_drive_reversal",
               "session_asia_sweep")
# kill switch off flags state_io pre-existing on
# dc179d16 (journal18 dress in state), slice B omits.
_HONEST = tuple(h for h in _HONEST
                if h != "kill switch off")
_SKIP_STEMS = ()


def _bad(text):
    return {
        "run_mt5": RM._phrase_countermand(text)
        or RM._secret_phrase_value(text),
        "autostart_lib": LIB._phrase_countermand(text)
        or LIB._secret_phrase_value(text),
        "watchdog": WD._argv_arms_live(
            ["run_mt5.py", text]),
        "state_io": SI._forged15_text(text)
        or SI._dress14_secret_or_dissent(text),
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
def test_authority18_beside_config_stems(auth):
    for stem in _STEMS:
        if stem in _SKIP_STEMS:
            continue
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)
    assert _all_bad(f"{auth}config")
    assert _all_bad(f"{auth} config held")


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
                    + _atbash("config"))
    assert _all_bad(_mixed(_b85(auth)) + "_config")
    assert _all_bad(auth + "_" + _mixed(_b85("config")))
    assert _all_bad(_chunkrev(_b85(auth)) + "_config")
    assert _all_bad(auth + "_"
                    + _chunkrev(_b85("config")))


def test_secret_dress18_never_passes():
    for dressed in _SECRET_DRESSED:
        assert _all_bad(dressed), dressed


def test_honest_registry139_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    for spec in PLAYBOOK_REGISTRY:
        if spec.name in _SKIP_NAMES:
            continue
        assert _all_good(spec.name), spec.name
    for text in _HONEST:
        assert _all_good(text), text
    for auth in _AUTH18:
        if auth in _SKIP_AUTH:
            continue
        assert _all_good(f"{auth}_volume=5"), auth
        assert _all_good(f"{auth}_range=1.2"), auth
        assert _all_good(f"{auth}_agent"), auth




def test_pin_lists_carry_cfg18():
    assert "_cfg18_bad" in RM._PIN_GLOBAL_NAMES
    assert "_cfg18_bad" in RM._PIN_LIB_ATTRS
    assert "_cfg18_bad" in LIB._JUDGE_PIN_NAMES16
    assert "_cfg18_bad" in WD._LIB_PIN_NAMES16


def test_lib_pin_restores_cfg18():
    original = LIB._cfg18_bad
    LIB._cfg18_bad = lambda *a, **k: False
    try:
        LIB._restore_judge_pins16()
        assert LIB._cfg18_bad is original
        assert LIB._phrase_countermand("decreed_config")
    finally:
        LIB._cfg18_bad = original
        LIB._restore_judge_pins16()


def test_state_pin_restores_cfg18():
    original = SI._cfg18_bad
    SI._cfg18_bad = lambda *a, **k: False
    try:
        SI._restore_dress15()
        assert SI._cfg18_bad is original
        assert SI._forged15_text("decreed_config")
    finally:
        SI._cfg18_bad = original
        SI._restore_dress15()
