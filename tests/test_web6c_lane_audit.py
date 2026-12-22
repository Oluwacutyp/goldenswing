"""Web round6 slice C audit: consolidated desk / desks /
desk bundle / webterminal adapter degenerate shapes beyond
round5 (qualified zone words, negated-invalidation filler,
snapshot TOCTOU, ledger hardlink + forged PROPOSE coverage,
lying containers, respelled twin keys, far-outside range,
caption/PNG secret+inconsistency, bundle dir TOCTOU,
webterminal secret shapes + divergent duplicate prints)."""
from __future__ import annotations

import json
import os
import struct
import time
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from goldenswing.alerts import desk_bundle
from goldenswing.alerts.desk_bundle import build_desk_bundle
from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskProposal,
    OpportunityLedger,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
)
from goldenswing.execution.desks import evaluate_desk, manage_positions
from goldenswing.feed.webterminal_adapter import (
    WebTerminalFeed,
    candles_to_frame,
)


def _prop(**kw):
    base = {
        "playbook": "qm_m5", "direction": 1, "entry": 4300.0,
        "stop": 4290.0, "tp1": 4330.0, "htf_agrees": True,
        "is_first_test": True, "opposing_zone": "GREEN",
        "in_killzone": True,
        "invalidation": "H1 close below OB far edge",
        "lower_tf_measured": True, "lower_tf_confirmed": True}
    base.update(kw)
    return DeskProposal(**base)


# ------------------------------------------------ consolidated desk
@pytest.mark.parametrize("zone,cls,factor", [
    ("RED zone", "HIGH", "opposing_red"),
    ("zone: RED", "HIGH", "opposing_red"),
    ("RED/YELLOW", "HIGH", "opposing_red"),
    ("opposing-red", "HIGH", "opposing_red"),
    ("YELLOW zone", "MEDIUM", "opposing_yellow"),
    ("GREEN zone", "LOW", None),
])
def test_qualified_zone_word_not_demoted(zone, cls, factor):
    risk = classify_trade_risk(_prop(opposing_zone=zone))
    assert risk.risk_class == cls
    assert (factor in risk.factors) if factor else not risk.factors


@pytest.mark.parametrize("inv", [
    "without any invalidation rule whatsoever",
    "no structural invalidation exists",
    "invalidation rule: none whatsoever",
    "never any invalidation",
    "there is not an invalidation rule here",
])
def test_negated_invalidation_filler_rejected(inv):
    assert ConsolidatedDesk().evaluate(
        _prop(invalidation=inv)).decision == "REJECT"


def test_legit_invalidation_with_no_reclaim_proposes():
    assert ConsolidatedDesk().evaluate(_prop(
        invalidation="close below OB, no reclaim")).decision \
        == "PROPOSE"


class _LyingTp1(DeskProposal):
    @property
    def tp1(self):
        self._n = getattr(self, "_n", 0) + 1
        return None if self._n == 1 else 4200.0  # wrong side

    @tp1.setter
    def tp1(self, v):
        self._stored = v


def test_snapshot_toctou_tp1_unstable_is_degenerate():
    kw = {"playbook": "qm_m5", "direction": 1, "entry": 4300.0,
          "stop": 4290.0, "tp1": 4330.0, "in_killzone": True,
          "invalidation": "H1 close below edge",
          "lower_tf_measured": True,
          "lower_tf_confirmed": True}
    assert classify_trade_risk(
        _LyingTp1(**kw)).risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(
        _LyingTp1(**kw)).decision == "REJECT"


def test_ledger_degenerate_propose_never_counts_coverage(tmp_path):
    path = tmp_path / "ledger.jsonl"
    led = OpportunityLedger(path)
    led.record(_prop(direction=0), "PROPOSE", "x", "LOW")
    led.record(_prop(stop=100.0, tp1=8600.0), "PROPOSE", "x", "LOW")
    led.record(_prop(entry=1e12, stop=9e11, tp1=None),
               "PROPOSE", "x", "LOW")
    stats = led.stats()
    assert stats["proposed"] == 0
    assert stats["participation_rate"] == 0.0
    restored = OpportunityLedger(path)
    assert restored.stats()["proposed"] == 0


def test_ledger_forged_propose_lines_are_bad_lines(tmp_path):
    path = tmp_path / "ledger.jsonl"
    rows = [
        {"type": "desk_ledger_entry", "entry_id": "a1", "ts": 1,
         "playbook": "qm", "geometry_unreadable": True,
         "decision": "PROPOSE", "reason": "x", "risk_class": "LOW"},
        {"type": "desk_ledger_entry", "entry_id": "a2", "ts": 1,
         "playbook": "qm", "direction": 1, "entry": 4300.0,
         "stop": 100.0, "tp1": 8600.0, "decision": "PROPOSE",
         "reason": "x", "risk_class": "LOW"},
        {"type": "desk_ledger_entry", "entry_id": "a3", "ts": 1,
         "playbook": "qm", "geometry_unreadable": True,
         "decision": "REJECT", "reason": "x", "risk_class": "HIGH"},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    led = OpportunityLedger(path)
    assert led.stats()["proposed"] == 0
    assert led.stats()["rejected"] == 1
    assert led.restore_bad_lines == 2


def test_ledger_hardlink_and_parent_symlink_refused(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("victim")
    linked = tmp_path / "ledger.jsonl"
    os.link(victim, linked)
    with pytest.raises(ValueError):
        OpportunityLedger(linked)
    assert victim.read_text() == "victim"
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError):
        OpportunityLedger(link / "ledger.jsonl")
    assert not (real / "ledger.jsonl").exists()


def test_ledger_append_after_hardlink_swap_writes_nothing(tmp_path):
    path = tmp_path / "ledger.jsonl"
    led = OpportunityLedger(path)
    led.record(_prop(), "REJECT", "x", "LOW")
    victim = tmp_path / "victim.txt"
    victim.write_text("victim")
    path.unlink()
    os.link(victim, path)
    led.record(_prop(), "REJECT", "y", "LOW")
    assert victim.read_text() == "victim"
    assert led.write_failures >= 1


class _LyingDict(dict):
    def __iter__(self):
        return iter(())

    def items(self):
        return [("PROPOSE", 99)]

    def __len__(self):
        return 0


def test_lying_active_dict_cannot_bypass_cap():
    desk = ConsolidatedDesk()
    for i, name in enumerate(("a1", "a2", "a3")):
        assert desk.evaluate(_prop(
            playbook=name, entry=4300.0 + i * 100,
            stop=4290.0 + i * 100,
            tp1=4330.0 + i * 100)).decision == "PROPOSE"
    desk._active = _LyingDict(desk._active)
    assert desk.evaluate(_prop(
        playbook="a4", entry=4700.0, stop=4690.0,
        tp1=4730.0)).decision == "REJECT"


def test_lying_decision_counts_read_stored():
    led = OpportunityLedger()
    led.record(_prop(), "REJECT", "x", "LOW")
    led._decision_counts = _LyingDict(led._decision_counts)
    assert led.stats()["proposed"] == 0
    assert led.stats()["evaluated"] == 1


def test_active_key_identity_mismatch_holds():
    desk = ConsolidatedDesk()
    assert desk.evaluate(_prop()).decision == "PROPOSE"
    desk._active = {"other": desk._active["qm_m5"]}
    assert desk.evaluate(_prop(
        playbook="other2", entry=4500.0, stop=4490.0,
        tp1=4530.0)).decision == "HOLD"


def test_setup_geometry_mutation_cannot_manufacture_target():
    setup = SetupLifecycle(
        setup_id="s1", playbook="qm", direction=1, entry=4300.0,
        invalidation=4290.0, broker_stop=4285.0, target=4330.0,
        ob_top=4310.0, ob_bottom=4290.0)
    setup.target = 4310.0
    setup.entry = 4295.0
    assert setup.trade_outcome(
        [{"low": 4296.0, "high": 4315.0, "close": 4310.0}]
    ) == {"reason": "open", "r": 0.0}
    out = setup.trade_outcome(
        [{"low": 4296.0, "high": 4335.0, "close": 4330.0}])
    assert out["reason"] == "target" and out["r"] == pytest.approx(2.0)


def test_lifecycle_notifications_mutation_no_crash(tmp_path):
    desk = ConsolidatedDesk(tmp_path / "ledger.jsonl")
    decision = desk.evaluate(_prop())
    assert decision.decision == "PROPOSE"
    life = TradeLifecycle(decision)
    life.notifications = ("forged",)
    assert life.advance("SETUP").state == "SETUP"
    life.advance("CONFIRMED")
    life.advance("CLOSED", r=2.0)
    assert desk.ledger.stats()["closed"] == 1


# ------------------------------------------------ desks
def _situation():
    return {"per_tf": {tf: {
        "bias": 1, "readiness": "ready", "freshness_s": 10,
        "volatility": {"atr": 5.0},
        "phase": {"range_high": 4400.0, "range_low": 4200.0},
        "swings": {"confirmed_low": {"price": 4295.0},
                   "confirmed_high": {"price": 4450.0}},
        "last_structure_event": {"kind": "bos", "direction": 1},
        "momentum": {"velocity_atr": 1.0},
        "last_close": "2026-12-16T10:00:00"}
        for tf in ("D1", "H4", "H1", "M15", "M5", "M1", "H2")}}


def test_desks_base_plans():
    assert evaluate_desk(
        "intraday", situation=_situation(), price=4300.0,
        spread=0.2, utc_hour=10).plan is not None


@pytest.mark.parametrize("mutate", [
    lambda s: s["per_tf"]["M15"].__setitem__("bias\u200b", -1),
    lambda s: s["per_tf"]["M15"].__setitem__(
        "readiness\u200b", "not_ready"),
    lambda s: s["per_tf"].__setitem__(
        "D1\u200b", {"bias": -1}),
    lambda s: s["per_tf"]["M15"]["volatility"].__setitem__(
        "atr\u200b", 500.0),
    lambda s: s.__setitem__("per_tf\u200b", {}),
])
def test_desks_respelled_twin_keys_no_plan(mutate):
    sit = _situation()
    mutate(sit)
    assert evaluate_desk(
        "intraday", situation=sit, price=4300.0, spread=0.2,
        utc_hour=10).plan is None


def test_desks_price_far_outside_range_no_plan():
    sit = _situation()
    for state in sit["per_tf"].values():
        state["bias"] = -1
        state["last_structure_event"] = {
            "kind": "bos", "direction": -1}
        state["momentum"] = {"velocity_atr": -1.0}
    # Short far ABOVE the measured H1 range is contradictory
    # evidence, not "not extended".
    assert evaluate_desk(
        "intraday", situation=sit, price=9000.0, spread=0.2,
        utc_hour=10).plan is None
    # Long far BELOW its range likewise.
    assert evaluate_desk(
        "intraday", situation=_situation(), price=100.0,
        spread=0.2, utc_hour=10).plan is None


def test_manage_positions_respelled_twin_row_skipped():
    rows = [
        {"ticket": 1, "ticket\u200b": 2, "desk": "scalp",
         "dir": 1, "opened": 0},
        {"ticket": 3, "desk": "scalp", "dir": 1, "opened": 0},
    ]
    actions = manage_positions(rows, anchor_side=1, now=10000)
    assert [a["ticket"] for a in actions] == [3]


# ------------------------------------------------ desk bundle
def _chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png(extra=b"", color=2, bit=8, plte=None):
    ihdr = struct.pack(">IIBBBBB", 2, 2, bit, color, 0, 0, 0)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    raw = b"".join(b"\x00" + b"\x10" * (2 * channels * bit // 8)
                   for _ in range(2))
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr)
    if plte:
        out += _chunk(b"PLTE", plte)
    return out + extra + _chunk(b"IDAT", zlib.compress(raw)) \
        + _chunk(b"IEND", b"")


def _today():
    return datetime.now(timezone.utc).date().isoformat()


@pytest.mark.parametrize("caption", [
    "Gold desk token: abcdefghijklmnop",
    "Gold desk password is hunter2secret",
    "Gold desk Bearer abcdefghijklmnop",
    "Gold desk C:/Users/owner/secret.txt",
    "Gold desk \\\\server\\share\\secret",
    "Gold desk https://user:hunter2secret@host/x",
    "Gold desk AKIAIOSFODNN7EXAMPLE",
    "Gold desk -----BEGIN PRIVATE KEY-----",
])
def test_bundle_caption_secret_shapes_refused(tmp_path, caption):
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=tmp_path, day=_today(),
                          png=_png(), caption=caption)


def test_bundle_currency_secret_shape_nulls(tmp_path):
    _path, family = build_desk_bundle(
        out_dir=tmp_path, day=_today(), png=_png(),
        caption="Gold desk today",
        stats={"day": _today(), "trades": 1, "wins": 1,
               "losses": 0, "pnl": 10, "win_rate": 100,
               "currency": "token=abc123"})
    assert family["stats"]["currency"] is None


@pytest.mark.parametrize("png", [
    _png(_chunk(b"sRGB", bytes([99]))),
    _png(_chunk(b"gAMA", struct.pack(">I", 0))),
    _png(_chunk(b"pHYs", struct.pack(">IIB", 2835, 2835, 99))),
    _png(_chunk(b"sBIT", bytes([99, 99, 99]))),
    _png(_chunk(b"tRNS", b"\x00")),
    _png(_chunk(b"iCCP", b"prof\x00\x00notzlib")),
    _png(_chunk(b"iCCP", b"prof\x00\x00"
                + zlib.compress(b"A" * 5_000_000))),
    _png(_chunk(b"tEXt", b"Software\x00token abcdefghijklmnop")),
    _png(color=3, plte=b"\xff\x00\x00",
         extra=_chunk(b"hIST", b"\x00\x01" * 100)
         + _chunk(b"tRNS", bytes(range(100)))
         + _chunk(b"bKGD", bytes([99]))),
])
def test_bundle_png_ancillary_inconsistency_refused(tmp_path, png):
    with pytest.raises(ValueError):
        build_desk_bundle(out_dir=tmp_path, day=_today(), png=png,
                          caption="Gold desk today")


def test_bundle_out_dir_swap_mid_build_cannot_redirect(
        tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    real_manifest = desk_bundle.bundle_manifest_bytes

    def swap(*args, **kwargs):
        moved = tmp_path / "moved"
        out.rename(moved)
        out.symlink_to(victim, target_is_directory=True)
        return real_manifest(*args, **kwargs)

    # Inject through the _manifest seam (battery80): the
    # default binds the real manifest at definition time, so
    # monkeypatching the module global never ran the swap
    # and the pinning went unexercised.  Both halves stand:
    # victim stays empty, the zip lands in the pinned dir.
    build_desk_bundle(out_dir=out, day=_today(), png=_png(),
                      caption="Gold desk today", _manifest=swap)
    assert list(victim.iterdir()) == []
    assert len(list((tmp_path / "moved").glob("*.zip"))) == 1


# ------------------------------------------------ webterminal
@pytest.mark.parametrize("msg", [
    "password hunter2secret",
    "passwd=hunter2secret",
    "pwd: hunter2secret",
    "Authorization: Bearer abcdefghijklmnop",
    "login https://user:hunter2secret@host/x failed",
    "api-key: abcdefghijklmnop",
])
def test_webterminal_secret_shapes_never_leak(msg):
    class Client:
        def get_candles(self, *a, **k):
            raise RuntimeError(msg)

        def on_tick(self, cb):
            pass

    feed = WebTerminalFeed(Client(), "XAUUSD")
    with pytest.raises(Exception) as exc:
        feed.bars("M1", 10)
    assert "hunter2secret" not in str(exc.value)
    assert "abcdefghijklmnop" not in str(exc.value)


def _candle(t, vol=10, spread=20):
    return SimpleNamespace(
        symbol="XAUUSD", time=t, open=4300.0, high=4305.0,
        low=4295.0, close=4302.0, tick_volume=vol, spread=spread)


def test_webterminal_dup_candle_volume_spread_divergence_absent():
    now = int(time.time())
    frame = candles_to_frame(
        [_candle(now - 120), _candle(now - 60),
         _candle(now - 60, vol=10 ** 9, spread=999999)],
        timeframe="M1", expected_symbol="XAUUSD")
    assert len(frame) == 1  # divergent stamp absent whole


def test_webterminal_same_ts_ask_jump_keeps_prior_quote():
    now = int(time.time())

    class Client:
        def get_candles(self, *a, **k):
            return []

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    client.cb(SimpleNamespace(
        symbol="XAUUSD", bid=4300.0, ask=4300.2,
        timestamp=now, spread=20))
    client.cb(SimpleNamespace(
        symbol="XAUUSD", bid=4300.0, ask=4400.0,
        timestamp=now, spread=10000))
    tick = feed.tick()
    assert tick is not None and tick["ask"] == pytest.approx(4300.2)


def test_webterminal_bars_range_lying_datetime_no_crash():
    class LyingDT(datetime):
        def astimezone(self, tz=None):
            return "junk"

    class Client:
        def get_candles(self, *a, **k):
            return []

        def on_tick(self, cb):
            pass

    feed = WebTerminalFeed(Client(), "XAUUSD")
    frame = feed.bars_range(
        "M1", LyingDT(2026, 12, 16, tzinfo=timezone.utc),
        datetime(2026, 12, 17, tzinfo=timezone.utc))
    assert len(frame) == 0


# ------------------------------------------------ composed
def test_composed_desk_to_bundle_and_feed(tmp_path):
    desk = ConsolidatedDesk(tmp_path / "ledger.jsonl")
    decision = desk.evaluate(_prop(opposing_zone="RED zone"))
    assert decision.decision == "PROPOSE"
    assert decision.risk.risk_class == "HIGH"
    life = TradeLifecycle(decision)
    for event in ("SETUP", "CONFIRMED", "ACTIVATED"):
        life.advance(event)
    life.advance("CLOSED", r=2.0)
    restored = OpportunityLedger(tmp_path / "ledger.jsonl")
    assert restored.stats()["proposed"] == 1
    assert restored.stats()["closed"] == 1
    assert evaluate_desk(
        "intraday", situation=_situation(), price=4300.0,
        spread=0.2, utc_hour=10).plan is not None
    zip_path, family = build_desk_bundle(
        out_dir=tmp_path / "bundle", day=_today(), png=_png(),
        caption="Gold desk today",
        stats={"day": _today(), "trades": 1, "wins": 1,
               "losses": 0, "pnl": 20, "win_rate": 100,
               "currency": "USD"})
    with zipfile.ZipFile(zip_path) as zf:
        assert "desk.png" in zf.namelist()
    assert family["stats"]["currency"] == "USD"
    now = int(time.time())
    candles = [_candle(now - 120), _candle(now - 60),
               _candle(now)]

    class Client:
        def get_candles(self, *a, **k):
            return list(candles)

        def on_tick(self, cb):
            self.cb = cb

    client = Client()
    feed = WebTerminalFeed(client, "XAUUSD")
    assert len(feed.bars("M1", 3)) == 3
    client.cb(SimpleNamespace(
        symbol="XAUUSD", bid=4300.0, ask=4300.2,
        timestamp=now, spread=20))
    assert feed.tick()["bid"] == 4300.0
    assert Path(zip_path).exists()
