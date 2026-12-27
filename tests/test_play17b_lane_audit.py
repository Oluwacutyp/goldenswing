"""Round17 slice B audit (base 93295e0).

Playbooks common/signal_sanity local judges: common had no
double/chunk readings at all (double or comma/semi/pipe/
mixed-chunked trades declared a clean promotion summary),
semi/pipe/mixed seams and strip-one-sep 85/uu, morse
broken-bar/fullwidth separators, authority synonyms
accepted/ratified/licensed/registered/notarized/witnessed/
sealed/stamped, chunked secret payload/label in
secret_shaped, planted judge-cache entries.  Honest
controls ride; registry/invariants untouched.  Secrets
runtime-assembled; scratch only.
"""
import base64
import binascii
import codecs
from types import SimpleNamespace as NS

from goldenswing.playbooks import common as C
from goldenswing.playbooks import signal_sanity as S

SECRET = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
SYNONYMS = ("accepted", "ratified", "licensed",
            "registered", "notarized", "witnessed",
            "sealed", "stamped")
HONEST = {"trades": 40, "wins": 25, "losses": 15,
          "win_rate": 0.625, "total_r": 10.0,
          "avg_r": 0.25, "pf": 1.5}
ENC = {
    "b64": lambda r: base64.b64encode(r).decode(),
    "hex": lambda r: r.hex(),
    "b32": lambda r: base64.b32encode(r).decode(),
    "b32hex": lambda r: base64.b32hexencode(r).decode(),
    "b85": lambda r: base64.b85encode(r).decode(),
    "a85": lambda r: base64.a85encode(r).decode(),
    "uu": lambda r: binascii.b2a_uu(r).decode().strip(),
}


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


def _sig(live):
    return NS(direction=1, index=5, entry_ref=3700.0,
              invalidation=3690.0, broker_stop=3689.0,
              targets=[3720.0], kind="probe", score=80.0,
              atr=5.0, timestamp=None, entry_zone=None,
              factors=None, live_context=live,
              sweep_index=None)


def test_common_double_and_chunked_trades_refused():
    assert C.promotion_verdict(dict(HONEST))[0]
    for name, enc in ENC.items():
        inner = enc(b"trades")
        forms = [
            base64.b64encode(inner.encode()).decode(),
            _chunk(inner, ","), _chunk(inner, ";"),
            _chunk(inner, "|"), _mixed(inner),
            _chunk(base64.b64encode(
                inner.encode()).decode(), ";"),
        ]
        for form in forms:
            ok, _why = C.promotion_verdict(
                {**HONEST, form: 999})
            assert not ok, (name, form)
    for stem in ("password", "pass"):
        for enc in (base64.b85encode, base64.a85encode):
            blob = enc(stem.encode()).decode()
            for form in (_chunk(blob, ";"),
                         _chunk(blob, "|"), _mixed(blob),
                         _morse(stem, "¦"),
                         _morse(stem, "｜")):
                assert not C.promotion_verdict(
                    {**HONEST, form: 999})[0], (stem, form)


def test_authority_synonyms_beside_stem():
    for word in SYNONYMS:
        for key in (f"{word}_direction",
                    f"{word}direction",
                    f"direction_{word}", f"{word}_token"):
            want = "token" if key.endswith("token") \
                else "direction"
            assert S.normalize_key(key) == want, key
        assert S.secret_fact_key(f"{word}_token"), word
        assert not C.promotion_verdict(
            {**HONEST, f"{word}_trades": 999})[0], word
        # Dressed synonym beside the stem.
        dressed = codecs.encode(word, "rot_13")
        assert S.normalize_key(
            f"{dressed}_direction") == "direction", word
    for key in ("sealed_volume", "accepted_volume",
                "registered_agent", "licensed_volume",
                "stamped_envelope", "official_volume",
                "real_volume", "actual_volume",
                "official_session", "token_count",
                "pwd_index", "pass_rate", "true_range",
                "session"):
        assert S.normalize_key(key) == \
            key.replace("_", ""), key
        if key not in ("token_count", "pwd_index"):
            assert not S.secret_fact_key(key), key
        # Counters serve as bounded ints (secret_free).
        assert S.secret_free_facts({key: 1}), key
        assert C.promotion_verdict({**HONEST, key: 1})[0], \
            key


def test_morse_bar_and_chunk_seams_signal():
    base = {"direction": 1, "entry": 3700.0,
            "invalidation": 3690.0, "target": 3720.0}
    for sep in ("¦", "｜"):
        dressed = _morse("direction", sep)
        assert S.normalize_key(dressed) == "direction", sep
        assert not S.geometry_fact_twins_ok(
            {**base, dressed: -1},
            direction=1, entry=3700.0), sep
        assert S.secret_fact_key(_morse("token", sep)), sep
    for stem in ("direction", "password"):
        forms = []
        for enc in (base64.b85encode, base64.a85encode):
            blob = enc(stem.encode()).decode()
            forms += [_chunk(blob, ";"), _chunk(blob, "|"),
                      _mixed(blob),
                      blob[:3] + ";" + blob[3:7] + ";"
                      + blob[7:],
                      blob[:2] + "|" + blob[2:]]
        uu = binascii.b2a_uu(stem.encode()).decode().strip()
        forms += [_chunk(uu, ";"), _chunk(uu, "|"),
                  _mixed(uu)]
        for form in forms:
            assert S.normalize_key(form) == stem, \
                (stem, form)
    ok, _why = S.signal_sane(_sig(
        {"direction": 1, "entry": 3700.0,
         "sealed_direction": -1}))
    assert not ok


def test_chunked_secret_payload_and_label():
    payload = f"token={SECRET}"
    forms = [
        _chunk(ENC["b64"](payload.encode()), ","),
        _chunk(ENC["b64"](payload.encode()), ";"),
        _chunk(ENC["b85"](payload.encode()), "|"),
        _mixed(ENC["b64"](payload.encode())),
        _chunk(ENC["b64"](b"token"), ",") + "=" + SECRET,
        _chunk(ENC["b64"](b"token"), ";") + "=" + SECRET,
        _morse("token", "¦") + "=" + SECRET,
        _morse("token", "｜") + "=" + SECRET,
    ]
    for text in forms:
        assert S.secret_shaped(text), text[:32]
        assert not S.clean_text(text), text[:32]
        err = S.safe_error_text(RuntimeError(text))
        assert SECRET not in err, text[:32]
        assert not C.promotion_verdict(
            {**HONEST, "note": text})[0], text[:32]


def test_planted_judge_cache_recomputes():
    S._JUDGE_CACHE16[("r", "sealed_direction")] = \
        frozenset()
    assert S.normalize_key("sealed_direction") == \
        "direction"
    S._JUDGE_CACHE16[("r", "pass_rate")] = \
        frozenset({"token"})
    assert not S.secret_fact_key("pass_rate")


def test_honest_controls_and_prose_ride():
    for key in ("pass_rate", "pwd_changed_at",
                "true_range", "official_volume",
                "real_volume", "verified_session",
                "xn--mnchen-3ya", "direction", "entry",
                "target", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume"):
        assert S.secret_free_facts({key: 1}), key
    assert S.clean_text(
        "sealed envelope arrived; accepted volume rose")
    assert not S.secret_shaped(
        "the sealed range held at support")
    prose = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024-2026): "
        "sweep displacement confirmation, daily-bias veto, "
        "score 60. No session restriction was measured; "
        "the setup gates are the required context.")
    assert not S.secret_shaped(prose)
    assert S.clean_text(prose, limit=512)
