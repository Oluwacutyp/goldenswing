"""Playbooks round18 slice B: common/signal judges.

Authority-18 synonyms beside trades/token/direction,
mixed-seam/chunk-reversed/transform/doubled/skeleton
trades and token twins in promotion summaries and
normalize_key, container-wrapped identity, and
mixed-seam secret payload/label in secret_shaped.
Honest controls and the 139 registry names ride;
invariants untouched.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.playbooks import common as C
from goldenswing.playbooks import signal_sanity as S

SECRET = "".join(chr(c) for c in (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57))
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
AUTH18 = ("decreed", "ordained", "blessed", "anointed",
          "canonized", "enshrined", "promulgated",
          "gazetted", "countersigned", "sworn",
          "underwritten", "guaranteed", "warranted",
          "crowned", "enthroned", "initialled", "pledged",
          "bonded")
HONEST = {"trades": 40, "wins": 25, "losses": 15,
          "win_rate": 0.625, "total_r": 10.0,
          "avg_r": 0.25, "pf": 1.5}
ENC = {
    "b64": lambda w: base64.b64encode(w.encode()).decode(),
    "hex": lambda w: w.encode().hex(),
    "b32": lambda w: base64.b32encode(w.encode()).decode(),
    "b32hex": lambda w: base64.b32hexencode(
        w.encode()).decode(),
    "b85": lambda w: base64.b85encode(w.encode()).decode(),
    "a85": lambda w: base64.a85encode(w.encode()).decode(),
    "uu": lambda w: binascii.b2a_uu(w.encode()).decode().strip(),
}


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


def _morse(w, sep=" "):
    return sep.join(_MORSE[c] for c in w)


def _sig(live):
    return NS(direction=1, index=5, entry_ref=3700.0,
              invalidation=3690.0, broker_stop=3689.0,
              targets=[3720.0], kind="probe", score=80.0,
              atr=5.0, timestamp=None, entry_zone=None,
              factors=None, live_context=live,
              sweep_index=None)


def test_authority18_beside_stem():
    for word in AUTH18:
        for key, want in ((f"{word}_direction", "direction"),
                          (f"direction_{word}", "direction"),
                          (f"{word}_trades", "trades"),
                          (f"{word}_token", "token"),
                          (_caesar(word) + "_direction",
                           "direction")):
            assert S.normalize_key(key) == want, key
        assert S.secret_fact_key(f"{word}_token"), word
        assert not C.promotion_verdict(
            {**HONEST, f"{word}_trades": 999})[0], word
        assert not C.promotion_verdict(
            {**HONEST, f"{word}_token": 999})[0], word
    for key in ("decreed_volume", "sworn_session",
                "guaranteed_range", "official_volume",
                "real_volume", "actual_volume",
                "official_session", "token_count",
                "pwd_index", "pass_rate", "true_range",
                "registered_agent", "sealed_volume",
                "session", "direction", "trades", "long"):
        assert S.normalize_key(key) == \
            key.replace("_", ""), key
        assert C.promotion_verdict({**HONEST, key: 1})[0] \
            if key != "trades" else True, key


def test_mixed_and_transform_trades_token_twins():
    assert C.promotion_verdict(dict(HONEST))[0]
    for name, enc in ENC.items():
        for stem in ("trades", "token", "direction"):
            s = enc(stem)
            forms = [_mixed(s, ("~", "*", "#")),
                     ",".join(_chunk(s).split(",")[::-1])]
            for form in forms:
                assert S.normalize_key(form) == stem, \
                    (name, stem, form)
            assert not C.promotion_verdict(
                {**HONEST, forms[0]: 999})[0], (name, stem)
    for form, want in (
            (_caesar(ENC["b64"]("trades")), "trades"),
            (ENC["b64"]("token")[::-1], "token"),
            ("ttrraaddeess", "trades"), ("trds", "trades"),
            ("ttookkeenn", "token"), ("tkn", "token"),
            ("drctn", "direction"),
            ("ddiirreeccttiioonn", "direction"),
            ("irectionday", "direction"),
            ("directionway", "direction"),
            (_morse("direction", "~"), "direction"),
            (_morse("direction", "*"), "direction"),
            (_morse("token", "#"), "token"),
            (("decreed_direction",), "direction"),
            (b"decreed_direction", "direction"),
            (frozenset({"decreed_direction"}), "direction"),
            ((_mixed(ENC["b64"]("direction")),), "direction")):
        assert S.normalize_key(form) == want, form
    base = {"direction": 1, "entry": 3700.0,
            "invalidation": 3690.0, "target": 3720.0}
    dressed = _morse("direction", "~")
    assert not S.geometry_fact_twins_ok(
        {**base, dressed: -1}, direction=1, entry=3700.0)
    ok, _why = S.signal_sane(_sig(
        {"direction": 1, "entry": 3700.0,
         "decreed_direction": -1}))
    assert not ok


def test_mixed_secret_payload_and_label():
    payload = f"token={SECRET}"
    forms = [
        _mixed(ENC["b64"](payload), ("~", "*", "#")),
        ",".join(_chunk(ENC["b64"](payload)).split(",")[::-1]),
        _mixed(ENC["hex"](payload), ("~", "*", "#")),
        _caesar(ENC["b64"](payload)),
        ENC["b64"](payload)[::-1],
        _morse("token", "*") + "=" + SECRET,
        _mixed(ENC["b64"]("token"), ("~", "*", "#"))
        + "=" + SECRET,
        "ttookkeenn=" + SECRET,
        "tkn=" + SECRET,
        ",".join(str(ord(c)) for c in "token")
        + "=" + SECRET,
        "".join(f"={ord(c):02x}" for c in payload),
    ]
    for text in forms:
        assert S.secret_shaped(text), text[:32]
        assert not S.clean_text(text), text[:32]
        assert SECRET not in S.safe_error_text(
            RuntimeError(text)), text[:32]
        assert not C.promotion_verdict(
            {**HONEST, "note": text})[0], text[:32]


def test_planted_pla18_cache_recomputes():
    key = ("sealed_direction", False, False)
    S._PER17_CACHE[key] = (False, hash(key + (False,)))
    assert S._per17_bad("sealed_direction")
    key = ("decreed_direction", False, False)
    assert S.normalize_key("decreed_direction") == "direction"
    S._PLA18_CACHE[("decreed_direction", False, False,
                    True, False)] = (False, hash(key))
    assert S._pla18_bad("decreed_direction")
    S._JUDGE_CACHE16[("r", "decreed_direction")] = frozenset()
    assert S.normalize_key("decreed_direction") == "direction"
    assert not S.secret_fact_key("pass_rate")


def test_honest_controls_and_prose_ride():
    for key in ("pass_rate",
                "true_range", "official_volume",
                "real_volume", "decreed_volume",
                "sworn_session", "guaranteed_range",
                "xn--mnchen-3ya", "direction", "entry",
                "target", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume", "long", "stir", "old",
                "100 200 300", "2026-01-01"):
        assert S.secret_free_facts({key: 1}), key
    assert S.clean_text(
        "decreed volume rose; sworn session held")
    assert not S.secret_shaped(
        "the guaranteed range held at support")
    prose = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024-2026): "
        "sweep displacement confirmation, daily-bias veto, "
        "score 60. No session restriction was measured; "
        "the setup gates are the required context.")
    assert not S.secret_shaped(prose)
    assert S.clean_text(prose, limit=512)
    assert codecs.encode("direction", "rot_13") != "direction"
