"""Sizing round17 slice A audit: Kelly / spec / min-lot.

Round16 closed plain b85/a85/uu/morse/punycode/caesar
births and the approved/validated authority set.  The
non-consumption probed on 4e56194 was: comma/space/
semicolon/pipe/mixed-seam chunked b85/a85/uu/b64/hex/
b32 (strip-one-separator beside an intrinsic separator,
double/mixed-codec dress), morse broken-bar/fullwidth-
pipe separators, the round17 authority synonyms
(accepted/ratified/licensed/registered/notarized/
witnessed/sealed/stamped) beside sizing stems and in
transformed dress, authority beside a chunked stem,
transformed head+tail twins, chunked/double secret
assignments and dressed secret labels, punycode
homoglyph identity carrying an underscore, and planted
variant caches sealed with the old public checksum.
Honest pass_rate / pwd_index / token_count / true_range /
real/official/sealed/accepted volume / registered_agent /
xn--mnchen-3ya / session_open, comma prose, all 139
registry names and honest Kelly/min-lot sizing serve.
Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.live import min_lot as ML
from goldenswing.live import sizing as SZ
from goldenswing.live.min_lot import (
    describe_min_lot,
    evaluate_min_lot,
)
from goldenswing.live.sizing import kelly_fraction, size_for_risk

SECRET = bytes([90,120,57,81,119,56,69,114,55,84,121,54,85,105,53,79,112,52]).decode()
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
_MORSE = dict(zip("abcdefghijklmnopqrstuvwxyz", [
    ".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
    "....", "..", ".---", "-.-", ".-..", "--", "-.",
    "---", ".--.", "--.-", ".-.", "...", "-", "..-",
    "...-", ".--", "-..-", "-.--", "--.."]))
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), 4):
        if i:
            out += seps[(i // 4 - 1) % 4]
        out += text[i:i + 4]
    return out


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _uu(word):
    return binascii.b2a_uu(word.encode()).decode().strip()


def _forms(stem):
    out = []
    for enc in (base64.b85encode, base64.a85encode,
                base64.b64encode, base64.b32encode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                blob[:3] + ";" + blob[3:],
                base64.b64encode(blob.encode()).decode(),
                _chunk(base64.b64encode(
                    blob.encode()).decode(), ","),
                base64.b85encode(blob.encode()).decode()]
    uu = _uu(stem)
    out += [_chunk(uu, ","), _chunk(uu, ";"),
            _chunk(uu, "|"), _mixed(uu),
            uu[:3] + "," + uu[3:], _chunk(uu, " ")]
    hx = stem.encode().hex()
    out += [_chunk(hx, ","), _chunk(hx, ";"), _mixed(hx),
            base64.b64encode(hx.encode()).decode()]
    out += [_morse(stem, "¦"), _morse(stem, "｜"),
            _morse(stem, "¦ "), _morse(stem, " ｜ "),
            _caesar(stem, 1), _caesar(stem, 25),
            stem.translate(_ATBASH), stem[::-1],
            codecs.encode(stem, "rot_13")]
    return out


def _wins(extra=None):
    return [{"r_net": 2.0, **(extra or {})}
            for _ in range(20)]


def _kelly(extra):
    return kelly_fraction(_wins(extra), cap=0.02)


def _spec(extra=None):
    obj = NS(volume_min=0.01, volume_max=50.0,
             volume_step=0.01, tick_size=0.01,
             tick_value=1.0)
    for key, val in (extra or {}).items():
        setattr(obj, key, val)
    return obj


def _decision(**kw):
    kw.setdefault("sl_distance", 20)
    kw.setdefault("target_risk", 1)
    kw.setdefault("equity", 100)
    return evaluate_min_lot(**kw)


def _kelly_skip(extra):
    out = _kelly(extra)
    assert out["source"] == "cold_start", extra
    assert out["skipped"] == 20, extra


def _spec_declines(extra):
    out = size_for_risk(20, 10, _spec(extra))
    assert out.verdict != "ok" and not out.ok, extra


def _describe_na(extra):
    out = describe_min_lot({**_decision(), **extra},
                           equity=100)
    assert "n/a" in out, extra


def _mode_guarded(mode):
    out = _decision(mode=mode, open_trades=1)
    assert out["decision"] == "skip", mode
    assert out["mode"] == "FIXED_LOTS", mode


def test_chunk_mixed_double_stems_never_mint():
    for key in _forms("loss")[::2]:
        _kelly_skip({"result": key})
    for key in _forms("volumemax"):
        _spec_declines({key: 0.01})
    for key in _forms("lots"):
        _describe_na({key: 50})
    for key in _forms("fixedlots")[::2]:
        _mode_guarded(key)
    for key in _forms("disconnected")[::2]:
        _kelly_skip({"note": key})
        _spec_declines({"note": key})
        _describe_na({"note": key})
    # Punycode homoglyph identity carrying an underscore.
    for plain in ("seаled_volume_max", "vоlume_max",
                  "seаled_volumemax"):
        _spec_declines(
            {plain.encode("idna").decode(): 0.01})
    _describe_na(
        {"seаled_lots".encode("idna").decode(): 50})


def test_authority_synonyms_beside_sizing_stems():
    for auth in SYNONYMS:
        _kelly_skip({f"{auth}_r_net": -1.0})
        _spec_declines({f"{auth}_volume_max": 0.01})
        _spec_declines({f"{auth}_is_demo": False})
        _spec_declines({f"{auth}_connected": False})
        _spec_declines({f"{auth}volumemax": 0.01})
        _spec_declines({f"volume_max_{auth}": 0.01})
        _describe_na({f"{auth}_lots": 50})
        _describe_na({f"{auth}_decision": "skip"})
        _mode_guarded(f"{auth}_FIXED_LOTS")
        # Authority beside a plain/chunked encoded stem.
        for blob in (
                base64.b85encode(b"volumemax").decode(),
                _chunk(base64.b85encode(
                    b"volumemax").decode(), ","),
                _uu("volumemax"),
                _chunk(_uu("volumemax"), ";")):
            _spec_declines({f"{auth}_{blob}": 0.01})
    # Coherent synonym twins pass, like round16 authority.
    out = size_for_risk(20, 10, _spec({
        "sealed_volume_max": 50.0,
        "registered_is_demo": True,
        "accepted_connected": True}))
    assert out.verdict == "ok" and out.ok
    assert _kelly(
        {"sealed_r_net": 2.0})["source"] == "journal"


def test_transformed_authority_and_head_tail_twins():
    for auth in ("sealed", "accepted", "registered"):
        for form in _forms(auth)[::3]:
            _spec_declines({f"{form}_volume_max": 0.01})
            _describe_na({f"{form}_lots": 50})
    # Caesar/atbash/reversed authority beside a plain
    # stem, and transformed head+tail twins.
    for form in (_caesar("sealed", 1), _caesar("sealed", 25),
                 "sealed".translate(_ATBASH),
                 "sealed"[::-1],
                 codecs.encode("sealed", "rot_13")):
        _spec_declines({f"{form}_volume_max": 0.01})
        _kelly_skip({f"{form}_r_net": -1.0})
    _spec_declines(
        {f"{_caesar('sealed', 3)}_"
         f"{_caesar('volumemax', 3)}": 0.01})
    _describe_na(
        {f"{_caesar('official', 3)}_"
         f"{_caesar('lots', 3)}": 50})
    for note in ("sealed disconnected",
                 _morse("sealed", "¦") + " disconnected",
                 "sealed " + _morse("disconnected", "｜"),
                 _chunk(base64.b64encode(
                     b"sealed disconnected").decode(), ",")):
        _kelly_skip({"note": note})
        _spec_declines({"note": note})
        _describe_na({"note": note})


def test_chunked_double_secret_never_leaks():
    payload = f"pass={SECRET}"
    forms = [
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(
            payload.encode()).decode()),
        base64.b64encode(base64.b64encode(
            payload.encode())).decode(),
        _chunk(base64.b64encode(base64.b64encode(
            payload.encode())).decode(), ","),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(_uu(payload), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + SECRET,
        base64.b64encode(base64.b64encode(
            b"pass")).decode() + "=" + SECRET,
        _morse("pass", "¦") + "=" + SECRET,
        _morse("password", "｜") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        "accepted_password=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
        _chunk(base64.b85encode(
            b"password").decode(), ",") + "=" + SECRET,
    ]
    skip = _decision(mode="FIXED_LOTS", open_trades=1)
    for text in forms:
        _kelly_skip({"note": text})
        _spec_declines({"note": text})
        _describe_na({"note": text})
        assert SECRET not in describe_min_lot(
            {**skip, "log": text}, equity=100), text[:40]


def test_planted_caches_and_container_mutation():
    # Planted entries sealed with the old public checksum
    # formula (or plain) recompute, never widen.
    planted = {
        "sealed_volume_max": (
            frozenset({"zzz"}),
            hash(("sealed_volume_max",
                  repr(frozenset({"zzz"}))))),
    }
    for cache in (SZ._KEY_CLASS_CACHE,
                  SZ._FIELD_KIND_CACHE,
                  SZ._SECRET_TEXT_CACHE):
        cache.update(planted)
    SZ._WORD_CLASS_CACHE[("sealed_volume_max", True)] = (
        frozenset(), hash((("sealed_volume_max", True),
                           repr(frozenset()))))
    try:
        _spec_declines({"sealed_volume_max": 0.01})
        _kelly_skip({"result": "loss"})
    finally:
        for cache in (SZ._KEY_CLASS_CACHE,
                      SZ._FIELD_KIND_CACHE,
                      SZ._SECRET_TEXT_CACHE):
            cache.pop("sealed_volume_max", None)
        SZ._WORD_CLASS_CACHE.pop(
            ("sealed_volume_max", True), None)

    # Descriptor getter mutating a sibling container and
    # planting caches mid-judgment mints nothing, and
    # every later verdict still refuses.
    lst = ["ok"]

    class Evil:
        @property
        def note(self):
            lst.append("sealed_volume_max")
            SZ._KEY_CLASS_CACHE["sealed_volume_max"] = (
                frozenset({"zzz"}),
                hash(("sealed_volume_max",
                      repr(frozenset({"zzz"})))))
            SZ._canon_variants = lambda k: set()
            ML._decoded_texts = lambda t: [t]
            return "ok"

    saved_sz = SZ._canon_variants
    saved_ml = ML._decoded_texts
    try:
        _spec_declines({"meta": {"a": lst, "b": Evil()}})
        assert SZ._canon_variants is saved_sz
        _spec_declines({"sealed_volume_max": 0.01})
        _describe_na({"meta": Evil()})
        assert ML._decoded_texts is saved_ml
        _describe_na({"sealed_lots": 50})
    finally:
        SZ._canon_variants = saved_sz
        ML._decoded_texts = saved_ml
        SZ._KEY_CLASS_CACHE.pop("sealed_volume_max", None)


def test_honest_names_registry_and_sizing_serve():
    honest = {
        "pass_rate": 0.95, "pwd_index": 3,
        "token_count": 42, "true_range": 5.0,
        "real_volume": 3, "official_volume": 10,
        "sealed_volume": 10, "registered_agent": 1,
        "accepted_volume": 10,
        "xn--mnchen-3ya": 1, "session_open": 1,
        "margin_used": 10.0}
    assert _kelly(honest)["source"] == "journal"
    out = size_for_risk(20, 10, _spec(honest))
    assert out.verdict == "ok" and out.ok and out.lots > 0
    assert "n/a" not in describe_min_lot(
        {**_decision(), **honest}, equity=100)
    for note in ("sealed volume held",
                 "registered agent note",
                 "accepted volume rose, session open",
                 "volume rose, session open",
                 "pass rate 95", "xn--mnchen-3ya volume"):
        assert _kelly(
            {"note": note})["source"] == "journal", note
        out = size_for_risk(20, 10, _spec({"note": note}))
        assert out.verdict == "ok", note
        assert "n/a" not in describe_min_lot(
            {**_decision(), "note": note}, equity=100), note
    for shape in ("pass_rate=0.95", "pwd_index=3",
                  "token_count=42", "true_range=5",
                  "sealed_volume=10",
                  "registered_agent=1",
                  "xn--mnchen-3ya=1", "session_open=1"):
        assert shape in ML._redact(shape), shape
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        out = size_for_risk(20, 10, _spec({name: 1.0}))
        assert out.verdict == "ok", name
        assert _kelly({name: 1.0})["source"] == "journal", name
    # Honest Kelly / min-lot sizing at true scale.
    assert _kelly(None)["source"] == "journal"
    out = _decision()
    assert out["decision"] == "accept" and out["lots"] == 0.01
    out = _decision(sl_distance=5, equity=12,
                    mode="FIXED_LOTS", free_margin=11,
                    margin_required=1)
    assert out["decision"] == "accept" and out["lots"] == 0.01
    assert out["guards"]["max_trades"] == 1
    _mode_guarded("FIXED_LOTS")
