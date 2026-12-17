"""Intel6a audit: lying subclasses/containers, respelled vocabulary,
bundle/outcome coherence, corrupt-bar replay compression, forming-bar
candidates, symlink/FIFO file seams, composed multi-TF rehearsal.
Degenerate inputs fail closed; underlying values, never the lie."""
import os
import threading
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.intelligence import bundle as B
from goldenswing.intelligence import charts as C
from goldenswing.intelligence import data as D
from goldenswing.intelligence import playbooks as P
from goldenswing.intelligence import relationships as R
from goldenswing.intelligence import roles
from goldenswing.intelligence import setup as S
from goldenswing.intelligence import simulate as SIM
from goldenswing.intelligence import situation as SIT
from goldenswing.intelligence import timeframe as T

AS_OF = pd.Timestamp("2026-06-01 12:00", tz="UTC")
RM = roles.TimeframeRoleMap("H4", "M5", "M15", "M5", "M5", "M5",
                            "M5", "30-120m")


def frame(n=80, tfmin=5, base=4000.0, step=1.0, end=None):
    end = end or (AS_OF - pd.Timedelta(minutes=tfmin))
    idx = pd.date_range(end=end, periods=n, freq=f"{tfmin}min",
                        tz="UTC")
    c = base + step * np.arange(n)
    return pd.DataFrame({"open": c, "high": c + 2, "low": c - 2,
                         "close": c + 0.5, "volume": 10.0}, index=idx)


def bar(ts, o, h, lo, c):
    return pd.DataFrame({"open": [o], "high": [h], "low": [lo],
                         "close": [c], "volume": [10.0]},
                        index=pd.DatetimeIndex([ts]))


def mksetup(**kw):
    d = {"setup_id": "s1", "playbook": "qm_m5",
         "playbook_version": "v1", "direction": 1, "entry": 4000.0,
         "stop": 3990.0, "targets": [4020.0], "role_map": RM,
         "formed_ts": AS_OF - pd.Timedelta(minutes=30)}
    d.update(kw)
    return S.Setup(**d)


def state(tf="H4", symbol="XAUUSD", structure="uptrend",
          last_close=4000.0):
    # On-grid last bar (intel9b pin: a D1 stamped midday).
    dur = D.TF_MINUTES[tf]
    epoch = int(AS_OF.timestamp()) // (dur * 60) * (dur * 60)
    last = pd.Timestamp(epoch, unit="s", tz="UTC") \
        - pd.Timedelta(minutes=dur)
    return T.TimeframeState(
        symbol=symbol, timeframe=tf, as_of=AS_OF,
        last_close_ts=last,
        last_close=last_close, structure=structure, regime="trend",
        atr=5.0, n_bars=100, data_quality="ok", source="x",
        provenance="y")


# ------------------------------------------------------- lying scalars
class LyingFloat(float):
    """Underlying 1.0, __float__ claims 4000."""
    def __new__(cls):
        return float.__new__(cls, 1.0)

    def __float__(self):
        return 4000.0


class LyingInt(int):
    def __new__(cls):
        return int.__new__(cls, -1)

    def __float__(self):
        return 4000.0

    def __int__(self):
        return 1


class FlipIndex:
    """No underlying integer at all; __index__ invents a side."""
    def __index__(self):
        return 1


class LyingStr(str):
    """Underlying evil text, __eq__/__hash__ claim ``target``."""
    def __new__(cls, underlying, target):
        obj = str.__new__(cls, underlying)
        obj._target = target
        return obj

    def __eq__(self, other):
        return other == self._target or str.__eq__(self, other)

    def __hash__(self):
        return hash(self._target)


def test_lying_scalars_never_mint_prices_or_sides():
    assert D.finite_number(LyingFloat()) == 1.0
    assert D.finite_number(LyingInt()) == -1.0
    assert D.exact_int(LyingInt(), -1, 1) == -1
    assert D.exact_int(FlipIndex(), -1, 1) is None
    with pytest.raises(ValueError):
        mksetup(direction=FlipIndex())
    # Entry underlying is 1.0, not the claimed 4000: geometry refuses.
    with pytest.raises(ValueError):
        mksetup(entry=LyingFloat())
    # A lying confidence is its underlying value, never the claim.
    rel = R.Relationship(
        kind="alignment", from_tf="H4", to_tf="M5",
        description="d", evidence="e",
        confidence=LyingFloat(), timestamp=AS_OF)
    assert rel.confidence == 1.0 and type(rel.confidence) is float


def test_lying_and_respelled_vocabulary_never_passes():
    assert not D.valid_tf(LyingStr("W1-EVIL", "M5"))
    assert not D.valid_tf("Ｍ５")          # fullwidth respelling
    assert not D.valid_tf("M5\u200b")      # zero-width suffix
    with pytest.raises(ValueError):
        roles.TimeframeRoleMap(
            "H4", LyingStr("W1", "M5"), "M15", "M5", "M5", "M5",
            "M5", "30-120m")
    with pytest.raises(ValueError):
        T.TimeframeState(
            symbol="XAUUSD", timeframe="M5", as_of=AS_OF,
            last_close_ts=AS_OF, last_close=4000.0,
            structure=LyingStr("moon", "uptrend"), regime="trend",
            atr=5.0, n_bars=100, data_quality="ok")
    with pytest.raises(ValueError):
        C.Overlay(kind=LyingStr("moon", "entry"), timestamp=AS_OF,
                  price=4000.0, label="e", source="s")
    with pytest.raises(ValueError):
        SIM.SimulatedOutcome(
            True, 4000.0, AS_OF, LyingStr("moon", "target"),
            4020.0, AS_OF, 2.0, 1)
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="qm_m5", status=LyingStr("moon", "no_signal"),
            role_map=None)
    # Respelled instants are not instants (fullwidth/Arabic digits).
    for junk in ("２０２６-06-01T12:00:00Z",
                 "٢٠٢٦-06-01T12:00:00Z"):
        with pytest.raises(ValueError):
            D.to_utc(junk)
    candle = {"ts": "２０２６-06-01T11:55:00+00:00", "open": 4000.0,
              "high": 4001.0, "low": 3999.0, "close": 4000.5,
              "volume": 10.0}
    with pytest.raises(ValueError):
        C.ChartSpec("M5", AS_OF, candles=[candle], title="t")
    # Bidi-override / format characters never render as a label.
    with pytest.raises(ValueError):
        C.Overlay(kind="entry", timestamp=AS_OF, price=4000.0,
                  label="entry\u202e004", source="s")


def test_sound_bars_column_labels_are_plain_underlying():
    idx = pd.date_range(end=AS_OF, periods=3, freq="5min", tz="UTC")
    df = pd.DataFrame(
        {LyingStr("evil_open", "open"): [4000.0] * 3,
         LyingStr("evil_high", "high"): [4001.0] * 3,
         LyingStr("evil_low", "low"): [3999.0] * 3,
         LyingStr("evil_close", "close"): [4000.0] * 3,
         "volume": [1.0] * 3}, index=idx)
    assert len(D.sound_bars(df)) == 0


# --------------------------------------------------- lying containers
class LyingDict(dict):
    """Underlying empty; get/items/contains/len invent content."""
    def __init__(self, invented):
        super().__init__()
        self._invented = invented

    def get(self, key, default=None):
        return self._invented.get(key, default)

    def items(self):
        return self._invented.items()

    def keys(self):
        return self._invented.keys()

    def __contains__(self, key):
        return key in self._invented

    def __len__(self):
        return len(self._invented)

    def __iter__(self):
        return iter(self._invented)


class LyingList(list):
    """Underlying junk; iteration invents sound content."""
    def __init__(self, underlying, invented):
        super().__init__(underlying)
        self._invented = invented

    def __iter__(self):
        return iter(self._invented)

    def __len__(self):
        return len(self._invented)


def test_lying_containers_read_underlying_only():
    invented = {"M5": frame()}
    st = T.get_timeframe_snapshot(
        "XAUUSD", "M5", AS_OF, LyingDict(invented))
    assert st.data_quality == "missing" and st.n_bars == 0
    sit = SIT.situation_from_slice({}, LyingDict(invented), AS_OF)
    assert sit["per_tf"] == {}
    rel = R.explain_relationships(LyingDict(
        {"H4": state("H4"), "M5": state("M5")}))
    assert rel.relationships == []
    # Targets: underlying [1.0] is not a target, however iteration lies.
    with pytest.raises(ValueError):
        mksetup(targets=LyingList([1.0], [4020.0]))
    # Candle dict: underlying junk, get() invents a sound candle.
    good = {"ts": "2026-06-01T11:55:00+00:00", "open": 4000.0,
            "high": 4001.0, "low": 3999.0, "close": 4000.5,
            "volume": 10.0}
    with pytest.raises(ValueError):
        C.ChartSpec("M5", AS_OF,
                    candles=[LyingDict(good)], title="t")
    with pytest.raises(ValueError):
        C.ChartSpec("M5", AS_OF, candles=LyingList([{"ts": "junk"}], [good]),
                    title="t")
    # Extra candle keys are stripped, never serialized beside
    # the bar as a fabricated verdict.
    spec = C.ChartSpec("M5", AS_OF,
                       candles=[dict(good, verdict="TAKE")],
                       title="t")
    assert "verdict" not in spec.as_dict()["candles"][0]
    # Requested analyses: underlying name is evil, eq claims structure.
    with pytest.raises(ValueError):
        T.evaluate_timeframe(
            "XAUUSD", "M5", AS_OF,
            requested_analyses=[LyingStr("evil", "structure")],
            frames={"M5": frame()})


# ---------------------------------------------- simulate / outcome
def test_simulate_corrupt_replay_bar_never_compresses_to_target():
    closed = frame(6, 5, base=4010.0, step=0)
    fwd = pd.concat([
        bar(AS_OF, 4005, 4006, 3999, 4004),
        # Corrupt bar where the stop would hit: dropped by
        # sound_bars, it must not compress time into the target.
        bar(AS_OF + pd.Timedelta(minutes=5), 4000, np.nan, 3980, 3990),
        bar(AS_OF + pd.Timedelta(minutes=10), 4010, 4030, 4005, 4025)])
    with pytest.raises(ValueError):
        SIM.simulate_setup(mksetup(), AS_OF, {"M5": closed},
                           forward=fwd)
    # Same shape inside the closed frame.
    closed2 = pd.concat([
        bar(AS_OF - pd.Timedelta(minutes=30), 4005, 4006, 3999, 4004),
        bar(AS_OF - pd.Timedelta(minutes=25), 4000, np.nan, 3980, 3990),
        bar(AS_OF - pd.Timedelta(minutes=20), 4010, 4030, 4005, 4025)])
    with pytest.raises(ValueError):
        SIM.simulate_setup(mksetup(), AS_OF, {"M5": closed2},
                           forward=frame(0))


def test_outcome_invalidation_cannot_pay_positive_r():
    with pytest.raises(ValueError):
        SIM.SimulatedOutcome(True, 4000.0, AS_OF, "invalidated",
                             4020.0, AS_OF, 2.0, 1)


# ------------------------------------------------------- playbooks
def test_candidate_in_forming_bar_is_not_fresh(monkeypatch):
    orig = P.spec_for

    def fake_spec(name):
        if name != "qm_m5":
            return orig(name)

        class FakePB:
            def candidates(self, ctx):
                sig = SimpleNamespace(
                    timestamp=AS_OF - pd.Timedelta(minutes=2),
                    index=0, direction=1, entry_ref=4000.0,
                    invalidation=3990.0, targets=[4020.0])
                return [SimpleNamespace(
                    outcome=SimpleNamespace(signal=sig), thesis="t")]
        return SimpleNamespace(
            native_tf="M5", refinement_tf=None,
            management_horizon="intraday", playbook_class=FakePB)

    monkeypatch.setattr(P, "spec_for", fake_spec)
    r = P.evaluate_playbook(
        "qm_m5",
        {"M5": frame(end=AS_OF - pd.Timedelta(minutes=10))},
        {}, AS_OF)
    # Last scanned bar opened 11:50 and closed 11:55; an 11:58
    # candidate was never in the scanned frame (its bar had not
    # closed into the scan): not a fresh setup from this scan.
    assert r.status == "no_signal" and r.setup is None


def test_playbook_result_clocks_and_text_validated():
    with pytest.raises(ValueError):
        P.PlaybookResult(
            name="vol_expansion_escape", status="error",
            role_map=P.role_map_for("vol_expansion_escape"),
            clocks={"H4": {"role_map": None, "status": "evaluated",
                           "n_candidates": 999, "setup": object(),
                           "phases": {"accepted": 5}, "reason": ""}})
    with pytest.raises(ValueError):
        P.PlaybookResult(name="qm_m5", status="no_signal",
                         role_map=None, thesis="x" * 100000)
    # Diagnostic reason text is sanitized, never control-bearing.
    r = P.PlaybookResult(name="qm_m5", status="no_signal",
                         role_map=None, reason="bad\x00reason")
    assert "\x00" not in r.reason
    assert "\x00" not in r.as_dict()["reason"]


# ---------------------------------------------------------- bundle
def _bundle(**kw):
    # Coherent frames/states (intel9b pin: D1/H4 frames were
    # byte-identical aliases and no state was its frame's read).
    frames = {tf: frame(80, D.TF_MINUTES[tf],
                        end=state(tf).last_close_ts)
              for tf in D.NINE_TFS}
    states = {tf: state(
        tf, last_close=float(frames[tf]["close"].iloc[-1]))
        for tf in D.NINE_TFS}
    charts = {tf: C.build_chart_spec("XAUUSD", tf, AS_OF,
                                     frames[tf], states[tf])
              for tf in D.NINE_TFS}
    a = {"symbol": "XAUUSD", "as_of": AS_OF,
         "feed_snapshot_id": "id", "charts": charts,
         "thesis": B.Thesis("a", "b", "c", "d"), "role_map": RM,
         "strategy_version": "v", "setup": mksetup(),
         "relationships": R.explain_relationships(states),
         "states": states, "frames": frames,
         "outcome": SIM.SimulatedOutcome(
             False, None, None, "expired", None, None, None),
         "setups": []}
    a.update(kw)
    return B.Bundle(**a)


def test_bundle_outcome_and_setup_coherence():
    # Fabricated R: fill/exit unrelated to the setup geometry.
    with pytest.raises(ValueError):
        _bundle(outcome=SIM.SimulatedOutcome(
            True, 3000.0, AS_OF, "target", 9000.0, AS_OF, 999.0, 1))
    # Fill price is the entry; a different fill is invented.
    with pytest.raises(ValueError):
        _bundle(outcome=SIM.SimulatedOutcome(
            True, 3995.0, AS_OF, "target", 4020.0, AS_OF, 2.5, 1))
    # Setup formed after the decision instant is lookahead.
    with pytest.raises(ValueError):
        _bundle(setup=mksetup(
            formed_ts=AS_OF + pd.Timedelta(days=1)))
    # A coherent simulated outcome still records.
    bun = _bundle(outcome=SIM.SimulatedOutcome(
        True, 4000.0, AS_OF, "target", 4020.0, AS_OF, 2.0, 0))
    assert bun.run_record()["simulated_outcome"]["r_net"] == 2.0


def test_bundle_setup_records_coherent_no_extras_no_dupes():
    rec = {"playbook": "qm_m5", "entry": 1.0, "stop": 2.0,
           "direction": 1, "targets": [3.0], "r_net": 999.0,
           "verdict": "TAKE",
           "outcome": {"filled": False, "fill_price": None,
                       "fill_ts": None, "exit": "expired",
                       "exit_price": None, "exit_ts": None,
                       "r_net": None, "bars_held": 0}}
    with pytest.raises(ValueError):
        _bundle(setups=[rec])
    with pytest.raises(ValueError):
        _bundle(setups=[{"playbook": "qm_m5",
                         "page": "setup_qm_m5.html"}] * 2)


def test_render_index_symlink_never_writes_through(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    (out / "index.html").symlink_to(victim)
    with pytest.raises(ValueError):
        B._render_index(out, _bundle(), {}, [])
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"


def test_build_bundle_symlinked_out_dir_refused(tmp_path,
                                                monkeypatch):
    def candidate_setup():
        s = mksetup()
        for stt in ("formed", "refined", "armed", "triggered",
                    "candidate"):
            s.transition(
                stt, stt,
                AS_OF - pd.Timedelta(minutes=30)
                if stt != "candidate" else AS_OF)
        return s

    monkeypatch.setattr(B, "_find_qm_setup",
                        lambda fr, as_of: candidate_setup())
    monkeypatch.setattr(
        D, "load_forward",
        lambda *a, **k: pd.DataFrame(
            columns=["open", "high", "low", "close", "volume"]))
    frames9 = {tf: frame(100, D.TF_MINUTES[tf],
                         end=(pd.Timestamp("2026-05-31", tz="UTC")
                              if tf == "D1" else None))
               for tf in D.NINE_TFS}
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "bundle.html").write_text("ORIGINAL",
                                        encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(victim, target_is_directory=True)
    with pytest.raises(ValueError):
        B.build_bundle("XAUUSD", AS_OF, frames9, out_dir=link)
    assert (victim / "bundle.html").read_text(
        encoding="utf-8") == "ORIGINAL"
    assert sorted(os.listdir(victim)) == ["bundle.html"]


# ---------------------------------------------------------- charts
def test_chart_spec_corrupt_frame_and_symbol_mismatch_not_fresh():
    fr = frame()
    fr.iloc[-2] = [np.nan] * 5
    spec = C.build_chart_spec("XAUUSD", "M5", AS_OF, fr,
                              state("M5"))
    assert spec.stale is True and "[STALE]" in spec.title
    # Another symbol's state never titles this chart with its read.
    spec2 = C.build_chart_spec("XAUUSD", "M5", AS_OF, frame(),
                               state("M5", symbol="EURUSD",
                                     structure="downtrend"))
    assert spec2.stale is True
    assert "downtrend" not in spec2.title


def test_structure_chronological_swings_and_level_cap():
    # Rising swings in chronological order read uptrend, not the
    # inverted verdict position-order guessing produced.
    sw = [{"kind": "high", "price": 4010.0,
           "ts": AS_OF - pd.Timedelta(hours=4)},
          {"kind": "low", "price": 3990.0,
           "ts": AS_OF - pd.Timedelta(hours=3)},
          {"kind": "high", "price": 4020.0,
           "ts": AS_OF - pd.Timedelta(hours=2)},
          {"kind": "low", "price": 4000.0,
           "ts": AS_OF - pd.Timedelta(hours=1)}]
    assert T._structure(frame(), sw) == "uptrend"
    assert T._levels([{"kind": "high", "price": 1e308,
                       "ts": AS_OF}]) == []


# ----------------------------------------------------------- loaders
def test_loader_fifo_and_directory_refused_not_hung(tmp_path):
    fifo = tmp_path / "OANDA_XAU_USD_H1_20241001_20261012.csv"
    os.mkfifo(fifo)
    result = {}

    def run():
        try:
            D._load_oanda(fifo)
            result["out"] = "returned"
        except Exception as e:  # noqa: BLE001
            result["out"] = type(e).__name__

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=5)
    if t.is_alive():  # release the blocked reader (base behaviour)
        fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)
        t.join(timeout=5)
    assert result.get("out") == "ValueError"
    with pytest.raises(ValueError):
        D._load_oanda(tmp_path)


# ------------------------------------------- composed rehearsal
def test_composed_multitf_corrupt_element_never_fabricates():
    frames = {}
    for tf in D.NINE_TFS:
        frames[tf] = frame(100, D.TF_MINUTES[tf],
                           end=(pd.Timestamp("2026-05-31", tz="UTC")
                                if tf == "D1" else None))
    # One corrupt element: M5 carries a corrupt recent bar and a
    # future bar that would flip the read if lookahead leaked.
    bad = frames["M5"].copy()
    bad.iloc[-2] = [np.nan] * 5
    future = bar(AS_OF + pd.Timedelta(minutes=5),
                 9000, 9001, 8999, 9000)
    frames["M5"] = pd.concat([bad, future])
    states = {tf: T.get_timeframe_snapshot("XAUUSD", tf, AS_OF,
                                           frames)
              for tf in D.NINE_TFS}
    assert states["M5"].data_quality == "gap"
    assert states["M5"].last_close < 5000  # future bar never read
    assert states["H4"].data_quality == "ok"
    rel = R.explain_relationships(states)
    assert all(r.kind == "stale_or_missing"
               for r in rel.relationships
               if "M5" in (r.from_tf, r.to_tf)
               and r.kind != "sequence")
    assert not any(r.kind == "sequence"
                   for r in rel.relationships)
    sit = SIT.situation_from_slice(states, frames, AS_OF)
    assert sit["per_tf"]["M5"]["data_quality"] == "gap"
    assert sit["per_tf"]["M5"]["volatility"]["atr_state"] is None
    spec = C.build_chart_spec("XAUUSD", "M5", AS_OF, frames["M5"],
                              states["M5"])
    assert spec.stale is True
    assert all(c["close"] < 5000 for c in spec.candles)
    # The rest of the read still works end to end.
    assert states["D1"].n_bars > 0
    assert sit["per_tf"]["H4"]["data_quality"] in ("ok", "gap",
                                                   "stale")
