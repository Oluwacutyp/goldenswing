"""Perf round15 slice A: finite.py sanitize_finite is the
journal/learning/risk hot seam; round15 dress (chunked
encodings, NATO/braille, pass/pwd separators, forged
authority twins, secret-key values) must not persist,
while honest telemetry stands. Secrets runtime-assembled.
"""
import base64

from goldenswing.finite import sanitize_finite

_SECRET = "hunter" + "2secret"
_ASSIGN = "pass" + "word=" + _SECRET


def _chunked(text, sep):
    tok = base64.b64encode(text.encode()).decode()
    return sep.join(tok[i:i + 4] for i in range(0, len(tok), 4))


def test_chunked_encoded_secret_redacted_all_seams():
    for sep in (" ", "-", "_", ".", "/", ":", ";", "|"):
        assert sanitize_finite(_chunked(_ASSIGN, sep)) == "[redacted]", sep
    assert sanitize_finite(_ASSIGN.encode().hex()) == "[redacted]"
    assert sanitize_finite({"note": _chunked(_ASSIGN, "_")}) == {
        "note": "[redacted]"}


def test_pass_pwd_separator_dress_redacted():
    for text in ("pass." + _SECRET, "pwd|" + _SECRET,
                 "pass/" + _SECRET, "pwd:" + _SECRET):
        assert sanitize_finite(text) == "[redacted]", text


def test_nato_braille_secret_redacted():
    nato = "papa alfa sierra sierra word equals " + _SECRET
    assert sanitize_finite(nato) == "[redacted]"
    table = dict(zip("abcdefghijklmnopqrstuvwxyz",
                     "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
    braille = "".join(table[c] for c in "password")
    assert sanitize_finite(braille + "=" + _SECRET) == "[redacted]"


def test_secret_key_value_redacted():
    assert sanitize_finite({"password": _SECRET}) == {
        "password": "[redacted]"}
    assert sanitize_finite({"api_key": _SECRET, "ok": 1}) == {
        "api_key": "[redacted]", "ok": 1}
    assert sanitize_finite({_ASSIGN: 1}) == {"[redacted]": 1}


def test_forged_authority_twin_mints_nothing():
    # Agreeing or dissenting, the forged twin is dropped;
    # the exact field stands alone.
    assert sanitize_finite(
        {"live_allowed": False,
         "official_live_allowed": False}) == {"live_allowed": False}
    assert sanitize_finite(
        {"live_allowed": False,
         "official_live_allowed": True}) == {"live_allowed": False}
    assert sanitize_finite(
        {"demo": True, "verified_demo": False}) == {"demo": True}


def test_honest_telemetry_preserved():
    assert sanitize_finite("pass_rate=0.87") == "pass_rate=0.87"
    assert sanitize_finite("pwd_index=3") == "pwd_index=3"
    assert sanitize_finite({"pass_rate": 0.87, "official_volume": 5,
                            "close": 3700.0, "note": "bar close ok"}) == {
        "pass_rate": 0.87, "official_volume": 5,
        "close": 3700.0, "note": "bar close ok"}
    assert sanitize_finite("session london killzone") == \
        "session london killzone"
