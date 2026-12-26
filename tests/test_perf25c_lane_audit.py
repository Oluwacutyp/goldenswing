"""Perf round15 slice C: shared cores (feed._dissent,
frame_identity) chunk seams _ . / : ; |, NATO alfa/whisky
affixed variants, separated braille. Honest names stand.
Secrets runtime-assembled."""
import base64

from goldenswing.feed._dissent import (
    _authority_readings15,
    _readings15,
    redact_encoded_dress,
)
from goldenswing.frame_identity import BAR_IDENTITY, canonical_identity_name
from goldenswing.frame_identity import _readings15 as frame_readings

_SECRET = "hunter" + "2secret"
_ASSIGN = "pass" + "word=" + _SECRET
_BRAILLE = dict(zip("abcdefghijklmnopqrstuvwxyz",
                    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _chunked(text, sep):
    tok = base64.b64encode(text.encode()).decode()
    return sep.join(tok[i:i + 4] for i in range(0, len(tok), 4))


def test_chunk_seams_decode_in_both_cores():
    close = base64.b64encode(b"close").decode()
    for sep in ("_", ".", "/", ":", ";", "|"):
        chunked = sep.join(close[i:i + 4]
                           for i in range(0, len(close), 4))
        assert "close" in _readings15(chunked), sep
        assert "close" in frame_readings(chunked), sep


def test_redact_chunked_secret_space_and_slash():
    for sep in (" ", "/"):
        assert redact_encoded_dress(_chunked(_ASSIGN, sep)) == \
            "[redacted]", sep


def test_nato_alfa_whisky_variants():
    assert "api" in _readings15("alfa papa india")
    assert "api" in frame_readings("alfa papa india")
    assert "whi" in _readings15("whisky hotel india")
    assert "whi" in frame_readings("whisky hotel india")


def test_separated_braille_reads():
    braille = [_BRAILLE[c] for c in "close"]
    for sep in (".", "|", ":", ";", "/"):
        joined = sep.join(braille)
        assert "close" in _readings15(joined), sep
        assert "close" in frame_readings(joined), sep


def test_forged_twin_chunked_and_honest_extra():
    close = base64.b64encode(b"close").decode()
    chunked = "_".join(close[i:i + 4]
                       for i in range(0, len(close), 4))
    assert "close" in _authority_readings15("official " + chunked)
    assert _authority_readings15("official_volume") == set()
    assert "close" not in _readings15("official_volume")


def test_a85_close_twin_mints_no_identity():
    # Pre-existing base red (perf24a a85): compact stripped
    # the "-" that is a85 data, so the twin minted a key.
    twin = base64.a85encode(b"close").decode()
    assert canonical_identity_name(twin, BAR_IDENTITY) == "close"
