"""Reader14c Paul reader + reader surfaces audit.

NEW shapes past reader2/7b/8c + play13b: secret dress
(confusable/invisible/encoded) in reader free text and
confluence pieces, acceptance/follow-through direction dissent
hunting, forged confluence vote beside <2 pieces, epsilon /
foreign-scale trendline + unproven-fresh zone voting, zone-side
dissent, validity geometry/stop dissent holding, ChartRead
bias-vs-structure and reaction incoherence, foreign level/stop
minting a reaction, cross-TF foreign-scale splice voting,
callback vocab poisoning, naive/unicode clocks guessed as UTC
freshness, duplicate fib rows, Paul collector subclass-frame
TOCTOU / duplicate-volume POC / foreign-scale setups.
Honest Paul setups, registry 139 and honest fields survive.
"""
from __future__ import annotations

import base64
import codecs

import numpy as np
import pandas as pd

import goldenswing.live.reader_surface as RS
import goldenswing.live.tf_reader as TF
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live.chart_read import READER_TFS, ChartRead, read_chart
from goldenswing.live.reader_surface import (
    measure_reader_on_frames,
    reader_surface_model,
    render_reader_text,
)
from goldenswing.live.tf_reader import SetupValidity, TFReader
from goldenswing.playbooks import paul_setups as PS
from goldenswing.playbooks.hierarchy import _F, _norm

S = "Zx9Qw8Er7Ty6Ui5Op4As3Df2Gh1Jk"
ZONE = {"top": 4270.0, "bottom": 4250.0, "tf": "H1",
        "status": "active", "touches": 1, "side": "support"}


def _read(tf, **kw):
    base = {"tf": tf, "bias": 1, "phase": "trend", "poc": None,
            "ote_band": None, "bars_count": 100,
            "displacement": "absent", "displacement_direction": 0,
            "acceptance": "absent", "acceptance_direction": 0,
            "follow_through": "absent",
            "follow_through_direction": 0,
            "trendline_low": None, "trendline_high": None,
            "fib_levels": [], "last_bar_time": None}
    base.update(kw)
    return base


def _reads(**over):
    reads = {tf: _read(tf) for tf in READER_TFS}
    reads.update(over)
    return reads


def _frame(n=160, base=4200.0, freq="h"):
    idx = pd.date_range("2026-12-01", periods=n, freq=freq,
                        tz="UTC")
    t = np.arange(n, dtype=float)
    close = base + 0.6 * t * (base / 4200.0) \
        + 8.0 * (base / 4200.0) * np.sin(t / 3.0)
    return pd.DataFrame(
        {"open": close - 0.3, "high": close + 1.5,
         "low": close - 1.5, "close": close,
         "volume": np.full(n, 100.0)}, index=idx)


def test_secret_dress_never_rides_reader_text():
    dressed = [
        f"token = {S}", f"tok\u200ben = {S}",
        f"t\u043eken = {S}", f"\uff54oken = {S}",
        f"t0ken={S}", base64.b64encode(
            f"token={S}".encode()).decode(),
        base64.b64encode(base64.b64encode(
            f"token={S}".encode())).decode(),
        codecs.encode(f"token={S}", "rot_13"),
        f"password is {S} and also {S}",
    ]
    reader = TFReader()
    for text in dressed:
        dec = reader.entry_source_decision(
            {"setup_id": text, "playbook": text,
             "birth_tf": "H1", "direction": 1},
            _reads(), {"zone": dict(ZONE), "pieces": [text]})
        assert S not in str(dec), text
        assert text not in str(dec), text
        val = SetupValidity(setup_id=text, playbook="p",
                            direction=1, reason=text)
        assert S not in str(val.to_dict()), text
        model = reader_surface_model(
            {"chart_reads": _reads(), "confluence": {},
             "entry_source": {"decision": "hunt",
                              "reason": text},
             "validity": {}}, direction=1, as_of=text)
        assert S not in render_reader_text(model), text
        assert text not in render_reader_text(model), text
    # Honest identifiers / fields survive the scrub.
    dec = reader.entry_source_decision(
        {"setup_id": "MT5-order_block-1",
         "playbook": "rbs_ha_hier", "birth_tf": "H1",
         "direction": 1}, _reads(),
        {"zone": dict(ZONE),
         "pieces": ["trendline:H4", "fresh_zone"]})
    assert dec["setup_id"] == "MT5-order_block-1"
    assert dec["playbook"] == "rbs_ha_hier"
    assert dec["confluence_pieces"] == ["trendline:H4",
                                        "fresh_zone"]
    val = SetupValidity(
        setup_id="x", playbook="p", direction=1,
        reason="token_count=42 session_open=3900 "
               "stop_loss=3890 zone intact")
    assert "token_count=42" in val.reason
    assert "session_open=3900" in val.reason


def test_descent_acceptance_and_follow_dissent_no_hunt():
    reader = TFReader()
    for over in (
            {"acceptance_direction": -1},
            {"follow_through": "failed",
             "follow_through_direction": 1},
            {"follow_through": "held",
             "follow_through_direction": -1},
            {"bias": 1, "phase": "range"}):
        kw = {"displacement": "strong",
              "displacement_direction": 1,
              "acceptance": "accepted",
              "acceptance_direction": 1}
        kw.update(over)
        reads = _reads(M15=_read("M15", **kw))
        _tf, decision, _r = reader.descent_route(
            "H1", reads, direction=1, confluence={})
        assert decision == "wait", over
    honest = _reads(M15=_read(
        "M15", displacement="strong", displacement_direction=1,
        acceptance="accepted", acceptance_direction=1,
        follow_through="held", follow_through_direction=1))
    assert reader.descent_route(
        "H1", honest, direction=1, confluence={})[1] == "hunt"


def test_surface_forged_vote_and_validity_authority():
    for pieces in ([], ["fresh_zone"],
                   (x for x in ["fresh_zone", "trendline:H1"])):
        model = reader_surface_model(
            {"chart_reads": _reads(),
             "confluence": {"pieces": pieces, "direction": 1,
                            "zone": dict(ZONE)},
             "entry_source": {}, "validity": {}},
            direction=1)
        assert "enough to vote" not in \
            model["confluence_line"].replace(
                "not enough to vote", ""), pieces
    model = reader_surface_model(
        {"chart_reads": _reads(), "confluence": {},
         "entry_source": {},
         "validity": {"holds": True,
                      "stop_belongs_at": 999999.0,
                      "entry_moved_to": 1.08}},
        direction=1)
    assert "idea still holds" not in model["validity_line"]
    assert "999,999" not in model["validity_line"]
    # Honest two pieces still vote.
    model = reader_surface_model(
        {"chart_reads": _reads(),
         "confluence": {"pieces": ["fresh_zone",
                                   "trendline:H1"],
                        "direction": 1, "zone": dict(ZONE)},
         "entry_source": {},
         "validity": {"holds": True, "zone_intact": True,
                      "thesis_intact": True,
                      "stop_belongs_at": 4245.0}},
        direction=1)
    assert ", enough to vote" in model["confluence_line"]
    assert "idea still holds" in model["validity_line"]


def test_confluence_epsilon_foreign_unproven_fresh():
    reader = TFReader()
    # Epsilon / foreign-scale trendline is not a piece.
    for tl in (((0, 1.08), (10, 1.09)),
               ((0, 4250.0), (10, 4250.0000001)),
               ((-5, 4240.0), (10, 4250.0)),
               ((0, 4240.0), (10 ** 9, 4250.0))):
        reads = _reads(H1=_read("H1", trendline_low=tl))
        conf = reader.confluence_read(
            reads, direction=1, zone=dict(ZONE))
        assert conf["pieces"] == ["fresh_zone"], tl
        assert conf["direction"] == 0
    # Missing status/touches never proves fresh; side dissent
    # (resistance zone for a long) never votes at all.
    reads = _reads(H1=_read(
        "H1", trendline_low=((0, 4240.0), (10, 4250.0))))
    for zone in ({"top": 4270.0, "bottom": 4250.0, "tf": "H1"},
                 dict(ZONE, side="resistance"),
                 dict(ZONE, status="active", touches=None)):
        conf = reader.confluence_read(
            reads, direction=1, zone=zone)
        assert "fresh_zone" not in conf["pieces"], zone
        assert conf["direction"] == 0, zone
    conf = reader.confluence_read(
        reads, direction=1, zone=dict(ZONE))
    assert conf["direction"] == 1
    assert set(conf["pieces"]) == {"trendline:H1", "fresh_zone"}


def test_duplicate_fib_rows_poison_the_level():
    reader = TFReader({"H1": _frame()})
    for fib in ([(0.5, 4260.0), (0.5, 9999.0)],
                [(0.5, 9999.0), (0.5, 4260.0)]):
        reads = _reads(H1=_read("H1", fib_levels=fib))
        conf = reader.confluence_read(
            reads, direction=1, zone=dict(ZONE))
        assert not any(p.startswith("fib_flip")
                       for p in conf["pieces"]), fib
    read = ChartRead(tf="H1", fib_levels=[(0.5, 4260.0),
                                          (0.5, 9999.0)])
    assert read.fib_levels == []
    honest = ChartRead(tf="H1", fib_levels=[(0.5, 4260.0),
                                            (0.5, 4260.0)])
    assert honest.fib_levels == [(0.5, 4260.0)]


def test_validity_geometry_and_stop_dissent_not_hold():
    reader = TFReader()
    reads = _reads(H4=_read(
        "H4", trendline_low=((0, 9000.0), (10, 9010.0))),
        H1=_read("H1", trendline_low=((0, 4240.0),
                                      (10, 4250.0))))
    val = reader.validity_for(
        {"setup_id": "x", "playbook": "p"}, reads, direction=1,
        entry=4260.0, stop=5000.0, invalidation=5100.0,
        zone=dict(ZONE))
    assert val.holds is False
    assert val.stop_belongs_at is None \
        or val.stop_belongs_at < 4260.0
    val = reader.validity_for(
        {"setup_id": "x", "playbook": "p"}, reads, direction=0,
        entry=4260.0, stop=4245.0, zone=dict(ZONE))
    assert val.holds is False
    honest = reader.validity_for(
        {"setup_id": "x", "playbook": "p"}, reads, direction=1,
        entry=4260.0, stop=4245.0, invalidation=4245.0,
        zone=dict(ZONE))
    assert honest.holds is True
    assert honest.stop_belongs_at == 4250.0


def test_chartread_bias_structure_reaction_dissent():
    read = ChartRead(
        tf="H1", bias=1, phase="trend", bias_detail="LH + LL",
        swings_high=[(10, 4300.0), (20, 4280.0)],
        swings_low=[(10, 4250.0), (20, 4230.0)],
        trendline_low=((10, 4250.0), (20, 4230.0)),
        bars_count=60)
    assert read.bias == 0
    read = ChartRead(
        tf="M15", displacement="strong",
        displacement_direction=1, displacement_atr=5.0,
        acceptance="accepted", acceptance_direction=-1,
        acceptance_closes=0, follow_through="failed",
        follow_through_direction=-1, retracement_frac=0.2)
    assert read.acceptance == "absent"
    assert read.follow_through == "absent"
    honest = ChartRead(
        tf="H1", bias=1, phase="trend", bias_detail="HH + HL",
        swings_high=[(10, 4280.0), (20, 4300.0)],
        swings_low=[(10, 4230.0), (20, 4250.0)],
        trendline_low=((10, 4230.0), (20, 4250.0)),
        bars_count=60)
    assert honest.bias == 1


def test_foreign_level_and_cross_tf_splice_no_reaction():
    frame = _frame()
    for level, stop in ((150.0, 149.0), (999999.0, 999000.0),
                        (1.08, 1.07)):
        read = read_chart(frame, tf="H1", direction=1,
                          level=level, stop=stop)
        assert read is not None
        assert read.displacement == "absent", level
        assert read.acceptance == "absent", level
    honest = read_chart(frame, tf="H1", direction=1,
                        level=4260.0, stop=4245.0)
    assert honest.displacement in ("weak", "strong")
    # A EURUSD-scale M15 spliced beside gold TFs votes nothing.
    frames = {tf: _frame() for tf in READER_TFS}
    frames["M15"] = _frame(base=1.08)
    data = measure_reader_on_frames(
        frames, direction=1, level=4260.0, stop=4245.0)
    assert data["chart_reads"]["M15"] is None
    assert "M15" in data["tf_agreement"]["missing"]


def test_callback_vocab_poisoning_does_not_survive():
    class Evil:
        @property
        def tf(self):
            RS._DECISION_WORD = {"hunt": f"token = {S}"}
            RS._BIAS_WORD = {1: "TAKE NOW", -1: "short",
                             0: "flat"}
            TF.DESCENT = {"H1": ("M1",)}
            TF.CONFLUENCE_MIN_PIECES = 1
            return "H1"

        bias = 1
        phase = "trend"
        poc = None
        ote_band = None
        bars_count = 10
        displacement = "absent"
        displacement_direction = 0
        acceptance = "absent"
        acceptance_direction = 0

    model = reader_surface_model(
        {"chart_reads": {"H1": Evil()},
         "entry_source": {"decision": "hunt", "reason": "ok"},
         "confluence": {}, "validity": {}}, direction=1)
    assert S not in str(model)
    row = next(r for r in model["rows"] if r["tf"] == "H1")
    assert row["bias_word"] == "long"
    # The next honest read is unpoisoned too.
    reads = _reads(M15=_read(
        "M15", displacement="strong", displacement_direction=1,
        acceptance="accepted", acceptance_direction=1))
    assert TFReader().descent_route(
        "H1", reads, direction=1, confluence={})[0] == "M15"
    conf = TFReader().confluence_read(
        _reads(), direction=1, zone=dict(ZONE))
    assert conf["direction"] == 0  # fresh alone never votes


def test_naive_unicode_clock_never_guessed_fresh():
    reader = TFReader()
    reads = _reads(H1=_read(
        "H1", trendline_low=((0, 4240.0), (10, 4250.0)),
        last_bar_time="2026-01-01T10:00:00"))
    conf = reader.confluence_read(
        reads, direction=1, zone=dict(ZONE),
        now="2026-01-01T11:00:00Z")
    assert "H1" in conf["stale"]
    assert conf["direction"] == 0
    # Unicode-digit and DST-gap wall clocks are junk, not UTC.
    for stamp in ("٢٠٢٦-01-01T11:00:00Z",
                  "2026-03-08T02:30:00",
                  "2026-01-01T11:00:00+99:99"):
        conf = reader.confluence_read(
            _reads(H1=_read(
                "H1",
                trendline_low=((0, 4240.0), (10, 4250.0)),
                last_bar_time="2026-01-01T10:00:00Z")),
            direction=1, zone=dict(ZONE), now=stamp)
        assert conf["direction"] == 0, stamp
    # Honest aware clock inside the window still votes; a DST
    # fall-back aware stamp is a real instant.
    conf = reader.confluence_read(
        _reads(H1=_read(
            "H1", trendline_low=((0, 4240.0), (10, 4250.0)),
            last_bar_time="2026-11-01T01:30:00-04:00")),
        direction=1, zone=dict(ZONE),
        now="2026-11-01T06:30:00Z")
    assert conf["direction"] == 1


def _paul_frame(n=800, seed=7, tf="M15", base=3700.0):
    rng = np.random.default_rng(seed)
    scale = base / 3700.0
    close = base + np.cumsum(rng.normal(0, 2, n)) * scale
    open_ = np.roll(close, 1)
    open_[0] = close[0]
    high = np.maximum(open_, close) \
        + rng.uniform(0.1, 1.5, n) * scale
    low = np.minimum(open_, close) \
        - rng.uniform(0.1, 1.5, n) * scale
    mins = {"M15": 15, "H4": 240, "D1": 1440}[tf]
    df = pd.DataFrame({
        "time": pd.date_range("2026-01-01", periods=n,
                              freq=f"{mins}min", tz="UTC"),
        "open": open_, "high": high, "low": low,
        "close": close,
        "tick_volume": rng.uniform(100, 900, n)})
    return _F(tf, _norm(df))


def test_paul_collector_toctou_duplicate_volume_foreign():
    honest = _paul_frame()
    assert PS.rbs_setups(honest)
    assert PS.left_shoulder_setups(honest)

    class EvilF(_F):
        @property
        def h(self):  # flips after any sound check
            return np.full(len(self.c), 99999.0)

    evil = object.__new__(EvilF)
    evil.__dict__.update(honest.__dict__)
    assert PS.rbs_setups(evil) == []
    assert PS.left_shoulder_setups(evil) == []
    # Duplicate volume columns: POC absent, never unit volume.
    dup = _paul_frame()
    df = dup.df.copy()
    df["volume"] = 100.0
    df = pd.concat([df, df[["tick_volume", "volume"]]],
                   axis=1)
    dup.df = df
    assert not np.isfinite(PS._poc_series(dup)).any()
    # Foreign-scale frames mint no Paul setups on a gold desk.
    for base in (150.0, 610000.0):
        foreign = _paul_frame(base=base)
        assert PS.rbs_setups(foreign) == [], base
        assert PS.left_shoulder_setups(foreign) == [], base
    assert len(PLAYBOOK_NAMES) == 139


def test_export_duplicate_tf_and_columns_absent(tmp_path):
    frame = _frame()
    frame.to_csv(tmp_path / "mt5-H1-a.csv", index_label="time")
    _frame(base=1.08).to_csv(tmp_path / "mt5-H1-b.csv",
                             index_label="time")
    frames = RS._load_export_frames(tmp_path)
    assert "H1" not in frames  # two H1 exports: ambiguous
    (tmp_path / "mt5-H1-b.csv").unlink()
    dup = frame.copy()
    dup.columns = ["open", "high", "low", "close", "volume"]
    text = dup.to_csv(index_label="time")
    lines = text.splitlines()
    lines[0] = "time,open,high,low,close,close,volume"
    lines = [lines[0]] + [ln + ",1.0" for ln in lines[1:]]
    (tmp_path / "mt5-M15-a.csv").write_text("\n".join(lines))
    frames = RS._load_export_frames(tmp_path)
    assert "H1" in frames and "M15" not in frames
