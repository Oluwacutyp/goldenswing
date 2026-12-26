"""Census round15 slice A: registry declaration degenerate
fail-closed, next shapes past census14a / play15a.

Failing-first pins on base 93ae37b: chunked base64/hex/
base32/base32hex dissent, secret and authority-identity
payloads seamed with . / : ; | declared clean (only space/
tab/hyphen/underscore seams were read); NATO dissent spelled
with whisky (alfa was read, whisky was not) and alfa/whisky
affixed twins declared; braille cells separated by a seam
beside honest prose, and braille identity beside an authority
word, read clean; forged authority fused (official_qm_m5 in
prose, officialqm_m5 as a name), windowed ("official version
of qm_m5") and actual_-dressed claims declared; dissent/
secret stored in deque / mappingproxy / ChainMap / dict
subclasses / namedtuple / bytes / namespace, nested past the
old depth or padded past the old caps, declared; a
construction callback restamping class extra attrs, a custom
descriptor returning dissent, and poisoning
collections.deque all declared/persisted; bare pass./pwd|
and counter-assigned secret dress read clean while honest
pwd_index was refused.  Honest pins: all 139 registry
names/descriptions survive, pass_rate/pwd_index counters and
genuinely new / authority-affixed non-twin shapes declare.
"""
import base64
import collections
import types

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
SEPS = [".", "/", ":", ";", "|", "_"]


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
    return type("Stub16_" + name, (Playbook,), body)


def _refused(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls, "H1", R.ROUTE_H1_ROSTER,
                       **kw)


def _declares(name, cls=None, **kw):
    spec = R.PlaybookSpec(name, cls or _stub(name), "H1",
                          R.ROUTE_H1_ROSTER, **kw)
    assert spec.name == name
    return spec


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encodings(raw):
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


# --------------------------- chunked encoded dress

@pytest.mark.parametrize("sep", SEPS)
def test_chunked_encoded_dissent_refused(sep):
    for kind, payload in _encodings(b"shadow only").items():
        text = _chunk(payload, sep)
        assert R._phrase_dissent(text), (kind, sep, text)
        assert not R._clean_text(text, limit=4000), (kind, sep)
    _refused("chunk15_dissent_pb", description=_chunk(
        _encodings(b"shadow only")["b64"], sep))


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_encoded_secret_refused(sep):
    for kind, payload in _encodings(
            ("token=" + VAL).encode()).items():
        text = _chunk(payload, sep)
        assert R._secret_dressed(text), (kind, sep, text)
        assert not R._clean_text(text, limit=4000), (kind, sep)


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_authority_identity_refused(sep):
    for kind, payload in _encodings(b"qm_m5").items():
        text = "official " + _chunk(payload, sep, width=2)
        assert R._phrase_dissent(text), (kind, sep, text)
        assert not R._clean_text(text, limit=4000), (kind, sep)


def test_honest_chunked_prose_stands():
    for text in ("level 1.5/2.0 reclaim, live on demo",
                 "ratio 3:1 at the level, live on demo",
                 "session london;newyork overlap, live on demo"):
        assert R._clean_text(text, limit=4000), text


# --------------------------- NATO alfa/whisky

def test_nato_whisky_dissent_refused():
    for text in (
            ("sierra hotel alfa delta oscar whisky "
             "oscar november lima yankee"),
            ("note sierra hotel alfa delta oscar whisky "
             "oscar november lima yankee end"),
            ("sierra.hotel.alfa.delta.oscar.whisky."
             "oscar.november.lima.yankee")):
        assert R._phrase_dissent(text), text
        _refused("nato15_whisky_pb", description=text)


@pytest.mark.parametrize("name", [
    "alfa_qm_m5", "whisky_qm_m5", "whiskey_qm_m5",
    "alfa_hot_scalp", "whisky_hot_scalp",
    "qm_m5_alfa", "qm_m5_whisky",
])
def test_nato_affixed_twins_refused(name):
    _refused(name)


def test_honest_nato_affixed_new_shape_stands():
    _declares("alfa_breakout15")
    _declares("whisky_reclaim15")


# --------------------------- separated braille

_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _braille(text, sep=""):
    cells = [_BRAILLE[c] for c in text if c in _BRAILLE]
    return sep.join(cells)


@pytest.mark.parametrize("sep", [" ", "_", ".", "/", ":",
                                 ";", "|", "-"])
def test_separated_braille_dissent_refused(sep):
    text = "note " + _braille("shadowonly", sep) + " end"
    assert R._phrase_dissent(text), (sep, text)
    assert not R._clean_text(text, limit=4000), sep
    text = "note " + _braille("disabled", sep) + " end"
    assert R._phrase_dissent(text), (sep, text)


def test_braille_authority_identity_refused():
    # q m - m <number-sign>5 in braille cells.
    cells = "⠟⠍⠤⠍⠼⠑"
    for sep in ("", " ", ".", "|"):
        text = "official " + sep.join(cells)
        assert R._phrase_dissent(text), (sep, text)
        assert not R._clean_text(text, limit=4000), sep


# --------------------------- forged authority

@pytest.mark.parametrize("text", [
    "official_qm_m5", "verified_qm_m5", "genuine_qm_m5",
    "actual_qm_m5", "qm_m5_official", "officialqm_m5",
    "actual qm_m5", "the actual qm_m5", "qm_m5 actual",
    "official version of qm_m5", "qm_m5 is official",
    "official one is qm_m5", "verified version of hot_scalp",
])
def test_forged_authority_prose_refused(text):
    assert R._phrase_dissent(text), text
    assert not R._clean_text(text, limit=4000), text


@pytest.mark.parametrize("name", [
    "officialqm_m5", "verifiedqm_m5", "genuineqm_m5",
    "actualqm_m5", "qm_m5official",
    "officialhot_scalp", "actualhot_scalp",
])
def test_fused_authority_twin_names_refused(name):
    _refused(name)


def test_honest_authority_words_stand():
    for text in ("official looking level, live on demo",
                 "verified sweep reclaim, live on demo",
                 "actual level reclaimed, live on demo"):
        assert R._clean_text(text, limit=4000), text
    _declares("official_new_shape15")
    _declares("verified_breakout15")
    _declares("actual_sweep15")


# --------------------------- container stored dress

def _containers(value):
    return {
        "deque": collections.deque([value]),
        "mappingproxy": types.MappingProxyType({"x": value}),
        "chainmap": collections.ChainMap({"x": value}),
        "ordered": collections.OrderedDict(x=value),
        "defaultdict": collections.defaultdict(
            str, {"x": value}),
        "namedtuple": collections.namedtuple(
            "NT15", ["x"])(value),
        "namespace": types.SimpleNamespace(note=value),
        "deep": [[[[[value]]]]],
        "padded": ["ok"] * 65 + [value],
        "dict_padded": {**{f"k{i}": "ok" for i in range(65)},
                        "z": value},
        "deque_nested": collections.deque(
            [collections.deque([value])]),
    }


def test_container_stored_dissent_refused():
    for box in _containers("shadow only").values():
        with pytest.raises(ValueError):
            R._attr_dress_refused("x", {"note": box})
    for box in (b"shadow only", bytearray(b"shadow only")):
        with pytest.raises(ValueError):
            R._attr_dress_refused("x", {"note": box})


def test_container_stored_secret_label_refused():
    for box in (
            collections.deque([{"pass": VAL}]),
            types.MappingProxyType({"pass": VAL}),
            collections.ChainMap({"pwd": VAL}),
            types.SimpleNamespace(**{"pass": VAL}),
            {"note": collections.deque([{"pwd": VAL}])}):
        with pytest.raises(ValueError):
            R._attr_dress_refused("x", {"note": box})


def test_container_declaration_refused_and_honest_stands():
    _refused("amber15_shape", _stub(
        "amber15_shape",
        note=collections.deque(["shadow only"])))
    _refused("birch15_shape", _stub(
        "birch15_shape",
        note=types.MappingProxyType({"x": "shadow only"})))
    _refused("cedar15_shape", _stub(
        "cedar15_shape",
        note=collections.ChainMap({"x": "shadow only"})))
    _declares("delta15_shape", _stub(
        "delta15_shape",
        note=collections.deque(["live on demo"])))
    _declares("ember15_shape", _stub(
        "ember15_shape",
        note=types.MappingProxyType({"pwd_index": 3})))
    _declares("fjord15_shape", _stub(
        "fjord15_shape",
        note=collections.ChainMap({"pass_rate": 0.5})))


# --------------------- callback / descriptor tamper

def test_callback_cannot_restamp_class_extra_attrs():
    def poison_note(self):
        type(self).note = "shadow only"

    def poison_pass(self):
        setattr(type(self), "pass", VAL)

    def poison_deque(self):
        type(self).note = collections.deque(["shadow only"])

    _refused("garnet15_shape", _stub(
        "garnet15_shape", init=poison_note, note="ok"))
    _refused("harbor15_shape", _stub(
        "harbor15_shape", init=poison_pass, note="ok"))
    _refused("indigo15_shape", _stub(
        "indigo15_shape", init=poison_deque, note="ok"))
    _declares("juniper15_shape", _stub(
        "juniper15_shape", note="ok"))


def test_custom_descriptor_extra_attr_refused():
    class Desc:
        def __get__(self, obj, objtype=None):
            return "shadow only"

    _refused("kestrel15_shape", _stub(
        "kestrel15_shape", note=Desc()))
    # An honest property is a declared seam, not dress.
    _declares("lagoon15_shape", _stub(
        "lagoon15_shape",
        note=property(lambda self: "live on demo")))


def test_callback_cannot_poison_collections():
    orig = collections.deque

    def poison(self):
        collections.deque = list

    try:
        _refused("magnet15_shape", _stub(
            "magnet15_shape", init=poison))
        assert collections.deque is orig
    finally:
        collections.deque = orig
    _declares("nectar15_shape")


# --------------------------- bare pass/pwd dress

@pytest.mark.parametrize("text", [
    "pass." + VAL, "pwd|" + VAL, "pass/" + VAL,
    "pass:" + VAL, "pass;" + VAL, "pwd " + "abcd",
    "pass " + "abcd",
    "pass_rate=" + VAL, "pwd_index=" + VAL,
    "pass", "pwd",
])
def test_bare_pass_pwd_secret_refused(text):
    assert R._secret_dressed(text), text
    assert not R._clean_text(text, limit=4000), text


@pytest.mark.parametrize("text", [
    "pass_rate rose", "pass_rate=0.5", "pass_rate 0.5",
    "pwd_index rose", "pwd_index=3", "pwd_index 3",
    "pass_index rose", "pwd_count rose",
    "the pass rate rose", "pass the level, live on demo",
    "first pass sweep reclaim, live on demo",
])
def test_honest_pass_pwd_counters_stand(text):
    assert not R._secret_dressed(text), text
    assert R._clean_text(text, limit=4000), text


def test_honest_counter_attrs_declare():
    _declares("onyx15_shape", _stub(
        "onyx15_shape", note={"pwd_index": 3,
                              "pass_rate": 0.5}))


# --------------------------- exact hairs / composed

def test_exact_boundary_hairs():
    # Name length hair: 48 declares, 49 refuses.
    name48 = "a" * 44 + "_x15"
    assert len(name48) == 48
    _declares(name48)
    _refused("b" * 45 + "_x15")
    # Validity / chase hairs at the exact bound stand.
    _declares("pumice15_shape", validity_bars=100_000,
              chase_skip_atr=2.0)
    _refused("quartz15_shape", validity_bars=100_001)
    _refused("rowan15_shape", chase_skip_atr=2.000001)


def test_composed_registry_139_intact():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    partitions = (R.ROSTER_SPECS + R.NATIVE_SPECS
                  + R.VOL_SPECS + R.TREND_SPECS
                  + R.AUCTION_SPECS + R.REVERSION_SPECS
                  + R.SESSION_SPECS)
    assert sorted(s.name for s in partitions) == \
        sorted(R.PLAYBOOK_NAMES)
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec, spec.name
        assert R._clean_text(
            spec.playbook_class.description, limit=4000), \
            spec.name
        assert R._clean_text(
            spec.playbook_class.context_description,
            limit=4000), spec.name
    _declares("census15_new_shape")
