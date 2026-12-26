"""Perf round15 slice B: zones secret dress (snapshot /
stats / cache-key fields) closes round15 shapes; honest
zone text stands. Secrets runtime-assembled."""
import base64

from goldenswing.live.zones import _scrub_text, _secret_dress

_SECRET = "hunter" + "2secret"
_ASSIGN = "pass" + "word=" + _SECRET


def _chunked(text, sep):
    tok = base64.b64encode(text.encode()).decode()
    return sep.join(tok[i:i + 4] for i in range(0, len(tok), 4))


def test_zone_secret_dress_round15():
    for sep in (" ", "-", "_", ".", "/", ":", ";", "|"):
        assert _secret_dress(_chunked(_ASSIGN, sep)), sep
    assert _secret_dress(_ASSIGN.encode().hex())
    assert _secret_dress("pass." + _SECRET)
    assert _secret_dress("pwd|" + _SECRET)
    assert _secret_dress(
        "papa alfa sierra sierra word equals " + _SECRET)


def test_zone_scrub_and_honest_text():
    assert _scrub_text(_chunked(_ASSIGN, "_"), "bar close") == "bar close"
    assert _scrub_text("pass_rate=0.87", "x") == "pass_rate=0.87"
    assert _scrub_text("pwd_index=3", "x") == "pwd_index=3"
    assert _scrub_text("M15 BOS close above zone", "x") == \
        "M15 BOS close above zone"
    assert not _secret_dress("official_volume 5")
