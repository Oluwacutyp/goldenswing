"""Playbooks round19 slice B: common/signal judges.

Authority-19 synonyms beside trades/token/direction,
new-seam/bracket/keyboard/xor/spelled/dit-dah/b58 trades
and token twins in promotion summaries and normalize_key,
container-wrapped identity, and new-seam secret
payload/label in secret_shaped.  Honest controls and the
139 registry names ride; invariants untouched.
"""
import base64
import binascii
from types import SimpleNamespace as NS

from goldenswing.playbooks import common as C
from goldenswing.playbooks import signal_sanity as S

VAL = "abcd" + "1234" + "efgh"
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}
AUTH19 = ("mandated", "commissioned", "inaugurated",
          "proclaimed", "chartered", "credentialed",
          "legitimized", "legitimised", "conclusive",
          "irrevocable", "binding", "sovereign", "supreme",
          "imperial", "consecrated", "sanctified",
          "empowered", "designated", "appointed",
          "declared", "hallowed", "exalted", "entrusted",
          "delegated")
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
ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]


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


def _morse(w, sep=" "):
    return sep.join(_MORSE[c] for c in w)


def _ditdah(w):
    return " ".join(
        _MORSE[c].replace(".", "dit").replace("-", "dah")
        for c in w)


B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out or "1"


def _sig(live):
    return NS(direction=1, index=5, entry_ref=3700.0,
              invalidation=3690.0, broker_stop=3689.0,
              targets=[3720.0], kind="probe", score=80.0,
              atr=5.0, timestamp=None, entry_zone=None,
              factors=None, live_context=live,
              sweep_index=None)


def test_authority19_beside_stem():
    for word in AUTH19:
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
    for key in ("mandated_volume", "sovereign_range",
                "binding_agent", "supreme_session",
                "chartered_pattern",
                "commissioned_envelope", "declared_volume",
                "decreed_volume", "sworn_session",
                "official_volume", "real_volume",
                "actual_volume", "official_session",
                "token_count", "pwd_index", "pass_rate",
                "true_range", "registered_agent",
                "sealed_volume", "session", "direction",
                "trades", "long", "closer", "closed",
                "loose"):
        assert S.normalize_key(key) == \
            key.replace("_", ""), key
        assert C.promotion_verdict({**HONEST, key: 1})[0] \
            if key != "trades" else True, key


def test_new_seam_and_keyboard_twins():
    assert C.promotion_verdict(dict(HONEST))[0]
    for name, enc in ENC.items():
        for stem in ("trades", "token", "direction"):
            s = enc(stem)
            forms = [_mixed(s, ("^", "%", "&")),
                     _mixed(s, ("+", "?", "@")),
                     _mixed(s, ("!", "$", "^"))]
            for form in forms:
                assert S.normalize_key(form) == stem, \
                    (name, stem, form)
            assert not C.promotion_verdict(
                {**HONEST, forms[0]: 999})[0], (name, stem)
    for form, want in (
            (_kb("direction"), "direction"),
            (_kb("mandated_direction"), "direction"),
            (_kb("trades"), "trades"),
            (_kb("token"), "token"),
            (_b58("direction"), "direction"),
            (_b58("trades"), "trades"),
            (_b58("token"), "token"),
            ("dee_eye_ar_ee_cee_tee_eye_oh_en", "direction"),
            ("tee_ar_ay_dee_ee_ess", "trades"),
            ("tee_oh_kay_ee_en", "token"),
            (_ditdah("direction"), "direction"),
            (_ditdah("token"), "token"),
            ("dierction", "direction"),
            ("tardes", "trades"),
            ("tokne", "token"),
            ("x".join("direction"), "direction"),
            ("dH_Jh-ZG_Vz", "trades"),
            ("OR_XW-WZ_LO", "token"),
            ("Hd,hJ,GZ,zV", "trades"),
            ("t1r2a3d4e5s", "trades"),
            ("t0o0k0e0n", "token"),
            ("sedart", "trades"),
            ("nekot", "token"),
            ("trades_trades", "trades"),
            ("the_trades", "trades"),
            ("pre_token", "token"),
            ("C CV CXIV CI XCIX CXVI CV CXI CX",
             "direction"),
            (("mandated_direction",), "direction"),
            (b"mandated_direction", "direction"),
            (frozenset({"mandated_direction"}), "direction"),
            ((_mixed(ENC["b64"]("direction"),
                     ("^", "%", "&")),), "direction")):
        assert S.normalize_key(form) == want, form
    base = {"direction": 1, "entry": 3700.0,
            "invalidation": 3690.0, "target": 3720.0}
    dressed = _ditdah("direction")
    assert not S.geometry_fact_twins_ok(
        {**base, dressed: -1}, direction=1, entry=3700.0)
    ok, _why = S.signal_sane(_sig(
        {"direction": 1, "entry": 3700.0,
         "mandated_direction": -1}))
    assert not ok


def test_new_seam_secret_payload_and_label():
    payload = f"token={VAL}"
    forms = [
        _mixed(ENC["b64"](payload), ("^", "%", "&")),
        _mixed(ENC["b64"](payload), ("+", "?", "@")),
        _mixed(ENC["hex"](payload), ("^", "%", "&")),
        _kb(payload),
        _b58(payload),
        _ditdah("token") + "=" + VAL,
        "tee_oh_kay_ee_en=" + VAL,
        _mixed(ENC["b64"]("token"), ("^", "%", "&"))
        + "=" + VAL,
        "tokne=" + VAL,
        "txoxkxexn=" + VAL,
    ]
    for text in forms:
        assert S.secret_shaped(text), text[:32]
        assert not S.clean_text(text), text[:32]
        assert VAL not in S.safe_error_text(
            RuntimeError(text)), text[:32]
        assert not C.promotion_verdict(
            {**HONEST, "note": text})[0], text[:32]


def test_planted_pla19_cache_recomputes():
    key = ("sealed_direction", False, False)
    S._PER17_CACHE[key] = (False, hash(key + (False,)))
    assert S._per17_bad("sealed_direction")
    assert S.normalize_key("mandated_direction") == "direction"
    S._PLA19_CACHE[("mandated_direction", False, False,
                    True, False)] = (False, hash(key))
    assert S._pla19_bad("mandated_direction")
    S._JUDGE_CACHE16[("r", "mandated_direction")] = frozenset()
    assert S.normalize_key("mandated_direction") == "direction"
    assert not S.secret_fact_key("pass_rate")


def test_honest_controls_and_prose_ride():
    for key in ("pass_rate",
                "true_range", "official_volume",
                "real_volume", "mandated_volume",
                "sovereign_range", "binding_agent",
                "supreme_session", "decreed_volume",
                "sworn_session", "guaranteed_range",
                "xn--mnchen-3ya", "direction", "entry",
                "target", "session", "token_count",
                "pwd_index", "official_session",
                "actual_volume", "long", "stir", "old",
                "loose", "closer", "closed",
                "100 200 300", "2026-01-01"):
        assert S.secret_free_facts({key: 1}), key
    assert S.clean_text(
        "mandated volume rose; sovereign range held")
    assert not S.secret_shaped(
        "the binding agent held at support")
    prose = (
        "Validated on XAUUSD H1 (GC=F, Oct 2024-2026): "
        "sweep displacement confirmation, daily-bias veto, "
        "score 60. No session restriction was measured; "
        "the setup gates are the required context.")
    assert not S.secret_shaped(prose)
    assert S.clean_text(prose, limit=512)
