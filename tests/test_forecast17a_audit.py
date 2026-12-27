"""Forecast round17 slice A: comma/space/semicolon/pipe/
mixed seams (widths 2-8, strip-one-separator) chunked
around b85/a85/uu/b64/b32/b32hex/hex bodies, double dress
chunked, morse broken-bar/fullwidth separators, authority
synonyms (accepted/ratified/notarized/witnessed/sealed/
stamped beside licensed/registered) beside direction/
live/bare/glued slots, transformed head+tail twins,
punycode underscore homoglyph identity, chunked
authority/stem tokens, chunked/double secret assignments
and chunked/morse-bar/auth-synonym secret labels, nested
object/list dissent.  Honest pass_rate/pwd_index/
token_count/true_range/real/official/sealed_volume/
registered_agent/xn--mnchen-3ya/session_open and comma
prose stand clean and unchanged; registry 139, forecast
gate blocked.  Secrets runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs

import goldenswing.forecast._guard as gd
from goldenswing.forecast import governance as G
from goldenswing.forecast import outlook as O


def _j(*parts):
    return "".join(parts)


_SEC = _j("hun", "ter", "2xyz", "99")
_SYN = ("accepted", "ratified", "licensed", "registered",
        "notarized", "witnessed", "sealed", "stamped")
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, width=4):
    seps = [",", " ", ";", "|"]
    out = ""
    for i in range(0, len(text), width):
        if i:
            out += seps[(i // width - 1) % 4]
        out += text[i:i + width]
    return out


def _caesar(word, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _forms(stem):
    out = {}
    for name, enc in (("b85", base64.b85encode),
                      ("a85", base64.a85encode),
                      ("b64", base64.b64encode),
                      ("b32", base64.b32encode),
                      ("b32hex", base64.b32hexencode)):
        blob = enc(stem.encode()).decode()
        for sep in ",;| ":
            for width in (2, 3, 4, 5, 8):
                out[f"{name} chunk{sep!r}w{width}"] = _chunk(
                    blob, sep, width)
        out[f"{name} mixed"] = _mixed(blob)
        out[f"{name} strip1"] = (
            blob[:3] + "," + blob[3:7] + "," + blob[7:])
        out[f"{name} dbl-b64"] = base64.b64encode(
            blob.encode()).decode()
        out[f"{name} dbl-b64-chunk,"] = _chunk(
            base64.b64encode(blob.encode()).decode(), ",")
        out[f"{name} dbl-b85"] = base64.b85encode(
            blob.encode()).decode()
    uu = binascii.b2a_uu(stem.encode()).decode().strip()
    for sep in ",;| ":
        out[f"uu chunk{sep!r}"] = _chunk(uu, sep)
    out["uu mixed"] = _mixed(uu)
    out["uu strip1"] = uu[:3] + "," + uu[3:]
    hx = stem.encode().hex()
    out["hex chunk,"] = _chunk(hx, ",")
    out["hex mixed"] = _mixed(hx)
    out["hex dbl"] = base64.b64encode(hx.encode()).decode()
    out["morse-bar"] = _morse(stem, "¦")
    out["morse-fullwidth"] = _morse(stem, "｜")
    out["morse-bar-sp"] = _morse(stem, "¦ ")
    out["morse-fullwidth-sp"] = _morse(stem, " ｜ ")
    return out


def _sample(i=0, **over):
    s = {"bar_time": f"2026-01-{(i % 28) + 1:02d} "
                     f"{i // 28:02d}:00:00",
         "horizon": 24, "up": 95.0, "dn": 5.0,
         "ret_pct": 0.5 + (i % 10) * 0.2,
         "run_up": 40.0, "run_dn": 10.0, "y_up": 1, "y_dn": 0}
    s.update(over)
    return s


_SAMPLES = [_sample(i) for i in range(30)]


def _dir(extra):
    blk = O.build_outlook(
        ranks={"24": {"up": 95, "dn": 5, **extra}},
        close=4000.0, atr=10.0, h1=None, samples=_SAMPLES)
    return blk["horizons"]["24"]["direction"]


def test_seam_chunked_down_forms_refused():
    forms = _forms(_j("do", "wn"))
    assert len(forms) == 138
    for name, note in forms.items():
        assert _dir({"note": note}) is None, (name, note)
    # Guard direct: chunked/mixed/morse-bar readings.
    assert gd.forged_dissent15("sealed_direction", -1)
    chunked = _chunk(base64.b85encode(b"down").decode(), ",")
    assert "down" in gd.key_readings16(chunked)
    mixed = _mixed(base64.b64encode(b"down").decode())
    assert "down" in gd.decoded_forms16(mixed)
    assert "down" in gd.decoded_forms16(_morse("down", "¦"))
    assert "down" in gd.decoded_forms16(_morse("down", "｜"))


def test_authority_synonyms_slots():
    for word in _SYN:
        assert _dir({f"{word}_direction": -1}) is None, word
        assert _dir({f"{word}direction": -1}) is None, word
        assert _dir({f"{word}_live": False}) is None, word
        assert _dir({word: False}) is None, word
        assert _dir({f"{word}_volume": 3}) == "UP", word
        assert _dir({f"{word}_agent": "x"}) == "UP", word
        assert _dir({f"{word}_direction": 1}) == "UP", word


def test_transformed_puny_chunked_authority_stem():
    atbash = str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba")
    twins = (
        (_caesar("sealed"), _caesar("direction")),
        ("sealed".translate(atbash),
         "direction".translate(atbash)),
        ("sealed"[::-1], "direction"[::-1]),
        (codecs.encode("sealed", "rot_13"),
         codecs.encode("direction", "rot_13")),
    )
    for head, tail in twins:
        assert _dir({f"{head}_{tail}": -1}) is None, (head, tail)
    for plain in ("se\u0430led_direction",
                  "se\u0430led_decision",
                  "\u0430ccepted_direction"):
        label = plain.encode("idna").decode()
        assert _dir({label: -1}) is None, label
    chunked_head = _chunk(
        base64.b85encode(b"sealed").decode(), ",")
    assert _dir({chunked_head + "_direction": -1}) is None
    chunked_tail = _chunk(
        base64.b64encode(b"direction").decode(), ";")
    assert _dir({"sealed_" + chunked_tail: -1}) is None


def _secret_forms():
    payload = f"pass={_SEC}"
    return (
        _chunk(base64.b64encode(
            payload.encode()).decode(), ","),
        _mixed(base64.b64encode(payload.encode()).decode()),
        base64.b64encode(
            base64.b64encode(payload.encode())).decode(),
        _chunk(base64.b85encode(
            payload.encode()).decode(), ","),
        _chunk(base64.a85encode(
            payload.encode()).decode(), ";"),
        _chunk(binascii.b2a_uu(
            payload.encode()).decode().strip(), ","),
        _chunk(payload.encode().hex(), ","),
        _chunk(base64.b64encode(b"pass").decode(), ",")
        + "=" + _SEC,
        _morse("pass", "¦") + "=" + _SEC,
        _morse("password", "｜") + "=" + _SEC,
        "sealed_pass=" + _SEC,
        "accepted_password=" + _SEC,
        _caesar("password", 1) + "=" + _SEC,
        _chunk(base64.b85encode(b"password").decode(), ",")
        + "=" + _SEC,
    )


def test_secret_forms_clean_and_refused():
    for note in _secret_forms():
        cleaned = O._clean_text("note " + note + " end", 400)
        assert _SEC not in cleaned, note
        assert _dir({"note": note}) is None, note
        assert gd.secret_statement16(note), note


def test_nested_object_list_dissent_honest_stands():
    class Nested:
        pass

    obj = Nested()
    obj.sealed_direction = -1
    assert _dir({"meta": obj}) is None
    assert _dir({"meta": {"sealed_direction": -1}}) is None
    assert _dir({"meta": {"inner": {
        "sealed_direction": -1}}}) is None
    assert _dir({"meta": [obj]}) is None
    obj2 = Nested()
    obj2.__dict__["accepted_decision"] = "reject"
    assert _dir({"meta": {"inner": obj2}}) is None
    honest = {"sealed_volume": 3, "registered_agent": "x"}
    assert _dir({"meta": honest}) == "UP"
    honest_obj = Nested()
    honest_obj.sealed_volume = 3
    honest_obj.registered_agent = "x"
    assert _dir({"meta": honest_obj}) == "UP"


def test_honest_controls_registry_gate_stand():
    for note in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range",
                 "real_volume", "official_volume",
                 "sealed_volume", "registered_agent",
                 "xn--mnchen-3ya", "session_open",
                 "volume rose, session open",
                 "sealed volume held, registered agent note"):
        assert _dir({"note": note}) == "UP", note
        assert O._clean_text(note, 200) == note, note
    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    gate = G.evaluate_gates(system="sys")
    assert gate["live_allowed"] is False
    assert not gate.get("live_vote")
    assert G.live_use_decision(gate) == "blocked"
