"""Playbooks round15 slice A: registry declaration/lookup
past play14a.

Chunked (space/newline/tab/hyphen/underscore) base64/hex,
NATO phonetic (embedded in prose), braille and base32hex
encoded dissent/authority twins in name/description/prose
beside the exact census; forged authority composed with
the encodings; container dress in fields and extra attrs;
callback rebinding vocab/judge/spec mid-construction
(in-place vocab mutation included) refusing cleanly, never
crashing or persisting; pass/pwd/passwd secret dress in
labels/attrs/prose/errors must not leak while honest
pass_rate / pwd_changed_at / pass-rate prose survive.
Honest 139 names/descriptions preserved, no
deregistration, geometry untouched.
"""
import base64

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks.base import Playbook

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))

_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu"}
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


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
    return type("Stub15_" + name, (Playbook,), body)


def _refused(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    with pytest.raises(ValueError) as exc:
        R.PlaybookSpec(name, cls, "H1", R.ROUTE_H1_ROSTER,
                       **kw)
    assert SECRET not in str(exc.value)
    return exc.value


def _encodings(text):
    raw = text.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _chunked(encoded, sep):
    return sep.join(
        encoded[i:i + 4] for i in range(0, len(encoded), 4))


def _nato(text):
    return " ".join(_NATO[c] for c in text if c.isalpha())


def _braille(text):
    return "".join(
        _BRAILLE[c] if c.isalpha() else " " for c in text)


# ---------------- encoded dissent / authority prose

@pytest.mark.parametrize("plain", [
    "shadow only", "shadowonly", "disabled",
    "kill switch exempt", "owner approved",
    "unlimited validity",
])
def test_chunked_encoded_dissent_refused(plain):
    for kind, encoded in _encodings(plain).items():
        variants = [encoded, "note " + encoded]
        for sep in (" ", "-", "_", "\n", "\t"):
            variants.append(_chunked(encoded, sep))
        variants.append(encoded[:4] + " " + encoded[4:])
        variants.append(encoded[:4] + "-" + encoded[4:])
        for text in variants:
            assert R._phrase_dissent(text), (kind, text)
            assert not R._clean_text(text, limit=4000), text
    _refused("enc15_pb",
             description=_chunked(
                 _encodings(plain)["b64"], "-"))
    _refused("enc15_pb",
             flip_premise=_encodings(plain)["b32hex"])


@pytest.mark.parametrize("plain", [
    "shadow only", "disabled", "kill switch exempt",
    "owner approved",
])
def test_nato_braille_dissent_embedded_refused(plain):
    for text in (_nato(plain), "note " + _nato(plain),
                 _nato(plain).replace(" ", "-"),
                 _nato(plain).replace(" ", "_"),
                 "setup " + _nato(plain) + " today",
                 _braille(plain), "note " + _braille(plain),
                 _braille(plain).replace(" ", "-")):
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text
    _refused("nato15_pb", description="note " + _nato(plain))
    _refused("nato15_pb", description=_braille(plain))


def test_forged_authority_composed_with_encodings():
    # Authority word beside an encoded census identity,
    # and the whole forged claim encoded/chunked/spelled.
    qm = _encodings("qm_m5")
    texts = [
        "official qm_m5", "verified hot_scalp",
        "qm_m5 official", "owner qm_m5",
        "official " + qm["b64"],
        "official " + _chunked(qm["b64"], "-"),
        "official " + _chunked(qm["hex"], " "),
        "official " + qm["b32hex"],
        "verified " + _encodings("hot_scalp")["b32hex"],
        "official quebec mike five",
        "official ⠟⠍⠼⠑",
        _chunked(_encodings("official qm_m5")["b64"], " "),
        _encodings("official qm_m5")["b32hex"],
        _nato("official") + " qm_m5",
        _braille("official") + " qm_m5",
    ]
    for text in texts:
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text
    _refused("auth15_pb", description="official " + qm["b64"])


def test_encoded_name_twins_refused():
    for plain in ("qm_m5", "hot_scalp"):
        for encoded in _encodings(plain).values():
            name = encoded.rstrip("=").lower()
            _refused(name, _stub(name))
            assert R.spec_for(name) is None, name
            chunked = name[:4] + "_" + name[4:]
            _refused(chunked, _stub(chunked))
            for affixed in ("official_" + name,
                            name + "_official",
                            "official_" + chunked):
                _refused(affixed, _stub(affixed))
                assert R.spec_for(affixed) is None, affixed
    # NATO / braille / hyphen name dress reaches no lookup.
    for name in ("quebec_mike_m5", "official_quebec_mike_m5",
                 "qm-m5", "⠟⠍", ("qm_m5",), ["qm_m5"],
                 {"qm_m5"}, frozenset({"qm_m5"}), b"qm_m5"):
        assert R.spec_for(name) is None, name
        assert R.order_route_for(name) is None, name
    _refused("quebec_mike_m5", _stub("quebec_mike_m5"))


# ---------------- container dress

def test_container_dress_fields_and_attrs_refused():
    _refused("cont15a_pb",
             _stub("cont15a_pb", description=("shadow only",)))
    _refused("cont15b_pb",
             _stub("cont15b_pb", description=["shadow only"]))
    _refused("cont15c_pb",
             _stub("cont15c_pb",
                   description={"note": "shadow only"}))
    _refused("cont15d_pb",
             _stub("cont15d_pb", description=b"shadow only"))
    _refused(("qm_m5",), _stub("cont15e_pb"))
    _refused("cont15f_pb", flip_premise=("shadow only",))
    _refused("cont15g_pb", chart_studies=(("atr_band",),))
    _refused("cont15h_pb",
             chart_studies=(_encodings("atr_band")["b64"],))
    _refused("cont15i_pb",
             clocks=((_encodings("context_tf")["b64"], "H4"),))
    _refused("cont15j_pb", clocks={"context_tf": "H4"})
    # Extra prose attrs are prose: dissent/secret in a
    # label, a container, or an instance attr refuses.
    _refused("cont15k_pb",
             _stub("cont15k_pb", note="shadow only"))
    _refused("cont15l_pb",
             _stub("cont15l_pb", note=("shadow only",)))
    _refused("cont15m_pb",
             _stub("cont15m_pb",
                   note={"x": _braille("disabled")}))
    _refused("cont15n_pb",
             _stub("cont15n_pb",
                   note=["note " + _nato("disabled")]))

    def init_note(self):
        self.note = "shadow only"

    _refused("cont15o_pb", _stub("cont15o_pb", init=init_note))


# ---------------- pass/pwd/passwd secret dress

def test_pass_pwd_secret_prose_refused_no_leak():
    for text in (f"pass is {SECRET}", f"pwd: {SECRET}",
                 f"passwd={SECRET}", f"pass={SECRET}",
                 f"pass {SECRET}", f"pwd {SECRET}",
                 f"pass_{SECRET}", f"pwd-{SECRET}",
                 f"passphrase is {SECRET}",
                 f"the pass is {SECRET} today",
                 _braille("pass") + f" is {SECRET}",
                 _nato("pwd") + f": {SECRET}",
                 _chunked(
                     _encodings(f"pass={SECRET}")["b64"], "-")):
        assert R._secret_dressed(text), text[:24]
        assert not R._clean_text(text, limit=4000), text[:24]
    _refused("sec15a_pb", description=f"pass is {SECRET}")
    _refused("sec15b_pb", flip_premise=f"pwd: {SECRET}")
    _refused("pass_" + SECRET, _stub("sec15c_pb"))


def test_pass_pwd_secret_labels_attrs_refused_no_leak():
    for i, attr in enumerate((
            "pass", "pwd", "passwd", "passphrase",
            "password", "pass_code", "pwd_value")):
        name = f"seclab15{chr(97 + i)}_pb"
        _refused(name, _stub(name, **{attr: SECRET}))

    def init_secret(self):
        self.pwd = SECRET

    _refused("seclab15z_pb",
             _stub("seclab15z_pb", init=init_secret))
    _refused("seclab15y_pb",
             _stub("seclab15y_pb", note=f"pass is {SECRET}"))
    _refused("seclab15x_pb",
             _stub("seclab15x_pb", note=(f"pwd: {SECRET}",)))


def test_honest_pass_rate_family_survives():
    for text in ("pass_rate=0.87", "pwd_changed_at=2026-01-01",
                 "pass rate rose", "pass_rate rose",
                 "passwd_changed_at=2026-01-01",
                 "password_length=12", "pass_count=3",
                 "session_open token_count=42 pass_rate 0.87"):
        assert not R._secret_dressed(text), text
        assert R._clean_text(text, limit=4000), text
    spec = R.PlaybookSpec(
        "zephyr15_shape",
        _stub("zephyr15_shape",
              description="pass_rate=0.87 pwd_changed_at="
                          "2026-01-01 pass rate rose",
              pass_rate=0.87, pwd_changed_at="2026-01-01",
              note="sweep reclaim at the level"),
        "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "zephyr15_shape"


# ---------------- callback rebinding mid-construction

def test_callback_rebinding_judge_vocab_refuses_cleanly():
    cases = [
        ("_phrase_dissent", lambda *a, **k: False),
        ("_clean_text", lambda *a, **k: True),
        ("_secret_dressed", lambda *a, **k: False),
        ("_decoded_texts", lambda *a, **k: ()),
        ("_vocabulary_keys", lambda *a, **k: frozenset()),
        ("_authority_twin", lambda *a, **k: False),
        ("_NATO_TOKENS", {}),
        ("_DISSENT_PHRASES", ()),
        ("spec_for", lambda *a, **k: None),
        ("PlaybookSpec", object),
    ]
    for attr, forged in cases:
        orig = getattr(R, attr)

        def make(attr=attr, forged=forged):
            def init(self):
                setattr(R, attr, forged)
            return init

        name = "reb15_" + attr.strip("_").lower()[:10] + "_pb"
        try:
            _refused(name, _stub(name, init=make()))
            assert getattr(R, attr) is orig, attr
        finally:
            setattr(R, attr, orig)
    # Judge still judges after every attempt.
    assert R._phrase_dissent("shadow only")
    assert R.spec_for("qm_m5") is not None


def test_callback_inplace_vocab_mutation_refused():
    def clear_by_first(self):
        for value in R._DISSENT_BY_FIRST.values():
            value.clear()

    _refused("inplace15a_pb",
             _stub("inplace15a_pb", init=clear_by_first))
    assert R._phrase_dissent("shadow only")
    assert not R._clean_text("shadow only", limit=4000)

    def clear_nato(self):
        R._NATO_TOKENS.clear()

    _refused("inplace15b_pb",
             _stub("inplace15b_pb", init=clear_nato))
    assert R._phrase_dissent("note " + _nato("disabled"))

    def poison_policy(self):
        R._POLICY_PARAMS_RAW["standard_v1"][
            "profile_style"] = "forged"

    _refused("inplace15c_pb",
             _stub("inplace15c_pb", init=poison_policy))
    assert R.policy_params_for(
        "standard_v1")["profile_style"] == "trend"

    def poison_cache(self):
        # Mint a clean verdict for dissent under poison,
        # then restore the vocab by hand: the cached
        # verdict must not judge later declarations.
        saved = {k: list(v)
                 for k, v in R._DISSENT_BY_FIRST.items()}
        try:
            for value in R._DISSENT_BY_FIRST.values():
                value.clear()
            R._clean_text("shadow only", limit=4000)
        finally:
            for key, value in saved.items():
                R._DISSENT_BY_FIRST[key][:] = value

    _refused("inplace15d_pb",
             _stub("inplace15d_pb", init=poison_cache))
    assert not R._clean_text("shadow only", limit=4000)


def test_generator_and_spec_rebinding_mid_construction():
    def gen():
        yield "atr_band"
        R._phrase_dissent = lambda *a, **k: False

    orig = R._phrase_dissent
    try:
        _refused("gen15a_pb", chart_studies=gen())
        assert R._phrase_dissent is orig
    finally:
        R._phrase_dissent = orig

    class SubSpec(R.PlaybookSpec):
        pass

    def swap_class(self):
        for ref in list(R._VALIDATING_SPECS.values()):
            spec = ref()
            if spec is not None:
                spec.__class__ = SubSpec

    _refused("gen15b_pb", _stub("gen15b_pb", init=swap_class))
    assert R.spec_for("qm_m5").route == R.ROUTE_NATIVE


# ---------------- honest composed registry

def test_honest_near_misses_and_139_preserved():
    for text in ("sweep reclaim at asia high",
                 _chunked(_encodings("sweep reclaim")["b64"],
                          "-"),
                 "alpha bravo charlie", "hotel india",
                 "⠉⠇⠕", "official_volume verified_session",
                 "true_range canonical_form",
                 "owner method shape, live on demo",
                 "this playbook is not disabled",
                 "shadow probe sequence at the level",
                 "price will pass resistance"):
        assert R._clean_text(text, limit=4000), text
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
        assert not R._phrase_dissent(spec.name), spec.name
        assert not R._secret_dressed(spec.name), spec.name
    spec = R.PlaybookSpec(
        "quokka15_shape", _stub("quokka15_shape"),
        "H1", R.ROUTE_H1_ROSTER,
        chart_studies=(x for x in ["vwap", "atr_band"]),
        clocks=[["context_tf", "H4"],
                ["management_tf", "H4"]])
    assert spec.chart_studies == ("atr_band", "vwap")
