"""Perf round16 slice B: frame identity + judge readings.

Comma-seamed chunked encodings (single + double) minted
frame cache keys beside honest bars and rode clean through
the playbook fact-key judge; accredited/vetted/proven
authority twins minted keys.  Honest frames/keys stand,
digest of an honest frame unchanged in shape (key mints).
"""
import base64
import binascii

import pandas as pd

from goldenswing.frame_identity import frame_content_key
from goldenswing.playbooks.base import _key_dissent15
from goldenswing.playbooks.signal_sanity import _readings15


def _chunk(text, sep=",", width=3):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _encs(word):
    raw = word.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _frame():
    return pd.DataFrame({
        "time": [1, 2], "open": [1.0, 1.0], "high": [1.0, 1.0],
        "low": [1.0, 1.0], "close": [1.0, 1.0]})


def test_comma_chunked_close_twin_mints_no_key():
    for name, enc in _encs("close").items():
        for sep in (",", " "):
            frame = _frame()
            frame[_chunk(enc, sep)] = [9.0, 9.0]
            assert frame_content_key(frame) is None, (name, sep)
        double = base64.b64encode(enc.encode()).decode()
        frame = _frame()
        frame[_chunk(double, ",", 4)] = [9.0, 9.0]
        assert frame_content_key(frame) is None, name
        frame = _frame()
        frame[double] = [9.0, 9.0]
        assert frame_content_key(frame) is None, name


def test_authority_synonym_close_twin_mints_no_key():
    for syn in ("accredited", "vetted", "proven", "endorsed",
                "approved", "legit", "officially"):
        frame = _frame()
        frame[f"{syn}_close"] = [9.0, 9.0]
        assert frame_content_key(frame) is None, syn


def test_comma_chunked_direction_key_dissents():
    for name, enc in _encs("direction").items():
        assert _key_dissent15(_chunk(enc, ",")), name
        double = base64.b64encode(enc.encode()).decode()
        assert _key_dissent15(_chunk(double, ",", 4)), name
        assert _key_dissent15(double), name
        assert "direction" in _readings15(_chunk(enc, ",")), name


def test_honest_frame_and_keys_stand():
    assert frame_content_key(_frame()) is not None
    frame = _frame()
    frame["xn--mnchen-3ya"] = [1.0, 2.0]
    frame["official_session"] = ["a", "b"]
    assert frame_content_key(frame) is not None
    for key in ("pass_rate", "pwd_index", "token_count",
                "official_volume", "true_range", "real_volume",
                "direction", "session"):
        assert not _key_dissent15(key), key
