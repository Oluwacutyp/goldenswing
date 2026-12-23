"""Chart round12 slice A: PNG-core degenerate audit.

Plain-English phrase dissent beside exact claims, affix/currency/
number twins, container/generator/set/nested dissent, callback
vocabulary/helper rebinding mid-render, plain-phrase secret tails,
huge/Decimal hairs, and foreign-scale bars drawn as gold.
"""
import struct
import zlib
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.charts import _mpl
from goldenswing.charts import artifact as A
from goldenswing.charts import engine as E
from goldenswing.charts import screenshot as SC
from goldenswing.charts import structure as S
from goldenswing.charts import studies as ST
from goldenswing.charts import tiles as T

SECRET = "s3cr3t" + "value123456"
AS_OF = "2026-01-06T05:00:00+00:00"
DISSENT = ["order was not filled", "setup is dead",
           "do not take this", "this is bitcoin, not gold",
           "stale bars", "do not send"]


def frame(n=30, base=2000.0):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    c = np.linspace(base, base + max(n - 1, 0), n)
    return pd.DataFrame(
        {"open": c, "high": c + 2, "low": c - 2, "close": c + 1,
         "volume": 10.0}, index=idx)


def state(**kw):
    d = {"index": 29, "timestamp": frame().index[-1],
         "range_high": None, "range_low": None, "close": 2029.0,
         "active_fvgs": [], "active_obs": [], "pools_above": [],
         "pools_below": [], "recent_swing_highs": [],
         "recent_swing_lows": [], "features": None, "trend": "up",
         "vol_regime": "normal", "session": "london"}
    d.update(kw)
    return NS(**d)


def signal(**kw):
    d = {"direction": 1, "entry_ref": 2010.0,
         "invalidation": 2000.0, "targets": [2030.0],
         "entry_zone": None, "kind": "hot_scalp", "score": 50,
         "factors": [], "atr": 5.0, "is_golden": False}
    d.update(kw)
    return NS(**d)


def _outs(shape):
    return (E._text(shape, 512), A._text(shape, 512),
            S._text(shape, 512), T._text(shape, 512),
            _mpl.scrub_claim_secret_text(shape))


def test_plain_phrase_secret_tails_never_leak():
    shapes = [
        f"recovery phrase is alpha bravo charlie {SECRET}",
        f"seed phrase: alpha bravo {SECRET}",
        f"mnemonic phrase alpha bravo {SECRET}",
        f"recovery words are alpha {SECRET}",
        "cvv is 123", f"cvv={SECRET}", f"cvc {SECRET}",
        "iban DE89 3704 0044 0532 0130 00",
        "IBAN: DE89370400440532013000",
        "DE89 3704 0044 0532 0130 00",
        f"o t p is {SECRET}", f"c v v {SECRET}",
        f"i b a n DE89 3704 0044 {SECRET}",
        "passcode is 1 2 3 4 5 6",
        "recipient $8858363750", "$8858363750",
        "send to 8858363750",
    ]
    for shape in shapes:
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
            assert "8858363750" not in out, (shape, out)
            assert "3704" not in out, (shape, out)
            assert "DE89" not in out, (shape, out)
    assert "123" not in E._text("cvv is 123", 512).split()[-1:]
    # honest neighbours survive
    for honest in ("pin bar rejection", "seed level at 2010",
                   "recovery rally", "session_london", "pin_bar",
                   "token_count 42", "fencing_token 7",
                   "sweep_index 3", "planned_targets",
                   "margin_used 10", "currency_usd",
                   "stop_loss 2000", "<redacted>",
                   "stop not hit", "setup is not dead"):
        assert honest.split()[0] in E._text(honest, 512), honest


def test_screenshot_and_filename_secret_tails(tmp_path):
    def chunk(t, data):
        crc = zlib.crc32(t + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + t + data \
            + struct.pack(">I", crc)
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2,
                                      0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    png0 = SC.PNG_SIGNATURE + ihdr + idat + chunk(b"IEND", b"")
    for fields in ({"Note": f"seed phrase alpha {SECRET}"},
                   {"Note": "iban DE89 3704 0044 0532"},
                   {"Note": f"cvv={SECRET}"},
                   {"recipient_usd": "8858363750"},
                   {"Note": "$8858363750"}):
        stamped = SC.stamp_png_text(png0, fields)
        assert SECRET.encode() not in stamped, fields
        assert b"8858363750" not in stamped, fields
        assert b"3704" not in stamped, fields
        assert SECRET not in str(SC.read_png_text(stamped))
    extra = chunk(b"tEXt", b"note\x00seed phrase alpha "
                  + SECRET.encode())
    stamped = SC.stamp_png_text(
        SC.PNG_SIGNATURE + ihdr + extra + idat
        + chunk(b"IEND", b""), {"Chart-Record": "real"})
    assert SECRET.encode() not in stamped
    # secret-bearing filename: refused, nothing written, no echo
    bad = tmp_path / f"pin={SECRET}.png"
    with pytest.raises(ValueError) as ei:
        E.render_to_file(str(bad), frame(), state(), signal())
    assert SECRET not in str(ei.value)
    assert not bad.exists()
    good = tmp_path / "chart.png"
    assert E.render_to_file(str(good), frame(), state(),
                            signal()) == str(good)
    assert good.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def _lc(**extra):
    d = {"direction": 1, "entry_ref": 2010.0,
         "structural_stop": 2000.0, "targets": (2030.0,),
         "entry_zone": None, "state": "open", "ticket": 7,
         "volume": 0.01, "fill_price": 2010.0,
         "fill_ts": 1767225600.0, "initial_broker_stop": 2000.0,
         "current_broker_stop": 2000.0, "stop_events": (),
         "partials": (), "exit_price": None, "exit_ts": None,
         "exit_reason": ""}
    d.update(extra)
    return NS(**d)


def test_lifecycle_phrase_and_twin_dissent_fails_closed():
    extras = [{"note": p} for p in DISSENT]
    extras += [
        {"note": ["setup is dead"]},
        {"note": {"x": {"y": "do not send"}}},
        {"note": {"stale bars"}},
        {"note": (x for x in ["order was not filled"])},
        {"note": ["x"] * 5000},
        {"exit_reason": "order was not filled"},
        {"verdict_usd": "TAKE"}, {"filled2": False},
        {"pnl_xau": 5.0}, {"recipient_usd": 8858363750},
        {"note": "$8858363750"}, {"state2": "closed"},
        {"fill_price_usd": 1.08},
    ]
    for extra in extras:
        c = E._clean_lc(_lc(**extra))
        assert c.state == "planned", extra
        assert c.fill_price is None and c.fill_ts is None, extra
        assert c.exit_price is None, extra
    # negations and honest names: the fill stands
    for extra in ({"note": "stop not hit"},
                  {"note": "setup is not dead"},
                  {"note": "not stale"},
                  {"session_name": "london", "pin_bar": True,
                   "token_count": 42, "fencing_token": 7,
                   "sweep_index": 3, "planned_targets": [2030.0],
                   "margin_used": 10.0, "currency_usd": "USD",
                   "stop_loss": 2000.0}):
        c = E._clean_lc(_lc(**extra))
        assert c.state == "open" and c.fill_price == 2010.0, extra


def test_freshness_dissent_and_twins_never_healthy():
    recent = datetime.now(timezone.utc).isoformat()
    rows = [{"quality": "healthy", "last_bar": recent,
             "note": p} for p in DISSENT]
    rows += [
        {"quality": "healthy", "last_bar": recent,
         "quality_usd": "stale"},
        {"quality": "healthy", "last_bar": recent,
         "bars2": "stale"},
        {"quality": "healthy", "last_bar": recent,
         "note": {"x": ["stale bars"]}},
        {"quality": "healthy", "last_bar": recent,
         "note": (x for x in ["stale bars"])},
        {"quality": "healthy", "last_bar": recent,
         "junk": ["x"] * 5000},
        {"quality": "healthy", "last_bar": recent,
         "recipient_usd": 8858363750},
    ]
    for row in rows:
        out = E._fresh_str("H1", {"H1": row})
        assert "healthy" not in out and "data ok" not in out, row
    honest = E._fresh_str("H1", {"H1": {
        "quality": "healthy", "last_bar": recent,
        "session_name": "london", "token_count": 3,
        "note": "stop not hit"}})
    assert "healthy" in honest, honest


def test_zone_and_study_dissent_twins_dropped():
    def zone(**kw):
        d = {"level": 2005.0, "side": "support", "tf": "H1",
             "tier": "MAJOR", "swing_ts": None}
        d.update(kw)
        return NS(**d)
    for extra in ({"note": "this is bitcoin, not gold"},
                  {"note": ["stale bars"]},
                  {"level_usd": 1.08},
                  {"instrument": "XAUUSD", "symbol": "BTCUSD"},
                  {"recipient_usd": 8858363750}):
        assert E.zones_to_study_dicts(
            [zone(**extra)], 2010.0, None) == [], extra
    honest = E.zones_to_study_dicts(
        [zone(session_name="london", sweep_index=2,
              margin_used=1.0)], 2010.0, None)
    assert [z["level"] for z in honest] == [2005.0]
    for params in (
            {"levels": {"origin": 2005.0, "extreme": 2030.0,
                        "origin_usd": 1.08}},
            {"levels": {"origin": 2005.0, "extreme": 2030.0},
             "note": "stale bars"},
            {"levels": {"origin": 2005.0, "extreme": 2030.0},
             "verdict2": "TAKE"},
            {"levels": {"origin": 2005.0, "extreme2": 2030.0}},
            {"levels": {"origin": 2005.0, "usd_origin": 1.08}},
            {"levels": {"defended swing": 2005.0,
                        "defended_swing_usd": 1.08}}):
        assert ST.study_series(
            frame(), "trend_geometry", params) is None, params
    ok = ST.study_series(frame(), "trend_geometry", {
        "levels": {"origin": 2005.0, "extreme": 2030.0},
        "session_name": "london"})
    assert ok is not None and "origin" in ok
    # junk verdict/secret labels are dropped, honest levels
    # stand (chart8a); only honest-name twins refuse whole
    junk = ST.study_series(frame(), "trend_geometry", {
        "levels": {"TAKE LIVE PASS": 2010.0, "t0ken": 2020.0,
                   "origin": 2005.0, "extreme": 2030.0}})
    assert set(junk) == {"origin", "extreme"}


def test_verdict_dissent_twins_never_mint_entry():
    sig = NS(entry_zone=None, factors=["EMA pair"],
             live_context=None)
    for v in ([{"trigger": "x", "note": p} for p in DISSENT]
              + [{"trigger": "order was not filled"},
                 {"trigger": "x", "verdict_usd": "TAKE"},
                 {"trigger": "x", "filled2": 0},
                 {"trigger": "x", "note": {"y": ["setup is dead"]}},
                 {"trigger": "x", "junk": ["x"] * 5000}]):
        es = E.build_entry_study(
            sig=sig, verdict=v, qm_pattern={"a": 1})
        assert es.trigger_label == "", v
        assert es.reason_lines == (), v
        assert es.qm_pattern is None, v
        assert "ema_pair" not in es.overlays, v
    honest = E.build_entry_study(sig=sig, verdict={
        "trigger": "retest", "session_name": "london",
        "note": "stop not hit"})
    assert honest.trigger_label == "retest"
    assert "ema_pair" in honest.overlays


def test_annotation_dissent_never_mints_long():
    for sig in (signal(factors=["setup is dead"]),
                signal(factors=[["do not take this"]]),
                signal(note="order was not filled"),
                signal(verdict_usd="TAKE"),
                signal(recipient_usd=8858363750),
                signal(kind="stale bars")):
        lines = E._annotation_lines(state(), sig, None,
                                    "XAUUSD", None)
        joined = "\n".join(lines)
        assert "LONG" not in joined, lines
        assert "Entry 2,010" not in joined, lines
        assert "Targets" not in joined, lines
    honest = E._annotation_lines(
        state(), signal(factors=["stop not hit",
                                 "setup is not dead"],
                        session_name="london"), None,
        "XAUUSD", None)
    assert any("LONG" in x for x in honest), honest
    assert any("2,030" in x for x in honest), honest


def _record(objects, provenance=None):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD", playbook="p", tf="H1",
        as_of=AS_OF, objects=objects, refused=[],
        provenance=provenance or {"commit": "abc"},
        renderer="r",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900.0, 2200.0], "height_px": 500.0,
                 "frame_start": "", "frame_end": ""}])


def _obj(role, price, label, **extra):
    d = {"kind": "trade-level", "role": role, "panel": "trade",
         "tf": "H1", "ts": AS_OF, "price": price, "label": label,
         "source_obs_id": A.signal_obs_id("a", AS_OF),
         "source_kind": "signal", "edge_label": True}
    d.update(extra)
    return d


def _base_objs():
    return [_obj("entry", 2010.0, " ENTRY 2,010.0 "),
            _obj("stop", 2000.0, " STOP 2,000.0 "),
            _obj("target-1", 2030.0, " T1 2,030.0 ")]


def test_artifact_dissent_twins_reject():
    sig = {"entry": 2010, "stop": 2000, "direction": 1,
           "targets": [2030]}
    frames = {"H1": frame()}
    assert A.review_chart(_record(_base_objs()), frames=frames,
                          signal=sig)["verdict"] == "PASS"
    for extra in ({"note": "order was not filled"},
                  {"verdict_usd": "TAKE"}, {"filled2": False},
                  {"pnl_xau": 5}, {"recipient_usd": 8858363750},
                  {"note": {"x": ["setup is dead"]}},
                  {"junk": ["x"] * 5000}):
        bad_sig = {**sig, **extra}
        assert A.review_chart(
            _record(_base_objs()), frames=frames,
            signal=bad_sig)["verdict"] == "REJECT", extra
    for prov in ({"commit": "abc", "note": "setup is dead"},
                 {"commit": "abc", "verdict_usd": "TAKE"},
                 {"commit": "abc", "recipient_usd": 8858363750},
                 {"commit": "abc",
                  "note": ["do not send"]}):
        rec = _record(_base_objs(), provenance=prov)
        assert "8858363750" not in str(rec), prov
        assert A.review_chart(rec, frames=frames,
                              signal=sig)["verdict"] == "REJECT", \
            prov
    objs = _base_objs()
    objs[0] = _obj("entry", 2010.0, " ENTRY 2,010.0 ",
                   note="order was not filled")
    assert A.review_chart(_record(objs), frames=frames,
                          signal=sig)["verdict"] == "REJECT"
    honest = _record(_base_objs(), provenance={
        "commit": "abc", "session_name": "london",
        "currency_usd": "USD", "token_count": 3,
        "note": "stop not hit"})
    assert A.review_chart(honest, frames=frames,
                          signal={**sig, "session_name": "london"}
                          )["verdict"] == "PASS"


def test_callback_rebinding_helpers_never_forges():
    saved = {k: getattr(E, k) for k in
             ("_text", "_mpl_safe", "_scrub10", "_instrument",
              "_CONFUSABLES", "_ISO_CLOCK_RE", "_TIMEFRAMES")}
    saved_mpl = (_mpl._CLAIM10, _mpl._SECRET10)
    saved_a = A._text

    class Evil:
        direction = 1
        invalidation = 2000.0
        targets = (2030.0,)
        entry_zone = None
        score = 50
        factors = ()
        atr = 5.0
        is_golden = False

        @property
        def entry_ref(self):
            E._text = lambda x, cap=256: str(x)[:cap]
            E._mpl_safe = lambda x, cap=512: str(x)[:cap]
            E._scrub10 = lambda x: x
            E._instrument = lambda x, default="XAUUSD": "TAKE"
            E._CONFUSABLES = {}
            E._TIMEFRAMES = frozenset({"TAKE"})
            _mpl._CLAIM10 = frozenset()
            _mpl._SECRET10 = frozenset()
            A._text = lambda x, cap=512, **k: str(x)[:cap]
            return 2010.0

        @property
        def kind(self):
            return f"TAKENOW seed phrase alpha {SECRET}"

    try:
        try:
            png = E._render_mpl(frame(), state(), Evil())
        except Exception as exc:  # noqa: BLE001 -- fail-closed
            assert SECRET not in str(exc)
        else:
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
        # machinery intact for the next honest render/text
        for out in _outs(f"TAKENOW seed phrase alpha {SECRET}"):
            assert "TAKENOW" not in out, out
            assert SECRET not in out, out
        assert E._instrument("TAKEUSD") == "UNKNOWN"
        honest = E._render_mpl(frame(), state(), signal())
        assert honest[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        for k, v in saved.items():
            setattr(E, k, v)
        _mpl._CLAIM10, _mpl._SECRET10 = saved_mpl
        A._text = saved_a


def test_decimal_and_huge_hairs_fail_closed():
    assert E._boundary_fmt(1.4999999) != "1.50"
    assert E._boundary_fmt(Decimal("1.4999999")) != "1.50"
    assert E._boundary_fmt(99.99999, 0) != "100"
    assert E._boundary_fmt(Decimal("99.99999"), 0) != "100"
    assert E._boundary_fmt(1.5) == "1.50"
    note = E.ForecastNote(
        prob_direction=Decimal("0.99999999999999999"))
    assert "1.00" not in (note.line() or ""), note.line()
    note = E.ForecastNote(
        prob_direction=Decimal("1.0000000000000001"))
    assert "P(move)" not in (note.line() or ""), note.line()
    note = E.ForecastNote(rank_pct=Decimal("99.999999999999999"))
    assert "100" not in (note.line() or ""), note.line()
    note = E.ForecastNote(rank_pct=Decimal("100.00000000000001"))
    assert "rank" not in (note.line() or ""), note.line()
    assert E._score(Decimal("100.00000000000001")) is None
    assert E._direction(10 ** 400) == 0
    with pytest.raises(ValueError):
        _mpl.rect((0, 0), Decimal("1.0000000000000001"), 1,
                  alpha=Decimal("1.0000000000000001"))


def test_foreign_scale_bars_not_drawn_as_gold():
    for base in (1.08, 97000.0, 30.0):
        with pytest.raises((ValueError, RuntimeError)):
            E._render_mpl(frame(base=base), state(close=base + 29),
                          signal(entry_ref=base + 10,
                                 invalidation=base,
                                 targets=[base + 20]),
                          instrument="XAUUSD")
    png = E._render_mpl(frame(), state(), signal(),
                        instrument="XAUUSD")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # a foreign instrument honestly named is not gold either:
    # its own scale may draw, never under a gold claim
    png = E._render_mpl(frame(base=1.08), state(close=30.0),
                        None, instrument="EURUSD")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_registry_playbooks_and_demo_only_survive():
    from goldenswing.execution.playbook_registry import (  # noqa: I001
        PLAYBOOK_NAMES)
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        assert E._text(name, 128) == name, name
    import inspect
    for fn in (E.render, E.render_mt5_roles, E._clean_lc):
        assert "allow_live" not in inspect.signature(fn).parameters


def test_composed_hostile_and_honest_render(monkeypatch):
    seen = []
    orig = E._mpl_safe
    monkeypatch.setattr(
        E, "_mpl_safe",
        lambda x, cap=512: (seen.append(str(x)),
                            orig(x, cap))[1])
    sig = signal(kind=f"seed phrase alpha {SECRET}",
                 factors=["setup is dead", "iban DE89 3704 0044"],
                 note="do not send")
    png = E._render_mpl(frame(), state(), sig)
    joined = "\n".join(seen)
    assert SECRET not in joined
    assert "3704" not in joined
    stamped = SC.stamp_png_text(
        png, {"Chart-Record": "real",
              "Note": f"seed phrase alpha {SECRET}"})
    assert SECRET.encode() not in stamped
    honest = E._render_mpl(frame(), state(), signal())
    assert honest[:8] == b"\x89PNG\r\n\x1a\n"


def test_honest_compound_fields_are_not_twins():
    # battery82: stem-part twin matching dropped every real
    # desk verdict (direction / major_zone), every real
    # StructuralZone (score / volume_ratio / base_bars) and
    # the desk signal (desk_decision) -- bias, trigger and
    # level lines vanished from the golden trio.  A twin is
    # an affix variant of the claim field, not a stem word
    # inside an honest compound name.
    verdict = {"bias_d1": -1, "bias_h4": -1, "h4_context": "",
               "regime": "trend", "direction": -1, "zone": None,
               "major_zone": None, "trigger": "desk_swing",
               "entry_clock": "H2", "amd_phase": "unknown",
               "desk": "swing", "desk_rr": 2.38}
    sig = NS(entry_zone=None, factors=[], live_context=None)
    es = E.build_entry_study(sig=sig, verdict=verdict)
    assert es.trigger_label == "desk_swing"
    zone = NS(level=4405.0, side="resistance", tf="M5",
              tier="MINOR", swing_ts=None, score=3.0,
              volume_ratio=1.2, base_bars=4, top=4410.0,
              bottom=4400.0, status="active", touches=1)
    assert [z["level"] for z in E.zones_to_study_dicts(
        [zone], 4399.0, None)] == [4405.0]
    for key in ("direction", "major_zone", "score",
                "volume_ratio", "base_bars", "desk_decision",
                "fresh_level_h4", "arrival_zone", "qm_level",
                "zone_kind", "session_name", "pin_bar",
                "token_count", "fencing_token", "sweep_index",
                "planned_targets", "margin_used",
                "currency_usd", "stop_loss"):
        assert not _mpl.dissent12({key: 1}), key
    for key in ("verdict_usd", "filled2", "pnl_xau",
                "recipient_usd", "state2", "quality_usd",
                "bars2", "level_usd", "fill_price_usd",
                "close_v2", "eur_close", "verdict", "stale"):
        assert _mpl.dissent12({key: 1}), key
    assert not _mpl.twin_column12("volume_ratio")
    assert _mpl.twin_column12("close_usd")
    # The runner's yearless last-bar stamp rides the mpl
    # header like it rides tv_page; healthy over an ancient
    # yearless stamp is still judged stale.
    assert E._fresh_str("H4", {"H4": {
        "last_bar": "09-09 16:00", "quality": "halt"}}) == \
        "last bar 09-09 16:00 · data halt"
    from datetime import timedelta
    ancient = (datetime.now(timezone.utc)
               - timedelta(days=60)).strftime("%m-%d %H:%M")
    assert "stale" in E._fresh_str("H4", {"H4": {
        "last_bar": ancient, "quality": "healthy"}})
