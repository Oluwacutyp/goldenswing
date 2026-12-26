"""141-route census enforcement: declarations must agree.

139 registered + hot_scalp/arrival_zone connected = 141 live
order paths.  The scope pin counted; this enforces agreement
between book_evaluation groups, CONNECTED_ORDER_ROUTES labels,
and per-playbook route resolution, with tamper cases named.
"""
from goldenswing.execution.book_evaluation import CONNECTED_GROUPS
from goldenswing.execution.playbook_registry import (
    CONNECTED_ORDER_ROUTES,
    PLAYBOOK_REGISTRY,
    order_route_for,
)
from goldenswing.execution.route_census import build_route_census

_NAMES = [spec.name for spec in PLAYBOOK_REGISTRY]
_LABELS = {name: order_route_for(name) for name in _NAMES}


def _census(**over):
    kw = dict(registry_names=_NAMES,
              connected_groups=CONNECTED_GROUPS,
              connected_routes=dict(CONNECTED_ORDER_ROUTES),
              route_labels=dict(_LABELS))
    kw.update(over)
    return build_route_census(**kw)


def test_live_surface_is_exactly_141_and_agrees():
    manifest = _census()
    assert manifest["findings"] == [], manifest
    assert manifest["registered"] == 139
    assert manifest["connected"] == ["hot_scalp", "arrival_zone"]
    assert manifest["total"] == 141
    assert manifest["connected_labels"] == {
        "hot_scalp": "hot_scalp_promotion",
        "arrival_zone": "resting_limit"}


def test_every_registered_playbook_resolves_a_label():
    assert all(_LABELS.values())
    assert order_route_for("hot_scalp") == "hot_scalp_promotion"
    assert order_route_for("arrival_zone") == "resting_limit"
    assert order_route_for("not_a_playbook_xyz") is None


def test_dropped_connected_route_is_named():
    manifest = _census(connected_groups=(
        ("connected", "connected routes", ("hot_scalp",)),))
    assert not manifest["ok"]
    assert any("disagree" in f or "140" in f
               for f in manifest["findings"]), manifest


def test_registered_connected_overlap_is_named():
    manifest = _census(registry_names=_NAMES + ["hot_scalp"])
    assert any("also registered" in f
               for f in manifest["findings"]), manifest


def test_label_collision_and_missing_label_named():
    labels = dict(_LABELS)
    labels[_NAMES[0]] = "resting_limit"
    manifest = _census(route_labels=labels)
    assert any("collides" in f for f in manifest["findings"])
    labels = dict(_LABELS)
    labels[_NAMES[0]] = None
    manifest = _census(route_labels=labels)
    assert any("no route label" in f for f in manifest["findings"])


def test_surface_hash_binds_exact_surface():
    base = _census()["surface_hash"]
    renamed = _census(registry_names=["renamed_xyz"] + _NAMES[1:])
    assert renamed["surface_hash"] != base
    assert _census()["surface_hash"] == base
