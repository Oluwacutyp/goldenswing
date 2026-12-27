"""Perf round16 slice A: finite seam dress births.

Comma/space-seamed chunked b85/a85/uu/b64/hex/b32/b32hex
secret assignments (single + double), morse pipe/unicode,
caesar/atbash/reversed labels, the full authority synonym
set, transformed head/tail twins and dressed secret keys
persisted through sanitize_finite (journal/learning/risk
seam).  Honest telemetry stands.  Secrets runtime-assembled.
"""
import base64
import binascii

from goldenswing.finite import sanitize_finite, secret_dress15

_SECRET = "hunt" + "er2x"
_ASSIGN = "pass" + "word=" + _SECRET


def _chunk(text, sep=",", width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encs(text):
    raw = text.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def test_chunked_encoded_secret_assignments_redact():
    for name, enc in _encs(_ASSIGN).items():
        for sep in (",", " "):
            dressed = _chunk(enc, sep)
            assert secret_dress15(dressed), (name, sep)
            assert sanitize_finite(dressed) == "[redacted]", \
                (name, sep)
        double = base64.b64encode(enc.encode()).decode()
        assert secret_dress15(_chunk(double, ",")), name
        assert sanitize_finite(double) == "[redacted]", name


_MORSE = {".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
          ".": "e", "..-.": "f", "--.": "g", "....": "h",
          "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
          "--": "m", "-.": "n", "---": "o", ".--.": "p",
          "--.-": "q", ".-.": "r", "...": "s", "-": "t",
          "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
          "-.--": "y", "--..": "z"}
_INV = {v: k for k, v in _MORSE.items()}


def test_morse_and_transformed_secret_labels_redact():
    word = "pass" + "word"
    for sep in ("|", "/", " "):
        dressed = sep.join(_INV[c] for c in word)
        assert secret_dress15(dressed + " = " + _SECRET), sep
    uni = " ".join(_INV[c].replace("-", "−").replace(".", "·")
                   for c in word)
    assert secret_dress15(uni + " = " + _SECRET)
    caesar = "".join(chr((ord(c) - 97 + 3) % 26 + 97)
                     for c in word)
    atbash = word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))
    for label in (caesar, atbash, word[::-1]):
        assert sanitize_finite(
            {label: _SECRET, "connected": True}) == {
                label: "[redacted]", "connected": True}, label


def test_authority_synonym_twins_drop():
    for syn in ("certified", "endorsed", "approved",
                "trusted", "canonical", "authoritative",
                "accredited", "attested", "sanctioned",
                "vetted", "proven", "validated",
                "authorised", "authentic", "definitive",
                "legit", "officially"):
        out = sanitize_finite(
            {f"{syn}_connected": False, "connected": True})
        assert out == {"connected": True}, syn


def test_transformed_head_tail_twins_drop():
    head = base64.b64encode(b"official").decode()
    tails = [
        "uu(official)_connected",
        head + "_connected",
        _chunk(head, ",", 3) + "_connected",
        "official_" + _chunk(
            base64.b64encode(b"demo").decode(), ",", 3),
        "riilfldo_connected",   # caesar official
        "luurxrzo_connected",   # atbash official
        "laiciffo_connected",   # reversed official
    ]
    for key in tails:
        out = sanitize_finite(
            {key: False, "connected": True, "demo": True})
        assert key not in out, key
        assert out["connected"] is True


def test_dressed_secret_keys_redact_value():
    for key in ("authenticated_pass", "pass,word",
                "pass_rate"):
        out = sanitize_finite({key: _SECRET})
        assert out[key] == "[redacted]", key


def test_honest_telemetry_stands():
    payload = {"pass_rate": 0.87, "pwd_index": 3,
               "token_count": 5, "true_range": 1.2,
               "real_volume": 10, "official_session": "london",
               "session": "abc", "note": "open, high, low, close",
               "xn--mnchen-3ya": "host"}
    # official_session beside session is a twin; alone stands.
    alone = {k: v for k, v in payload.items() if k != "session"}
    assert sanitize_finite(alone) == alone
    assert sanitize_finite(
        {"pass_rate": "0.87"}) == {"pass_rate": "0.87"}
