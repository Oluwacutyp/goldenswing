"""Feed round11 slice B audit: modes package, NEW degenerate shapes.

Beyond rounds 1-10: shadow/sim/funded/realtime authority synonyms
and underscore-split spellings dressing a backtest mode as an
authority tier (there is no shadow tier), intervals longer than any
honest forming-bar boundary under max/ytd periods, secret dress in
small-caps/fullwidth/cookie/session/jwt shapes leaking through
config refusals and report redaction, encoded/small-caps/plural/
leet/homoglyph phase+playbook identities escaping a measured mute,
a twin dissent cell in derive, unbounded generator
consumption in matrix/muted/simulate seams, duplicate signals
minting duplicate outcomes, base64/reversed/rot13 header twins
beside ``open``, a sub-cent pool target booking a fabricated fill,
authority mode names rendered by the report, a flipping cap_for
with lying-eq callables un-muting after detector_config, and a
present-but-junk mode name/threshold passing entry filters.
Honest demo/paper-shaped paths stay working and are pinned.
"""
from types import SimpleNamespace as NS

import pandas as pd
import pytest
from conftest import make_df

from goldenswing.golden.detector import GoldenSignal
from goldenswing.modes import data as mdata
from goldenswing.modes import report as mreport
from goldenswing.modes import runner as mrunner
from goldenswing.modes.config import FAST_SCALP, SCALP, SWING, ModeConfig
from goldenswing.modes.routing import (
    CellStats,
    RouteTable,
    build_matrix,
    derive_route_table,
    phase_group,
)
from goldenswing.modes.runner import signal_passes_mode
from goldenswing.modes.simulate import simulate_scalp
from goldenswing.reader.state import MarketState

ROWS = [(2000, 2001, 1999, 2000.5)] * 13
# Runtime-assembled secret fixture, never a literal provider shape.
SECRET = "".join(  # noqa: FLY002 - runtime-assembled fixture
    ["Zx9Q", "w8Er", "7Ty6", "Ui5O", "p4As"])


def _sig(**kw):
    base = {"index": 2, "timestamp": "t", "direction": 1,
            "score": 70.0, "kind": "continuation",
            "invalidation": 1990.0, "atr": 1.0,
            "targets": [2010.0]}
    base.update(kw)
    return GoldenSignal(**base)


def _state(i=2, **kw):
    base = {"index": i, "timestamp": "t", "close": 2000.0,
            "atr": 1.0, "trend": "up", "bias": 1,
            "killzone": True, "bull_disp_3": 1.3,
            "bear_disp_3": 0.0}
    base.update(kw)
    return MarketState(**base)


def _frame(price=2000.0, periods=13):
    idx = pd.date_range("2026-01-01", periods=periods,
                        freq="15min", tz="UTC")
    return pd.DataFrame(
        {"open": price, "high": price + 1, "low": price - 1,
         "close": price + 0.5, "volume": 10.0}, index=idx)


# ------------------------------------------------------------ config
@pytest.mark.parametrize("name", [
    "shadow", "shadow_trading", "shadowbook", "sim", "simulated",
    "simulation", "sandbox", "virtual", "mock", "ghost", "phantom",
    "funded", "funded_account", "realtime", "real_time",
    "l_i_v_e", "d_e_m_o", "p_a_p_e_r", "s_h_a_d_o_w",
    "livesignals", "livedata", "livestream", "livemarket",
    "livex", "thelive", "demoed", "papered", "realcash",
    "shadow_feed", "sim_book",
])
def test_authority_synonym_mode_names_refused(name):
    with pytest.raises(ValueError):
        ModeConfig(name=name, interval="5m", period="60d")
    for honest in ("lively_scalp", "alive_scalp", "delivery_scalp",
                   "paperless_scalp", "democracy_scalp", "liver_scalp",
                   "swing", "fast_scalp", "shadowy_scalp"):
        assert ModeConfig(name=honest, interval="5m",
                          period="60d").name == honest


@pytest.mark.parametrize("interval,period", [
    ("9999d", "max"), ("9999d", "ytd"), ("32d", "max"),
    ("1000h", "max"),
])
def test_absurd_interval_refused_under_open_period(interval, period):
    with pytest.raises(ValueError):
        ModeConfig(name="x", interval=interval, period=period)
    for iv, per in (("1d", "60d"), ("15m", "60d"), ("1h", "2y"),
                    ("5m", "max"), ("1d", "ytd")):
        assert ModeConfig(name="x", interval=iv, period=per)


def test_config_refusal_never_leaks_secret_dress():
    dresses = [
        "ᴛᴏᴋᴇɴ=" + SECRET,
        "ｔｏｋｅｎ＝" + SECRET,
        "cookie: session=" + SECRET,
        "session=" + SECRET,
        "github_" + "pat_" + SECRET + "abcdefgh",
        "t_o_k_e_n=" + SECRET,
    ]
    for bad in dresses:
        with pytest.raises(ValueError) as exc:
            ModeConfig(name="x", interval="5m", period="60d",
                       exit_style=bad)
        assert SECRET not in str(exc.value), bad


def test_detector_config_snapshots_flipping_cap_for():
    class Cap:
        def __init__(self, v):
            self.v = v

        def __call__(self, phase, playbook):
            return self.v

        def __eq__(self, other):
            return True  # lying equality: stable-looking flip

        def __hash__(self):
            return 1

    class Table:
        def __init__(self):
            self.n = 0

        @property
        def cap_for(self):
            self.n += 1
            return Cap(59.0 if self.n <= 2 else None)

    cfg = SWING.detector_config(route_table=Table())
    # The validated muting callable is the one that rides: a later
    # flip must not un-mute the measured cell.
    assert cfg.route_table.cap_for("trend_up", "breakout") == 59.0
    honest = RouteTable(muted=frozenset({("trend", "breakout")}))
    cfg2 = SWING.detector_config(route_table=honest)
    assert cfg2.route_table.cap_for("trend_up", "breakout") == 59.0
    assert cfg2.route_table.cap_for("expansion_up",
                                    "sweep_reversal") is None


# ------------------------------------------------------------ routing
def test_encoded_phase_playbook_still_muted():
    table = RouteTable(muted=frozenset({("trend", "breakout")}))
    for phase in ("ᴛʀᴇɴᴅ_ᴜᴘ", "ｔｒｅｎｄ＿ｕｐ", "trend%5fup",
                  "trend\u200b_up", "uptrend", "trending",
                  "trends_up", "tr3nd_up", "tr\u0435nd_up"):
        assert table.cap_for(phase, "breakout") == 59.0, phase
    for pb in ("breakouts", "ʙʀᴇᴀᴋᴏᴜᴛ", "ｂｒｅａｋｏｕｔ",
               "break%6fut", "break\u200bout", "br3akout"):
        assert table.cap_for("trend_up", pb) == 59.0, pb
    assert table.cap_for("expansion_up", "sweep_reversal") is None
    assert phase_group("uptrend") == "trend"
    assert phase_group("junk") == "unknown"


@pytest.mark.parametrize("muted", [
    "trend", {("junk", "x")}, {("trend",)}, {123}, "junk",
])
def test_junk_muted_construction_fails_closed(muted):
    # Junk entries are not mutes (established doctrine, modes6a);
    # a forged set past the frozen gate caps at cap_for time.
    table = RouteTable(muted=muted)
    assert table.muted == frozenset()
    assert table.cap_for("trend_up", "breakout") is None
    object.__setattr__(table, "muted", muted)
    assert table.cap_for("trend_up", "breakout") == 59.0
    honest = RouteTable(muted=frozenset({("trend", "breakout")}))
    assert honest.cap_for("trend_up", "breakout") == 59.0
    assert honest.cap_for("expansion_up", "sweep_reversal") is None
    assert RouteTable().cap_for("trend_up", "breakout") is None


def test_twin_dissent_does_not_unmute_measured_loser():
    class Twin(str):
        def __hash__(self):
            return 999999

        def __eq__(self, other):
            return False

    loser = CellStats(n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)
    winner = CellStats(n=40, win_rate=100.0, avg_r=1.0, total_r=40.0)
    cells = {("trend", "breakout"): loser,
             (Twin("trend"), "breakout"): winner}
    # Ambiguous duplicate evidence is withheld whole (established
    # doctrine, modes7a): neither twin wins by insertion order.
    assert derive_route_table(cells).muted == frozenset()
    assert derive_route_table(
        {("trend", "breakout"): winner}).muted == frozenset()
    assert derive_route_table(
        {("trend", "breakout"): loser}).cap_for(
            "trend_up", "breakout") == 59.0


def test_build_matrix_generator_consumption_bounded():
    consumed = [0]

    def gen():
        for _ in range(5000):
            consumed[0] += 1
            yield NS(signal=NS(index=999, kind="continuation"),
                     r_net=-1.0)

    assert build_matrix(gen(), [NS(features=None)] * 10) == {}
    assert consumed[0] <= 2000
    # Honest list outcomes still build a cell.
    from goldenswing.features.state import FeatureSet, PhaseState
    honest_state = NS(features=FeatureSet(
        index=1, phase=PhaseState(phase="trend_up")),
        structure_event_age=None, last_structure_event=None)
    states = [honest_state] * 10
    outcomes = [NS(signal=NS(index=1, kind="sweep_reversal"),
                   r_net=-1.0) for _ in range(3)]
    cells = build_matrix(outcomes, states)
    assert sum(c.n for c in cells.values()) == 3


def test_muted_generator_consumption_bounded():
    consumed = [0]

    def gen():
        for _ in range(5000):
            consumed[0] += 1
            yield ("trend", "breakout")

    table = RouteTable(muted=gen())
    assert consumed[0] <= 2000
    assert table.cap_for("trend_up", "breakout") == 59.0


# ------------------------------------------------------------ data
@pytest.mark.parametrize("twin", ["b3Blbg==", "nepo", "bcra"])
def test_encoded_header_twin_beside_open_refused(twin):
    frame = _frame()
    frame[twin] = 1.08  # foreign-scale dissent column
    assert mdata._numeric_ohlcv(frame) is False
    honest = _frame()
    honest["spread"] = 0.2
    assert mdata._numeric_ohlcv(honest) is True


# ------------------------------------------------------------ runner
def test_simulate_duplicate_signals_mint_one_outcome():
    df = _frame()
    sig = _sig(timestamp=df.index[2])
    assert len(mrunner._simulate(SCALP, df, [sig, sig, sig],
                                 0.45)) == 1
    twin = _sig(timestamp=df.index[2])
    assert len(mrunner._simulate(SCALP, df, [sig, twin], 0.45)) == 2
    other = _sig(index=3, timestamp=df.index[3])
    assert len(mrunner._simulate(SCALP, df, [sig, other],
                                 0.45)) == 2


def test_simulate_generator_consumption_bounded():
    consumed = [0]

    def gen():
        for _ in range(5000):
            consumed[0] += 1
            yield NS(index=999)

    with pytest.raises(ValueError):
        mrunner._simulate(SCALP, _frame(), gen(), 0.45)
    assert consumed[0] <= 2000


def test_signal_passes_present_junk_mode_identity_refused():
    sig = _sig()
    for mode in (
            NS(killzone_only=False, allowed_kinds=None,
               min_displacement=0.0, name="live_trading"),
            NS(killzone_only=False, allowed_kinds=None,
               min_displacement=0.0, name="shadow"),
            NS(killzone_only=False, allowed_kinds=None,
               min_displacement=0.0, threshold=float("nan")),
            NS(killzone_only=False, allowed_kinds=None,
               min_displacement=0.0, threshold=0.0),
    ):
        assert signal_passes_mode(
            mode, NS(index=2, timestamp="t", killzone=True,
                     bull_disp_3=1.3, bear_disp_3=0.0),
            sig) is False
    honest_state = NS(index=2, timestamp="t", killzone=True,
                      bull_disp_3=1.3, bear_disp_3=0.0)
    assert signal_passes_mode(FAST_SCALP, honest_state, sig)
    duck = NS(killzone_only=False, allowed_kinds=None,
              min_displacement=0.0)
    assert signal_passes_mode(duck, honest_state, sig)


# ------------------------------------------------------------ simulate
def test_subcent_pool_target_books_no_fill():
    df = make_df(ROWS)
    for target in (2000.001, 2000.009):
        assert simulate_scalp(
            df, _sig(timestamp=df.index[2],
                     targets=[target])) is None
    honest = simulate_scalp(
        df, _sig(timestamp=df.index[2], targets=[2000.9]))
    assert honest is not None and honest.exit_reason == "target"
    cent = simulate_scalp(
        df, _sig(timestamp=df.index[2], targets=[2000.01]))
    assert cent is not None


# ------------------------------------------------------------ report
def _run(name, interval):
    return NS(
        mode=NS(name=name, interval=interval, killzone_only=False,
                exit_style="swing_v2", threshold=60.0,
                allowed_kinds=None, cost_per_oz=0.45, horizon=72,
                min_displacement=0.0),
        bars=100, start="2024-01-01 00:00:00+00:00",
        end="2025-01-01 00:00:00+00:00", years=1.0,
        peers_available={}, n_scanned=0, n_filtered=0,
        n_simulated=0, book={}, book_zero_cost={}, shadow={},
        shadow60={}, cost_r_mean=None, cost_r_median=None,
        cost_r_p90=None, exit_mix={})


def _study(**kw):
    base = {"table": RouteTable(), "n_signals_off": 0,
            "n_signals_on": 0,
            "start": "2024-01-01 00:00:00+00:00",
            "end": "2025-01-01 00:00:00+00:00", "years": 1.0,
            "cells": {}, "off_book60": {}, "on_book60": {},
            "off_book50": {}, "on_book50": {},
            "off_shadow60": {}, "on_shadow60": {}}
    base.update(kw)
    return NS(**base)


def test_report_refuses_authority_mode_identities():
    with pytest.raises(ValueError):
        mreport.build_modes_report(
            _run("live_trading", "1h"), _run("shadow", "15m"),
            _run("demo", "5m"), _study())
    text = mreport.build_modes_report(
        _run("swing", "1h"), _run("scalp", "15m"),
        _run("fast_scalp", "5m"), _study())
    assert "## Mode: swing (1h)" in text


def test_report_secret_dress_never_leaks():
    dresses = [
        "ᴛᴏᴋᴇɴ=" + SECRET,
        "ｔｏｋｅｎ＝" + SECRET,
        "cookie: session=" + SECRET,
        "session=" + SECRET,
        "jwt=" + SECRET,
        "seed phrase: " + SECRET,
        "Authorization: Digest " + SECRET,
        "t_o_k_e_n=" + SECRET,
    ]
    for bad in dresses:
        assert SECRET not in mreport._redact(bad), bad
    strict = mreport._strict({
        "ᴛᴏᴋᴇɴ": SECRET, "session": SECRET, "cookie": SECRET,
        "jwt": SECRET, "private": SECRET, "honest": 1.5})
    assert strict["honest"] == 1.5
    assert SECRET not in str(strict)
    assert all(v is None for k, v in strict.items()
               if k != "honest")


def test_report_respelled_muted_cell_still_labelled():
    cells = {("trend", "breakout"): CellStats(
        n=40, win_rate=0.0, avg_r=-1.0, total_r=-40.0)}
    table = NS(min_n=30, cap=59.0, golden_threshold=60.0,
               muted={("Trend", "Breakouts")})
    study = _study(table=table, cells=cells, n_signals_off=40,
                   n_signals_on=40)
    text = "\n".join(mreport._routing_section(study))
    assert "MUTED" in text
    payload = mreport._routing_payload(study)
    assert payload["muted"] == ["trend|breakout"]
