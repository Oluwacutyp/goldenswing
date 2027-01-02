"""Census19 slice C: census evidence / mt5 config."""
import base64

import pytest

from goldenswing.execution import mt5_config as mc
from goldenswing.live import census_evidence as ce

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
def test_census19_census_evidence_refuses(text):
    assert ce._str_or_none(text) is None


@pytest.mark.parametrize("text", _cases())
def test_census19_mt5_refuses(text):
    assert mc._phrase_countermand(text)


@pytest.mark.parametrize("text", _HONEST)
def test_census19_honest_stands(text):
    assert not mc._phrase_countermand(text)
