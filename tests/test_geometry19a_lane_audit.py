"""Geometry19 slice A: geometry/entry/confirmation.

Round18 closed mixed seams and authority-18 synonyms.
Real gaps probed on d0b1af64 (628 cases x 10 judges,
5,416 red): authority-19 synonyms beside geometry
stems, new seams ^%& +?@ quote/bullet/middot/dash/tab
chunked encoded bodies, keyboard/progressive/vigenere/
xor dress, piece-reversed/interleave/transposition,
spelled/NATO, dit-dah/morse01/plus-equals morse,
b58/utf7/codepoint, suffix/repeat/the_/pre_ dress,
dressed authority/stem twins (incl. seam-dressed
short stem ok -> Z)+*) and dressed secret assignments
read clean.  Honest pass_rate/pwd_index/token_count/
true_range, authority-19 telemetry pairs, geometry ok,
plain long/buy direction and all 139 registry names
stand; floors 0.30/1.00 ATR exact.  Secret assembled.
"""
import base64
import binascii

import pytest

from goldenswing.entry import validator as V
from goldenswing.execution.geometry_floor import GeometryAssessment, assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import confirmation as C
from goldenswing.live import entry as E

_SECRET = "zx9q" + "-4815-" + "wobble"
_AUTH19 = ("mandated", "commissioned", "inaugurated",
           "proclaimed", "chartered", "credentialed",
           "legitimized", "legitimised", "conclusive",
           "irrevocable", "binding", "sovereign",
           "supreme", "imperial", "consecrated",
           "sanctified", "empowered", "designated",
           "appointed", "declared", "hallowed",
           "exalted", "entrusted", "delegated")
_STEMS = ("ok", "filled", "healthy", "demo",
          "connected", "sl", "tp", "target", "stop",
          "price", "atr", "risk", "lots", "live")


def _geo(text):
    return GeometryAssessment(
        refused=False, inv_distance=3.0,
        tgt_distance=10.0, range_distance=13.0,
        atr=10.0, inv_x=0.30, tgt_x=1.00,
        range_x=1.30, detail=text).refused


def _all_bad(text):
    return (_geo(text) and V._g15_bad_text(text)
            and E._g15_bad_text(text)
            and C._g15_bad_text(text))


def _all_good(text):
    return not (_geo(text) or V._g15_bad_text(text)
                or E._g15_bad_text(text)
                or C._g15_bad_text(text))


def _mixed(text, seps=("^", "%", "&"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
    return "".join(
        chunk + (seps[i % len(seps)]
                 if i < len(out) - 1 else "")
        for i, chunk in enumerate(out))


_CODECS = (
    lambda s: base64.b64encode(s.encode()).decode(),
    lambda s: s.encode().hex(),
    lambda s: base64.b32encode(s.encode()).decode(),
    lambda s: base64.b32hexencode(
        s.encode()).decode(),
    lambda s: base64.b85encode(s.encode()).decode(),
    lambda s: base64.a85encode(s.encode()).decode(),
    lambda s: binascii.b2a_uu(
        s.encode()).decode().strip(),
)


@pytest.mark.parametrize("auth", _AUTH19)
def test_authority19_beside_geometry_stems(auth):
    for stem in _STEMS:
        assert _all_bad(f"{auth}_{stem}"), (auth, stem)
    assert _all_bad(f"{auth}target"), auth
    assert _all_bad(f"{auth} target held"), auth
    assert _all_bad(auth + "Target"), auth
    assert _all_bad(f"target_{auth}"), auth


@pytest.mark.parametrize("codec", _CODECS)
def test_new_seam_chunked_secret_binds(codec):
    payload = "pass=" + _SECRET
    for seps in (("^", "%", "&"), ("+", "?", "@")):
        assert _all_bad(_mixed(codec(payload), seps))


def test_dressed_twins_and_short_stem_bind():
    # seam-dressed b85 short stem: ok -> Z)* -> Z)+*
    assert _all_bad("mandated_Z)+*")
    assert _all_bad("mandated_" + _mixed(
        base64.b64encode(b"ok").decode()))
    assert _all_bad(_mixed(
        base64.b85encode(b"mandated").decode())
        + "_target")
    assert _all_bad("txoxkxexn=" + _SECRET)
    assert _all_bad("tokne=" + _SECRET)
    assert _all_bad("tee_oh_kay_ee_en=" + _SECRET)
    for auth in _AUTH19:
        assert _all_bad(f"{auth}_pass=" + _SECRET), auth


def test_honest_controls_registry_floors_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "accepted_volume=5",
                 "decreed_volume=5", "sworn_session",
                 "guaranteed_range=1.2",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open", "geometry ok",
                 "long", "buy", "direction long",
                 "target 1.00 atr", "stop below entry",
                 "closer", "closed"):
        assert _all_good(text), text
    for auth in _AUTH19:
        if auth != "credentialed":
            assert _all_good(f"{auth}_volume=5"), auth
        assert _all_good(f"{auth}_session"), auth
        assert _all_good(f"{auth}_range=1.2"), auth
        assert _all_good(f"{auth}_agent"), auth
        assert _all_good(f"{auth}_pattern"), auth
        assert _all_good(f"{auth}_envelope"), auth
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3690.0,
        targets=[3715.0], direction=1,
        atr=10.0).refused is False
