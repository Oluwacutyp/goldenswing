"""Order round17 slice A audit: placement machine.

Round16/Exec17 closed plain and comma-seamed dress beside
demo/order/xauusd stems.  The non-consumption probed on
2d29cbb was: authority synonyms (accepted/ratified/
licensed/registered/notarized/witnessed/sealed/stamped)
beside the order stems lots/sl/tp/price/comment/magic/
ticket/position (bare and glued), a reversed authority
composite, and chunked/double/morse-bar dress re-probed
whole.  Honest pass_rate/pwd_index/token_count/true_range/
real/official/sealed_volume/registered_agent/
xn--mnchen-3ya/session_open, comma prose, bare authority
naming no stem, all 139 registry names and friction
geometry stand.  Fake credential only, runtime-assembled.
"""
from __future__ import annotations

import base64
import binascii
import codecs
from types import SimpleNamespace as NS

import goldenswing.execution.placement as P
from goldenswing.execution.placement import (
    Placement,
    friction_verdict,
    match_adoption,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)

SECRET = bytes([90, 120, 57, 81, 119, 56, 69, 114, 55,
                84, 121, 54, 85, 105, 53, 79, 112,
                52]).decode()
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
NOW = 1_700_000_000.0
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
                base64.b64encode, base64.b32encode,
                base64.b32hexencode):
        blob = enc(stem.encode()).decode()
        out += [_chunk(blob, ","), _chunk(blob, ";"),
                _chunk(blob, "|"), _chunk(blob, " "),
                _mixed(blob),
                blob[:3] + "," + blob[3:7] + "," + blob[7:],
                blob[:3] + ";" + blob[3:],
                _chunk(blob, ",", 2), _chunk(blob, ";", 3),
                _chunk(blob, "|", 5), _chunk(blob, ",", 8),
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


def _placement(comment="GS_T1", **kw):
    base = {"alert_id": "T1", "symbol": "XAUUSD",
            "direction": 1, "order_kind": "market",
            "volume": 0.10, "stop_loss": 1990.0,
            "take_profit": 2020.0, "order_price": 0.0,
            "magic": 260101, "is_layer": False}
    base.update(kw)
    return Placement.from_request(
        NS(**base), comment=comment, now=NOW)


def _scrubbed(text):
    assert _placement(comment=text).record()[
        "comment"] == "", text


def _unknown():
    p = _placement()
    assert p.transition("placing")
    assert p.transition("unknown")
    return p


def _row(**kw):
    row = {"ticket": 7, "symbol": "XAUUSD", "direction": 1,
           "volume": 0.10, "comment": "GS_T1",
           "magic": 260101, "open_time": NOW + 30}
    row.update(kw)
    return row


def test_chunk_mixed_double_stems_never_mint():
    for form in _forms("shadowonly")[::2]:
        _scrubbed(form)
    for form in _forms("officialdemo")[::2]:
        _scrubbed(form)
    # Reversed authority composite, whole.
    _scrubbed("officialdemo"[::-1])
    _scrubbed("sealeddemo"[::-1])
    # Punycode homoglyph identity carrying an underscore.
    for plain in ("seаled_demo", "seаled_order",
                  "seаled_lots"):
        _scrubbed(plain.encode("idna").decode())


def test_authority_synonyms_beside_order_stems():
    for auth in SYNONYMS:
        for stem in ("demo", "order", "xauusd", "lots",
                     "sl", "tp", "price", "comment",
                     "magic", "ticket", "position",
                     "filled", "stop", "target"):
            _scrubbed(f"{auth}_{stem}")
            _scrubbed(f"{auth}{stem}")
        # Claim keys in an adoption row mint nothing.
        assert match_adoption(
            _unknown(), [_row(**{f"{auth}_lots": 50})]
        ) is None
        assert match_adoption(
            _unknown(), [_row(**{f"{auth}_ticket": 99})]
        ) is None
        # Bare authority naming no stem stays honest,
        # as does authority beside volume telemetry.
        for honest in (auth, f"{auth}_volume",
                       f"{auth} volume"):
            assert _placement(comment=honest).record()[
                "comment"] == honest, honest


def test_transformed_authority_and_head_tail_twins():
    for auth in ("sealed", "accepted", "registered"):
        for form in _forms(auth)[::3]:
            _scrubbed(f"{form}_demo")
            _scrubbed(f"{form}_lots")
    for form in (_caesar("sealed", 1), _caesar("sealed", 25),
                 "sealed".translate(_ATBASH),
                 "sealed"[::-1],
                 codecs.encode("sealed", "rot_13")):
        _scrubbed(f"{form}_demo")
        _scrubbed(f"{form}_ticket")
    _scrubbed(f"{_caesar('sealed', 3)}_"
              f"{_caesar('demo', 3)}")
    _scrubbed(f"{'sealed'.translate(_ATBASH)}_"
              f"{'demo'.translate(_ATBASH)}")
    _scrubbed(f"{'sealed'[::-1]}_{'demo'[::-1]}")
    # Authority beside a chunked stem, and the reverse.
    blob = _chunk(base64.b85encode(b"lots").decode(), ",")
    _scrubbed(f"sealed_{blob}")
    _scrubbed(f"{blob}_sealed")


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
        _morse("pass", "¦") + "=" + SECRET,
        _morse("password", "｜") + "=" + SECRET,
        "sealed_pass=" + SECRET,
        "accepted_password=" + SECRET,
        _caesar("password", 1) + "=" + SECRET,
        _chunk(base64.b85encode(
            b"password").decode(), ",") + "=" + SECRET,
    ]
    for text in forms:
        _scrubbed(text)
        assert SECRET not in str(
            _placement(comment=text).record()), text[:40]


def test_honest_controls_registry_friction():
    for honest in ("pass_rate=0.95", "pwd_index=3",
                   "token_count=42", "true_range",
                   "official_volume", "real_volume",
                   "sealed_volume", "accepted_volume",
                   "registered_agent", "xn--mnchen-3ya",
                   "session_open",
                   "volume rose, session open",
                   "sealed volume held",
                   "registered agent note",
                   "asia sweep reclaim"):
        assert _placement(comment=honest).record()[
            "comment"] == honest, honest
        assert not P._phrase_dissent(honest), honest
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len(set(PLAYBOOK_REGISTRY)) == 139
    assert friction_verdict(
        spread=1.0, stop_distance=10.0)[0]
    ok, why = friction_verdict(
        spread=1.000001, stop_distance=10.0)
    assert not ok and "setup stays alive" in why
    assert match_adoption(_unknown(), [_row()]) is not None
