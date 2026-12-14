"""Live degenerate audit (lane-live2): management/opposing/zones
must fail closed on corrupt inputs — never fabricate a stop,
target, or crash the refresh on a torn zone book."""
import math

from goldenswing.live.management import evaluate_management
from goldenswing.live.opposing import adjust_tps
from goldenswing.live.zones import ZoneStore

NAN = float("nan")
INF = float("inf")


def test_management_nan_geometry_no_action():
    a = evaluate_management(plan={}, direction=1, entry_price=NAN,
                            stop=NAN, current_price=INF,
                            elapsed_h1=3, atr=NAN)
    assert a.new_sl is None
    assert a.exit is None
    assert not a.partials and not a.breakeven


def test_management_nan_current_price_no_action():
    a = evaluate_management(plan={"tp1": 3710.0}, direction=1,
                            entry_price=3700.0, stop=3690.0,
                            current_price=NAN, elapsed_h1=3, atr=5.0)
    assert a.new_sl is None and a.exit is None and not a.partials


def test_management_junk_plan_no_crash():
    a = evaluate_management(plan=None, direction=1,
                            entry_price=3700.0, stop=3690.0,
                            current_price=3701.0, elapsed_h1=1, atr=5.0)
    assert a.new_sl is None or math.isfinite(a.new_sl)


def test_adjust_tps_degenerate_no_runner_no_nonfinite():
    out = adjust_tps(tp1=NAN, tp2=INF, tp3=None, tp1_pct=NAN,
                     tp2_pct=0.5, tp3_pct=0.0, entry_price=3700.0,
                     stop=NAN, direction=1, opposing=None, atr=NAN)
    assert out["allow_runner"] is False
    for k in ("tp1", "tp2", "tp3"):
        assert out[k] is None or math.isfinite(out[k])


def test_adjust_tps_nan_opposing_level():
    out = adjust_tps(tp1=3710.0, tp2=3720.0, tp3=3730.0,
                     tp1_pct=0.5, tp2_pct=0.25, tp3_pct=0.25,
                     entry_price=3700.0, stop=3690.0, direction=1,
                     opposing={"level": NAN, "tier": "GREEN"}, atr=5.0)
    assert out["tp2"] == 3720.0  # unchanged, not moved to nan
    assert all(v is None or math.isfinite(v)
               for v in (out["tp1"], out["tp2"], out["tp3"]))


def test_zone_store_corrupt_file_quarantined_and_rebuilt(tmp_path):
    p = tmp_path / "zones.db"
    p.write_text("{not a database")
    store = ZoneStore(p)
    assert store.active_zones() == []
    quarantined = list(tmp_path.glob("zones.db.corrupt*"))
    assert quarantined, "corrupt book must be quarantined, not lost"
