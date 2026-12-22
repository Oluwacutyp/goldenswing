"""Sizing round9 slice C: sim / callbacks / funnel audit.

Fail-closed contract: breakeven/junk R rows never mint Kelly,
Decimal-dress sizing inputs bind, respelled export columns and
secret-shaped paths refuse without leaking, a forged sizing
result (off-grid / past volume cap / risk claim contradicting
tick geometry) never places, equity/free-margin dress never
sizes on a phantom balance, and funnel records never carry
junk lots/margin fields or secrets as fact.  Honest controls
pass throughout.
"""
from __future__ import annotations

import contextlib
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace as NS

import pytest
import risk_sizing_sim as sim

from goldenswing.alerts.callbacks import AlertAction
from goldenswing.execution import funnel as F
from goldenswing.execution.callbacks import ExecutionCallbackHandler
from goldenswing.execution.risk import SymbolSpec

SECRET = "sup" + "ersecretvalue"
MIRROR = "8858363750"


# ------------------------------------------------------------------ sim
def test_kelly_breakeven_padding_never_mints():
    # Live kelly_fraction judges DECIDED trades only; the sim's
    # fast twin counted zeros as zero-size losses, diluting the
    # average loss until 10 wins + 10 zeros minted the cap.
    assert sim.kelly_fast([1.5] * 10 + [0.0] * 10) == \
        pytest.approx(0.01)          # decided 10 < 20: cold
    assert sim.kelly_fast([1.5] + [0.0] * 19) == \
        pytest.approx(0.01)
    assert sim.kelly_fast([0.0] * 30) == pytest.approx(0.005)
    # Honest decided population still earns.
    assert sim.kelly_fast([1.5] * 15 + [-1.0] * 15) > 0.01


def test_kelly_junk_rows_never_vanish_into_cap():
    # NaN/str/None/huge rows dropped silently: 20 wins beside
    # 100 unreadable losses read as a clean winning book.
    for junk in (float("nan"), float("inf"), "x", None, True,
                 1e9, -1e9):
        assert sim.kelly_fast([2.0] * 20 + [junk] * 100) <= 0.005
        assert sim.kelly_fast([junk] * 30) <= 0.005
    # Epsilon wins against real losses floor, never cap.
    assert sim.kelly_fast([1e-12] * 10 + [-1.0] * 10) == \
        pytest.approx(0.005)


def test_kelly_decimal_dress_binds_and_mult_capped():
    # Decimal/Fraction losses were dropped as junk: an all-loss
    # book read cold-start 1% instead of the floor.
    assert sim.kelly_fast([Decimal(-1)] * 30) == \
        pytest.approx(0.005)
    assert sim.kelly_fast([Fraction(-1)] * 30) == \
        pytest.approx(0.005)
    honest = [1.5] * 15 + [-1.0] * 15
    dressed = [Decimal("1.5")] * 15 + [Decimal(-1)] * 15
    assert sim.kelly_fast(dressed) == \
        pytest.approx(sim.kelly_fast(honest))
    assert sim.kelly_fast(honest, Decimal("0.25")) == \
        pytest.approx(sim.kelly_fast(honest))
    # Multiplier past full Kelly clamps like the live sizer:
    # a weak edge cannot be levered into the cap by mult dress.
    weak = [1.0] * 11 + [-1.0] * 9
    assert sim.kelly_fast(weak, 100) <= sim.kelly_fast(weak, 1.0)
    assert sim.kelly_fast(honest, True) <= 0.005


def test_frac_streak_and_equity_dress():
    hist = [1.5] * 30
    full = sim.frac("streak_throttle", hist, 1000, 1000, 0)
    for streak in (3, Decimal(3), Fraction(3, 1)):
        assert sim.frac("streak_throttle", hist, 1000, 1000,
                        streak) == pytest.approx(full / 2)
    # Decimal equity at peak is not a drawdown.
    assert sim.frac("dd_throttle", hist, Decimal(1000),
                    Decimal(1000), 0) == pytest.approx(
                        sim.frac("quarter_kelly_live", hist,
                                 1000, 1000, 0))
    assert sim.frac("dd_throttle", hist, Decimal(100),
                    Decimal(1000), 0) < full


def _export(tmp_path, header="time,open,high,low,close",
            rows=None, name="exp.csv"):
    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    if rows is None:
        rows = [f"{(base + timedelta(hours=i)).isoformat()},"
                "100,101,99,100" for i in range(300)]
    path = tmp_path / name
    path.write_text(header + "\n" + "\n".join(rows) + "\n")
    return path


def test_r_stream_respelled_twin_column_and_date_only(tmp_path):
    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    rows = [f"{(base + timedelta(hours=i)).isoformat()},"
            "100,101,99,100,50" for i in range(300)]
    # A respelled twin of close is a second contradictory read
    # of the same field, never an ignorable extra column.
    with pytest.raises(ValueError):
        sim.r_stream(_export(
            tmp_path, "time,open,high,low,close,Close", rows))
    with pytest.raises(ValueError):
        sim.r_stream(_export(
            tmp_path, "time,open,high,low,close,close\u200b",
            rows))
    # Date-only stamps are not M15 bar times.
    rows = [f"{(base + timedelta(days=i)).date()},"
            "100,101,99,100" for i in range(300)]
    with pytest.raises(ValueError):
        sim.r_stream(_export(tmp_path, rows=rows))
    # Honest export (extra volume column) still streams.
    rows = [f"{(base + timedelta(hours=i)).isoformat()},"
            "100,101,99,100,7" for i in range(300)]
    assert sim.r_stream(_export(
        tmp_path, "time,open,high,low,close,volume", rows))


def test_sim_secret_path_never_leaks_and_rc_wraps(tmp_path):
    missing = tmp_path / f"token={SECRET}.csv"
    with pytest.raises(ValueError) as exc:
        sim.r_stream(missing)
    assert SECRET not in str(exc.value)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), \
            contextlib.redirect_stderr(buf):
        assert sim.main(["--export", str(missing)]) == 2
        # Respelled / duplicate / dangling flags are an rc,
        # never a SystemExit escaping the rc contract.
        assert sim.main(["--exp", "x"]) == 2
        assert sim.main(["--export"]) == 2
        assert sim.main(["--export=a", "--export=b"]) == 2
        assert sim.main(["--export", "a", "--", "--export",
                         "b"]) == 2
        assert sim.main("--export x") == 2
        assert sim.main(["-h"]) == 0
    assert SECRET not in buf.getvalue()


# ------------------------------------------------------------- callbacks
def _spec():
    return SymbolSpec(name="XAUUSD", tick_value=1.0,
                      tick_size=0.01, volume_min=0.01,
                      volume_max=50.0, volume_step=0.01)


class _Exec:
    def __init__(self, acct):
        self.orders = []
        self.acct = acct

    def account_state(self):
        return self.acct

    def open_risk(self, spec):
        return (0.0, 0)

    def positions(self):
        return []

    def place_order(self, req):
        self.orders.append(req)
        return NS(ok=True, ticket=42, message="")


class _Journal:
    def __init__(self):
        self.notes = []

    def log_skip(self, **k):
        pass

    def log_open(self, **k):
        pass

    def log_note(self, *a, **k):
        self.notes.append(a[0] if a else "")


class _Guards:
    def __init__(self):
        self.kw = None

    def check_new_trade(self, **k):
        self.kw = k
        return NS(allowed=True, reason="")


def _alert(**kw):
    a = NS(alert_id="X1", instrument="XAUUSD", mode="live",
           direction=1, score=80, entry_ref=2000.0,
           invalidation=1990.0, targets=[2020.0], atr=5.0,
           bar_index=7, factors={}, direction_label="LONG",
           kind="continuation")
    for k, v in kw.items():
        setattr(a, k, v)
    return a


def _run(acct, action=AlertAction.EXECUTE, alert=None, **hkw):
    ex, px, j, g = _Exec(acct), _Exec(acct), _Journal(), _Guards()
    h = ExecutionCallbackHandler(
        executor=ex, paper_executor=px, guards=g, spec=_spec(),
        journal=j, **hkw)
    out = h.handle(action, alert or _alert())
    return out, ex.orders or px.orders, g, j


HONEST_ACCT = NS(balance=10000.0, equity=10000.0,
                 free_margin=9000.0, currency="USD")


def test_callbacks_equity_and_margin_dress():
    out, orders, _g, _j = _run(HONEST_ACCT)
    assert orders and orders[0].volume == pytest.approx(0.10)
    # Equity in drawdown: sizing on balance risked 100% of the
    # remaining equity.  The sizing base is min(balance, equity).
    _out, orders, g, _j = _run(NS(
        balance=10000.0, equity=1000.0, free_margin=500.0,
        currency="USD"))
    # 1% of equity ($10 -> 0.01 lots), not 1% of balance.
    assert orders and orders[0].volume == pytest.approx(0.01)
    assert orders[0].risk_money <= 10.0 + 1e-9
    assert g.kw["balance"] == pytest.approx(1000.0)
    # Junk/negative equity or negative free margin: refuse,
    # never size on the phantom balance beside them.
    for acct in (NS(balance=10000.0, equity=float("nan"),
                    free_margin=9000.0, currency="USD"),
                 NS(balance=10000.0, equity=-5.0,
                    free_margin=9000.0, currency="USD"),
                 NS(balance=10000.0, equity=10000.0,
                    free_margin=-1.0, currency="USD"),
                 NS(balance="10000", equity=10000.0,
                    currency="USD"),
                 NS(balance="\u0661\u0660\u0660\u0660\u0660",
                    currency="USD")):
        out, orders, _g, _j = _run(acct)
        assert orders == [] and "refused" in out, acct
    # Decimal-dress account fields bind honestly.
    _out, orders, _g, _j = _run(NS(
        balance=Decimal(10000), equity=Decimal(10000),
        free_margin=Decimal(9000), currency="USD"))
    assert orders and orders[0].volume == pytest.approx(0.10)


def test_callbacks_forged_sizing_result_never_places(monkeypatch):
    import goldenswing.execution.callbacks as CB

    forged = [
        (50.0, 0.0),        # cap lots, zero claimed risk
        (999.0, 1.0),       # past VOLUME_MAX
        (50.01, 50010.0),   # epsilon past the cap
        (0.015, 15.0),      # off the volume-step grid
        (0.001, 1.0),       # below broker minimum
        (0.02, 0.0),        # risk claim contradicts geometry
        (0.02, 99999.0),    # risk claim past budget/geometry
        ("0.02", 20.0),     # string-dress lots
    ]
    for lots, realized in forged:
        monkeypatch.setattr(
            CB, "size_for_risk",
            lambda *a, _l=lots, _r=realized, **k: NS(
                ok=True, lots=_l, realized_risk=_r,
                verdict="ok"))
        out, orders, _g, _j = _run(HONEST_ACCT)
        assert orders == [] and "refused" in out, (lots, realized)
    # Honest result (Decimal lots, geometry-true risk) places;
    # min-lot override past budget still trades (owner rule).
    monkeypatch.setattr(
        CB, "size_for_risk",
        lambda *a, **k: NS(ok=True, lots=Decimal("0.01"),
                           realized_risk=Decimal(10),
                           verdict="ok"))
    _out, orders, _g, _j = _run(NS(
        balance=100.0, equity=100.0, free_margin=90.0,
        currency="USD"))
    assert orders and orders[0].volume == pytest.approx(0.01)


def test_callbacks_secret_never_in_sizing_text():
    # Risk11b: a present currency must prove USD — a
    # secret-shaped currency is foreign-scale money and
    # refuses, and the refusal/journal text never leaks it.
    acct = NS(balance=10000.0, equity=10000.0,
              free_margin=9000.0, currency=f"token={SECRET}")
    out, orders, _g, j = _run(
        acct, alert=_alert(direction_label=f"token={SECRET}"))
    assert orders == [] and "refused" in out
    assert SECRET not in out
    assert all(SECRET not in n for n in j.notes)
    # Honest USD account: a secret-shaped direction label is
    # display text only — the order places and the secret is
    # redacted from sizing text and journal alike.
    out, orders, _g, j = _run(
        HONEST_ACCT,
        alert=_alert(direction_label=f"token={SECRET}"))
    assert orders and SECRET not in out
    assert all(SECRET not in n for n in j.notes)
    # Mutated secret-shaped config label is redacted in the
    # refusal/journal text too.
    ex, px, j, g = (_Exec(HONEST_ACCT), _Exec(HONEST_ACCT),
                    _Journal(), _Guards())
    h = ExecutionCallbackHandler(
        executor=ex, paper_executor=px, guards=g, spec=_spec(),
        journal=j, fixed_lots=0.01)
    h.fixed_lots = f"token={SECRET}"
    out = h.handle(AlertAction.PAPER, _alert())
    assert SECRET not in out
    assert all(SECRET not in n for n in j.notes)


# ---------------------------------------------------------------- funnel
def test_funnel_junk_sizing_fields_not_fact():
    dec = {"result": "accepted", "order_result": "filled",
           "lots": 9999, "risk_money": -5, "margin": "lots",
           "balance": float("nan"), "risk_pct": 5.0,
           "volume": True, "free_margin": "9000"}
    out = F.terminal_decision(dec)
    for key in ("lots", "risk_money", "margin", "balance",
                "risk_pct", "volume", "free_margin"):
        assert out.get(key) is None, key
    # Honest sizing fields survive as recorded fact.
    dec = {"result": "accepted", "order_result": "filled",
           "lots": 0.10, "risk_money": 100.0, "risk_pct": 0.01,
           "free_margin": 9000.0}
    out = F.terminal_decision(dec)
    assert out["lots"] == pytest.approx(0.10)
    assert out["risk_money"] == pytest.approx(100.0)


def test_funnel_respelled_twin_never_orders():
    # A respelled twin of a verdict field is a second,
    # contradictory read — unresolved, never a clean fill.
    for twin in ("result\u200b", "Result", "order_result ",
                 "execution_eligible\u200b", "reason_code\u200b"):
        dec = {"result": "accepted", "order_result": "filled",
               "execution_eligible": True, twin: "refused"}
        assert F.decision_bucket(dec) == "unresolved", twin
        out = F.terminal_decision(dec)
        assert F.decision_bucket(out) != "ordered", twin
    # Exact refusal still refuses; honest fill still orders.
    assert F.decision_bucket(
        {"result": "refused",
         "reason_code": "gate.solvency"}) == "refused"
    assert F.decision_bucket(
        {"result": "accepted",
         "order_result": "filled"}) == "ordered"


def test_funnel_secret_never_rides_record():
    dec = {"result": "accepted", "order_result": "filled",
           "margin": f"token={SECRET}",
           "reason": f"margin token={SECRET} mirror {MIRROR}"}
    assert SECRET not in str(F.terminal_decision(dec))
    blk = F.assessment_block(
        outcome="candidate_emitted",
        decision={"result": "accepted",
                  "order_result": "filled",
                  "reason": f"token={SECRET}"},
        evidence={"supporting": [f"token={SECRET} lots 9.99"]},
        overlay={"sizing": {"lots": 9999, "token": SECRET},
                 "margin_detail": f"token={SECRET}"})
    assert SECRET not in str(blk)
    # Junk lots in an overlay sizing block are not fact either.
    assert blk["sizing"].get("lots") is None


def test_composed_rehearsal():
    # Sim population -> Kelly -> callback sizing -> funnel
    # record: one honest chain, junk at each seam refused.
    hist = [1.5, -1.0] * 20
    frac = sim.kelly_fast(hist)
    assert 0.005 < frac <= 0.02
    out, orders, _g, _j = _run(HONEST_ACCT)
    assert orders and "0.10 lots" in out
    dec = {"result": "accepted", "order_result": "filled",
           "lots": orders[0].volume,
           "risk_money": orders[0].risk_money,
           "risk_pct": frac}
    assert F.decision_bucket(dec) == "ordered"
    assert F.terminal_decision(dec)["lots"] == \
        pytest.approx(0.10)
