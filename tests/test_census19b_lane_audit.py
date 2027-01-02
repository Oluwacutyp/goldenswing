"""Census19 slice B: state_io / evidence surface."""
import base64

import pytest

from goldenswing import state_io as sio
from goldenswing.charts import evidence_surface as es

_AUTH19 = ("mandated", "commissioned", "inaugurated",
           "proclaimed", "chartered", "credentialed",
           "legitimized", "legitimised", "conclusive",
           "irrevocable", "binding", "sovereign",
           "supreme", "imperial", "consecrated",
           "sanctified", "empowered", "designated",
           "appointed", "declared", "hallowed",
           "exalted", "entrusted", "delegated")
_STEMS = ("count", "registry", "roster", "total",
          "identity", "census", "playbooks", "names",
          "voting", "recorded", "ok", "filled",
          "healthy", "demo", "connected", "live")
_SECRET = "hunter" + "2secret" + "x9"
_HONEST = ("pass_rate=0.87", "pwd_index=3",
           "token_count=42", "true_range=1.2",
           "real_volume=5", "official_volume=5",
           "sealed_volume=5", "registered_agent",
           "xn--mnchen-3ya", "session_open",
           "mandated_volume=5", "supreme_session",
           "sovereign_range=1.2", "binding_agent",
           "chartered_pattern", "commissioned_envelope",
           "declared_volume=5", "mandated volume held",
           "supreme session note", "census ok",
           "count 139 recorded")


def _mixed(t, seps=("^", "%", "&"), k=2):
    out = []
    for i in range(0, len(t), k):
        out.append(t[i:i + k])
        if i + k < len(t):
            out.append(seps[(i // k) % len(seps)])
    return "".join(out)


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _cases():
    out = []
    for a in _AUTH19:
        for s in _STEMS:
            out.append(f"{a}_{s}")
        out += [f"{a}census", f"{a} census held",
                a + "Census", f"census_{a}",
                f"{a}_pass=" + _SECRET]
    out += [
        _mixed(_b64("mandated")) + "_census",
        "mandated_" + _mixed(_b64("census"),
                             ("+", "?", "@")),
        "mandated_" + _mixed(_b64("count")),
        _mixed(_b64("pass=" + _SECRET)),
        _mixed(_b64("pass=" + _SECRET), ("+", "?", "@")),
        "tokne=" + _SECRET,
        "txoxkxexn=" + _SECRET,
    ]
    return out



@pytest.mark.parametrize("text", _cases())
def test_census19_state_io_refuses(text):
    assert sio._forged15_text(text) or \
        sio._dress14_secret_or_dissent(text) or \
        sio.secret_bearing(text)


@pytest.mark.parametrize("text", _cases())
def test_census19_evidence_refuses(text):
    assert es._phrase12(text) or es._dressed14(text)


@pytest.mark.parametrize("text", _HONEST)
def test_census19_honest_stands(text):
    assert not es._phrase12(text)
    assert not es._dressed14(text)
