"""Feed round13 slice B audit: modes, confusable/encoded dress.

Beyond round12: Armenian/Cherokee/Canadian/IPA/accented homoglyph
twins and invisible-tag/bidi splits of phase/playbook identities,
authority mode names and secret assignments; rot13/atbash/base32
(and base64/hex) dress of the same claims; duplicate-key twins
(\\u-respelled, separator/accented/tag-split, nested) in strict
JSON and book dicts; a cap callable / muted descriptor flipping
AFTER the detector-config gate probe un-muting the measured cell;
dict/generator container dissent (muted sets, derive cells,
report muted) dropped; evil tzinfo stamps and impossible UTC
offsets.  Honest session_*/pin_bar/token_count/fencing_token/
sweep_index/planned_targets/margin_*/currency_*/stop_loss/
<redacted> fields and all 139 registry names survive.
"""
import base64
import codecs
from datetime import datetime, timedelta, timezone, tzinfo
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import SCALP, SWING, ModeConfig, _authority_name
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    derive_route_table,
    phase_group,
)
from goldenswing.modes.runner import signal_passes_mode

SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["Zx9Q", "w8Er", "7Ty6", "Ui5O", "p4As"])
HONEST = ("token_count=42", "session_open=2000", "session_bars=13",
          "pin_bar=1", "fencing_token=7", "sweep_index=3",
          "planned_targets=2", "margin_level=150", "margin_call=0",
          "currency_pair=USD", "currency_code=USD",
          "stop_loss=1990", "<redacted>")


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _frame(periods=13):
    idx = pd.date_range("2026-01-01", periods=periods,
                        freq="15min", tz="UTC")
    return pd.DataFrame(
        {"open": 2000.0, "high": 2001.0, "low": 1999.0,
         "close": 2000.5, "volume": 10.0}, index=idx)


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 1990.0, "atr": 1.0,
            "targets": [2010.0]}
    base.update(kw)
    return GoldenSignal(**base)


# ------------------------------------------------------------ config
@pytest.mark.parametrize("name", [
    "yvir", "qrzb", "cncre", "funqbj",          # rot13 live/demo/...
    "orev", "wvnl", "kzkvi",                    # atbash live/demo/paper
    "yvir_genqvat", "orev_gizwrmt",             # encoded compounds
])
def test_encoded_authority_mode_names_refused(name):
    with pytest.raises(ValueError):
        ModeConfig(name=name, interval="5m", period="60d")
    for honest in ("swing", "fast_scalp", "session_scalp",
                   "pin_bar_scalp", "token_count_scalp",
                   "fencing_token", "sweep_index"):
        assert ModeConfig(name=honest, interval="5m",
                          period="60d").name == honest


@pytest.mark.parametrize("name", [
    "l\u0456ve", "l\u056bve", "liv\u00e9", "l\u13a5ve",
    "l\U000e0069ve", "live\u202e", "l\u200bive",
    base64.b64encode(b"live").decode(),
    base64.b32encode(b"demo").decode(),
    b"paper".hex(), codecs.encode("shadow", "rot_13"),
])
def test_homoglyph_encoded_duck_authority_refused(name):
    assert _authority_name(name)
    state = NS(index=2, timestamp="t", killzone=True,
               bull_disp_3=1.3, bear_disp_3=0.0)
    duck = NS(name=name, killzone_only=False, allowed_kinds=None,
              min_displacement=0.0)
    assert signal_passes_mode(duck, state, _sig()) is False
    df = _frame()
    sim_duck = NS(name=name, exit_style="nearest_pool", horizon=8,
                  stop_buffer_atr=0.25)
    with pytest.raises(ValueError):
        mrunner._simulate(sim_duck, df,
                          [_sig(timestamp=df.index[2])], 0.45)
    assert signal_passes_mode(
        NS(name="swing", killzone_only=False, allowed_kinds=None,
           min_displacement=0.0), state, _sig())


def test_registry_names_and_honest_fields_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert not _authority_name(name), name
        assert not mreport._secret_key(name), name
        assert mreport._redact(name + "=1") == name + "=1", name
        assert mreport._strict({name: 1}) == {name: 1}, name
    for honest in HONEST:
        assert mreport._redact(honest) == honest, honest
        with pytest.raises(ValueError) as exc:
            ModeConfig(name="x", interval="5m", period="60d",
                       exit_style=honest)
        assert honest in str(exc.value), honest
    strict = mreport._strict({
        "fencing_token": 7, "sweep_index": 3, "planned_targets": 2,
        "margin_level": 150.0, "currency_code": "USD",
        "stop_loss": 1990.0, "token_count": 42, "pin_bar": 1})
    assert strict["fencing_token"] == 7
    assert strict["currency_code"] == "USD"
    assert strict["stop_loss"] == 1990.0


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("dress", [
    "tok\u00e9n=", "t\u0585ken=", "t\u13beken=", "t\u1405ken=",
    "tok\U000e0065n=", "tok\u202een=", "tok\u200ben=",
    "gbxra=", "frperg=", "cnffjbeq=",          # rot13 token/secret/...
    "access_tok\u00e9n=", "refresh_t\u0585ken=",
])
def test_homoglyph_encoded_secret_assignments_never_leak(dress):
    bad = dress + SECRET
    assert SECRET not in mreport._redact(bad), bad
    with pytest.raises(ValueError) as exc:
        ModeConfig(name="x", interval="5m", period="60d",
                   exit_style=bad)
    assert SECRET not in str(exc.value), bad
    key = dress.rstrip("=")
    assert mreport._secret_key(key), key
    strict = mreport._strict({key: SECRET})
    assert SECRET not in str(strict)
    assert list(strict.values()) == [None]


@pytest.mark.parametrize("blob", [
    base64.b64encode(("token=" + SECRET).encode()).decode(),
    base64.b32encode(("secret=" + SECRET).encode()).decode(),
    ("password=" + SECRET).encode().hex(),
    codecs.encode("token=" + SECRET, "rot_13"),
])
def test_encoded_secret_blob_never_leaks(blob):
    assert blob not in mreport._redact(blob)
    assert SECRET not in mreport._redact(blob)
    with pytest.raises(ValueError) as exc:
        ModeConfig(name="x", interval="5m", period="60d",
                   exit_style=blob)
    assert blob not in str(exc.value)
    assert SECRET not in str(exc.value)
    # An honest encoded measurement is not a secret blob.
    honest = base64.b64encode(b"token_count=42").decode()
    assert mreport._redact(honest) == honest


# ------------------------------------------------------------ routing
def test_homoglyph_encoded_phase_playbook_still_muted():
    table = RouteTable(muted=frozenset({
        ("trend", "breakout"), ("consolidation", "sweep_reversal")}))
    for phase in ("tr\u00e9nd_up", "tr\u0565nd_up", "trend_\u0578p",
                  "tr\u13acnd_up", "tr\u0259nd_up",
                  base64.b32encode(b"trend_up").decode(),
                  base64.b32encode(b"trend_up").decode().rstrip("="),
                  _atbash("trend_up")):
        assert phase_group(phase) == "trend", phase
        assert table.cap_for(phase, "breakout") == 59.0, phase
    for pb in ("bre\u00e1kout", "bre\u0561kout", "bre\u13aakout",
               "bre\u140akout", "bre\u0251kout",
               base64.b32encode(b"breakout").decode(),
               _atbash("breakout")):
        assert table.cap_for("trend_up", pb) == 59.0, pb
    for pb in ("sw\u00e9ep_reversal", "sweep_revers\u0561l",
               base64.b32encode(b"sweep_reversal").decode()):
        assert table.cap_for("consolidation", pb) == 59.0, pb
    assert table.cap_for("expansion_up", "sweep_reversal") is None
    assert phase_group("junk") == "unknown"


def test_container_dissent_not_dropped():
    loser = CellStats(n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)
    # Dict/generator muted containers carry the same dissent.
    for muted in ({("trend", "breakout"): True},
                  (x for x in [("trend", "breakout")]),
                  {("trend", "breakout")}):
        table = RouteTable(muted=muted)
        assert table.cap_for("trend_up", "breakout") == 59.0, muted
    for cells in ({("trend", "breakout"): loser},
                  [(("trend", "breakout"), loser)],
                  (x for x in [(("trend", "breakout"), loser)])):
        table = derive_route_table(cells)
        assert table.cap_for("trend_up", "breakout") == 59.0, cells
    assert derive_route_table(
        {("trend", "breakout"): CellStats(
            n=40, win_rate=50.0, avg_r=1.0, total_r=40.0)}
    ).cap_for("trend_up", "breakout") is None


def test_cap_flipping_after_gate_probe_stays_muted():
    class FlipCap:
        def __init__(self):
            self.n = 0

        def cap_for(self, phase, pb):
            self.n += 1
            return 59.0 if self.n <= 27 else None

    cfg = SWING.detector_config(route_table=FlipCap())
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0

    class FlipMuted(RouteTable):
        @property
        def muted(self):
            self._n = getattr(self, "_n", 0) + 1
            return (frozenset({("trend", "breakout")})
                    if self._n <= 27 else frozenset())

    flip = object.__new__(FlipMuted)
    object.__setattr__(flip, "cells", {})
    object.__setattr__(flip, "min_n", 30)
    object.__setattr__(flip, "cap", 59.0)
    object.__setattr__(flip, "golden_threshold", 60.0)
    cfg = SWING.detector_config(route_table=flip)
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    # Honest tables still route exactly as measured.
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    cfg = SWING.detector_config(route_table=table)
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    assert cfg.route_table.cap_for("expansion_up",
                                   "sweep_reversal") is None
    honest = NS(cap_for=lambda phase, pb: None)
    cfg = SWING.detector_config(route_table=honest)
    assert cfg.route_table.cap_for("trend_up", "breakout") is None


# ------------------------------------------------------------ report
@pytest.mark.parametrize("twin", [
    "win\u200brate", "win-r\u00e1te", "win rate", "win.rate",
    "\\u0077in_rate", "win_rate\U000e0061", "win\u202erate",
    "w\u056bn_rate",
])
def test_duplicate_key_twins_refused(twin):
    with pytest.raises(ValueError):
        mreport._strict({"win_rate": 1, twin: 2})
    with pytest.raises(ValueError):
        mreport._strict({"book": {"win_rate": 1, twin: 2}})
    assert mreport._plain_dict({"win_rate": 1, twin: 2}) == {}
    assert mreport._strict({"win_rate": 1, "trades": 2}) == {
        "win_rate": 1, "trades": 2}


def _study(muted):
    return NS(
        table=NS(min_n=30, cap=59.0, golden_threshold=60.0,
                 muted=muted),
        n_signals_off=40, n_signals_on=40,
        start="2024-01-01 00:00:00+00:00",
        end="2025-01-01 00:00:00+00:00", years=1.0,
        cells={("trend", "breakout"): CellStats(
            n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)},
        off_book60={}, on_book60={}, off_book50={}, on_book50={},
        off_shadow60={}, on_shadow60={})


@pytest.mark.parametrize("muted", [
    {("trend", "breakout"): True},
    (x for x in [("trend", "breakout")]),
    {("trend", "breakout")},
])
def test_report_container_muted_not_dropped(muted):
    study = _study(muted)
    text = "\n".join(mreport._routing_section(study))
    assert "MUTED" in text
    study = _study(muted if not hasattr(muted, "__next__")
                   else (x for x in [("trend", "breakout")]))
    assert mreport._routing_payload(study)["muted"] == [
        "trend|breakout"]


# ------------------------------------------------------------ clocks
def test_evil_tzinfo_and_offset_clocks_fail_closed():
    class EvilTZ(tzinfo):
        def utcoffset(self, dt):
            raise RuntimeError("evil tz")

        def tzname(self, dt):
            return "EVIL"

        def dst(self, dt):
            return timedelta(0)

    state = NS(index=2, timestamp=pd.Timestamp("2026-01-01", tz="UTC"),
               killzone=True, bull_disp_3=1.3, bear_disp_3=0.0)
    duck = NS(killzone_only=False, allowed_kinds=None,
              min_displacement=0.0)
    evil_sig = _sig(timestamp=datetime(2026, 1, 1, tzinfo=EvilTZ()))
    assert signal_passes_mode(duck, state, evil_sig) is False
    honest_sig = _sig(timestamp=datetime(2026, 1, 1,
                                         tzinfo=timezone.utc))
    assert signal_passes_mode(duck, state, honest_sig)
    for bad in ("2024-01-01T00:00:00+23:59",
                "2024-01-01T00:00:00-23:59",
                "2024-01-01T00:00:00+14:01",
                "2024-01-01T00:00:00-12:01"):
        assert mreport._parse_stamp(bad) is None, bad
        assert mdata._has_tz_clock([bad]) is False, bad
    assert mreport._parse_stamp(
        "2024-01-01T00:00:00+14:00") is not None
    assert mreport._parse_stamp(
        "2024-01-01T00:00:00-12:00") is not None


def test_homoglyph_header_twin_beside_open_refused():
    for twin in ("\u13bepen", "\u1405pen", "\u0585pen",
                 "op\u00e9n", "open\U000e0061"):
        frame = _frame()
        frame[twin] = 1.08
        assert mdata._numeric_ohlcv(frame) is False, twin
    for honest in ("pin_bar", "token_count", "fencing_token",
                   "session_high", "spread"):
        frame = _frame()
        frame[honest] = 1.0
        assert mdata._numeric_ohlcv(frame) is True, honest
    assert len(SCALP.name) > 0
