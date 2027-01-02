"""Census19 slice A: registry / census reads / stale.

Round18 closed authority-18 + mixed ~*# dress.  Gaps
probed on 653194b9: authority-19 synonyms beside census
stems, new ^%&/+?@ seams chunked around encoded bodies
and dressed secret assignments read clean in registry,
census-read and stale-guard judges.  Honest telemetry
and all 139 registry names stand.
"""
import base64

import pytest
import test_stale_numbers as stale

from goldenswing.execution import census_reads as CR
from goldenswing.execution import playbook_registry as R
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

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
def test_census19_registry_and_reads_refuse(text):
    assert R._phrase_dissent(text) or \
        R._secret_dressed(text)
    assert CR._dress_claim(text)


@pytest.mark.parametrize("text", _cases())
def test_census19_stale_variants_refuse(text):
    assert any(p in v for v in stale._variants(text)
               for p in ("refused", "password"))


@pytest.mark.parametrize("text", _HONEST)
def test_census19_honest_stands(text):
    assert not R._phrase_dissent(text)
    assert not CR._dress_claim(text)


def test_census19_registry_139_clean():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not R._phrase_dissent(spec.name)
        assert not CR._dress_claim(spec.name)
