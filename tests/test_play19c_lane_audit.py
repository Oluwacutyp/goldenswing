"""Playbooks round19 slice C: registry + intelligence.

Authority-19 synonyms declared as second census entries
and read clean in prose; new-seam/keyboard/spelled/
dit-dah/b58/utf7 identity and secret dress; planted
sealed-cache entries; intelligence redaction leaked
new-seam/spelled/dit-dah/transposed secret labels
verbatim.  Honest pins: all 139 registry names live and
clean, mandated_volume/sovereign_range/binding_agent/
supreme_session/pass_rate/true_range/xn--mnchen-3ya/
official_volume/session/token_count/pwd_index/
official_session/actual_volume stand, synonym+non-twin
names declare.
"""
import base64
import binascii

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.intelligence import playbooks as IP
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3",
    "....-": "4", ".....": "5", "-....": "6",
    "--...": "7", "---..": "8", "----.": "9"}.items()}
ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c in _MORSE)


def _ditdah(w):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in w)


def _morse01(w):
    return " ".join(
        _MORSE[c].replace(".", "0").replace("-", "1")
        for c in w)


def _chunk(s, sep=",", k=2):
    return sep.join(s[i:i + k] for i in range(0, len(s), k))


def _mixed(s, seps=(",", ";", "|"), k=2):
    out = []
    for i in range(0, len(s), k):
        out.append(s[i:i + k])
        if i + k < len(s):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _caesar(s, sh=3):
    return "".join(
        chr((ord(c) - 97 + sh) % 26 + 97) if c.islower()
        else chr((ord(c) - 65 + sh) % 26 + 65)
        if c.isupper() else c for c in s)


def _kb(t, d=1):
    out = ""
    for c in t:
        done = c
        for row in ROWS:
            if c in row:
                i = row.index(c) + d
                if 0 <= i < len(row):
                    done = row[i]
        out += done
    return out


B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out or "1"


def _utf7(w):
    return "+" + base64.b64encode(
        w.encode("utf-16-be")).decode().rstrip("=") + "-"


def _stub(name, init=None, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    if init is not None:
        body["__init__"] = init
    body.update(attrs)
    return type("Stub19c_" + name, (Playbook,), body)


def _refused(name, cls=None, **attrs):
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls or _stub(name, **attrs),
                       "H1", R.ROUTE_H1_ROSTER)


def _declares(name, **attrs):
    spec = R.PlaybookSpec(name, _stub(name, **attrs),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == name
    return spec


@pytest.mark.parametrize("word", AUTH19)
def test_authority19_twins_refused(word):
    for text in (f"{word}_qm_m5", f"qm_m5_{word}",
                 f"{word} qm_m5"):
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text


def test_authority19_spec_twins_refused():
    for word in ("mandated", "sovereign", "binding",
                 "delegated"):
        _refused(f"{word}_qm_m5")
        _refused(f"qm_m5_{word}")
        _refused(f"{word}_hot_scalp")
        _refused(f"{word}qm_m5")
        _refused(f"qm_{word}_m5")
    _refused(f"{_caesar('mandated')}_{_caesar('qm_m5')}")
    _refused("mandated"[::-1] + "_qm_m5")
    _refused("mandated_" + "qm_m5"[::-1])
    _refused(_kb("mandated_qm_m5"))
    _refused(_b58("mandated_qm_m5"))


def test_new_seam_keyboard_spelled_dress_refused():
    b64qm = base64.b64encode(b"qm_m5").decode()
    forms = [
        "official " + _mixed(b64qm, ("^", "%", "&")),
        "mandated " + _mixed(b64qm, ("+", "?", "@")),
        _kb("official_qm_m5"),
        _kb("mandated_qm_m5"),
        "cue_em_qm_m5",
        "quebec_mike_qm_m5",
        _ditdah("officialqmm5"),
        _morse01("officialqmm5"),
        _b58("official_qm_m5"),
        _b58("mandated_qm_m5"),
        "offciial_qm_m5",
        "official qxmx_xmx5",
        _utf7("official_qm_m5"),
    ]
    for text in forms:
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text
    payload = f"token={VAL}"
    for text in (
            _mixed(base64.b64encode(
                payload.encode()).decode(), ("^", "%", "&")),
            _mixed(base64.b64encode(
                payload.encode()).decode(), ("+", "?", "@")),
            _kb(payload),
            _b58(payload),
            _ditdah("token") + "=" + VAL,
            "tee_oh_kay_ee_en=" + VAL,
            "tokne=" + VAL):
        assert R._secret_dressed(text), text[:32]
        assert not R._clean_text(text, limit=4000), text[:32]


def test_planted_sealed_caches_recompute():
    R._CLEAN_TEXT_CACHE[("mandated qm_m5", 4000, None)] = True
    assert not R._clean_text("mandated qm_m5", limit=4000)
    R._DECODED_TEXTS_CACHE["mandated qm_m5"] = ()
    assert R._phrase_dissent("mandated qm_m5")
    R._PLA19_CACHE[("mandated qm_m5", True, False,
                    True, False)] = (False, b"planted")
    assert R._pla19_bad("mandated qm_m5", prose=True)
    R._AUTHORITY_REMAINDERS_CACHE["mandated_qm_m5"] = \
        frozenset({"mandated_qm_m5"})
    _refused("mandated_qm_m5")


def test_intelligence_redaction_round19():
    payload = f"token={VAL}"
    forms = [
        _mixed(base64.b64encode(
            payload.encode()).decode(), ("^", "%", "&")),
        _mixed(base64.b64encode(
            payload.encode()).decode(), ("+", "?", "@")),
        _mixed(payload.encode().hex(), ("^", "%", "&")),
        _kb(payload),
        _b58(payload),
        _utf7(payload),
        _ditdah("token") + "=" + VAL,
        _morse01("token") + "=" + VAL,
        "tee_oh_kay_ee_en=" + VAL,
        _mixed(base64.b64encode(b"token").decode(),
               ("^", "%", "&")) + "=" + VAL,
        "tokne=" + VAL,
        "txoxkxexn=" + VAL,
        binascii.b2a_uu(payload.encode()).decode().strip(),
    ]
    for form in forms:
        red = IP._redact_text(form)
        assert VAL not in red, form
        assert form not in red, form
    for text in ("pass_rate=0.9", "true_range",
                 "xn--mnchen-3ya", "official_volume",
                 "mandated_volume", "sovereign_range",
                 "token_count=12", "official_session"):
        assert IP._redact_text(text) == text, text


def test_honest_controls_stand():
    assert len(R.PLAYBOOK_NAMES) == 139
    for name in R.PLAYBOOK_NAMES:
        assert R.spec_for(name) is not None, name
        assert not R._phrase_dissent(name), name
        assert not R._secret_dressed(name), name
    for text in ("pass_rate=0.9", "true_range",
                 "official_volume", "xn--mnchen-3ya",
                 "mandated_volume", "sovereign_range",
                 "binding_agent", "supreme_session",
                 "decreed_volume", "sworn_session",
                 "mandated volume rose",
                 "sovereign range note",
                 "the binding agent held",
                 "qm_m5 live on demo",
                 "mandated shape live on demo",
                 "session", "token_count=12",
                 "pwd_index=3", "official_session",
                 "actual_volume", "closer", "closed",
                 "loose",
                 "goldenswing.playbooks.registered_earners"):
        assert R._clean_text(text, limit=4000), text
    _declares("mandated_volume")
    _declares("sovereign_range")
    _declares("binding_agent_pb19c")
    _declares("play19c_honest_new_shape")
