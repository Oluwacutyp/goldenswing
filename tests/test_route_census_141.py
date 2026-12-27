"""141-route census enforcement: declarations must agree.

139 registered + hot_scalp/arrival_zone connected = 141 live
order paths.  The scope pin counted; this enforces agreement
between book_evaluation groups, CONNECTED_ORDER_ROUTES labels,
and per-playbook route resolution, with tamper cases named.

Agreement alone cannot see a renamed playbook or swapped labels
(both declarations move together), so the exact surface is also
pinned by hash below: any registry rename, reorder, or label
change breaks the pin and must be re-pinned deliberately in the
same change that legitimately moves the surface.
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

# Pinned from the real registry declarations (139 registered +
# 2 connected = 141).  Re-pin only with a deliberate surface
# change; a mismatch here is the census doing its job.
_PINNED_REGISTRY_ORDER_HASH = (
    "3f6074393fb11dcfd4c4dbb770ecfb4c4df3a6efd890c59c1f291c44d1b5dbd9")
_PINNED_SURFACE_HASH = (
    "0fe85a914ad2342a7d6e45115ab9ec73a2fb86ab1d0f7f0fc6da02e9d0675997")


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
    assert len(manifest["connected"]) == 2
    assert manifest["total"] == 139 + 2 == 141
    assert manifest["expected_total"] == 141
    assert manifest["connected_labels"] == {
        "hot_scalp": "hot_scalp_promotion",
        "arrival_zone": "resting_limit"}
    assert manifest["registry_order_hash"] == (
        _PINNED_REGISTRY_ORDER_HASH), manifest
    assert manifest["surface_hash"] == _PINNED_SURFACE_HASH, manifest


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
    assert base == _PINNED_SURFACE_HASH
    renamed = _census(registry_names=["renamed_xyz"] + _NAMES[1:],
                      route_labels={"renamed_xyz": _LABELS[_NAMES[0]],
                                    **{n: _LABELS[n]
                                       for n in _NAMES[1:]}})
    # Agreement alone still passes a rename; the pin is what
    # catches it, so the hash must move off the pinned value.
    assert renamed["surface_hash"] != _PINNED_SURFACE_HASH
    assert renamed["registry_order_hash"] != (
        _PINNED_REGISTRY_ORDER_HASH)
    assert _census()["surface_hash"] == base


def test_swapped_labels_break_the_pinned_surface_hash():
    distinct = [n for n in _NAMES
                if _LABELS[n] != _LABELS[_NAMES[0]]]
    assert distinct, "registry labels are all identical"
    other = distinct[0]
    labels = dict(_LABELS)
    labels[_NAMES[0]], labels[other] = labels[other], labels[_NAMES[0]]
    swapped = _census(route_labels=labels)
    assert swapped["surface_hash"] != _PINNED_SURFACE_HASH


def test_expected_total_override_cannot_shrink_below_141():
    # A 3-route surface judged against a caller-shrunk
    # expectation must not come back ok.
    small = _census(registry_names=_NAMES[:1],
                    route_labels={_NAMES[0]: _LABELS[_NAMES[0]]},
                    expected_total=3)
    assert not small["ok"], small
    assert small["expected_total"] == 141
    assert any("expected_total override refused" in f
               and "141" in f for f in small["findings"]), small
    # Even on the full surface, a sub-floor or non-int override
    # is refused by name rather than honoured.
    for bad in (140, 0, -1, "141", 141.0, True, None, [141]):
        manifest = _census(expected_total=bad)
        assert not manifest["ok"], (bad, manifest)
        assert any("expected_total override refused" in f
                   for f in manifest["findings"]), (bad, manifest)


def test_expected_connected_override_cannot_rename_routes():
    manifest = _census(expected_connected=("hot_scalp", "other"))
    assert not manifest["ok"], manifest
    assert any("expected_connected override refused" in f
               for f in manifest["findings"]), manifest


def test_malformed_registry_names_named_not_crashing():
    for bad in ("", "   ", 123, None, ["unhashable"], {"x": 1},
                f" {_NAMES[0]}"):
        manifest = _census(registry_names=_NAMES[:-1] + [bad])
        assert not manifest["ok"], (bad, manifest)
        assert any("registry name at index 138 is not a "
                   "non-empty string" in f
                   for f in manifest["findings"]), (bad, manifest)


def test_malformed_route_labels_named():
    for bad in (123, "", "   ", ["unhashable"], {"x": 1}):
        labels = dict(_LABELS)
        labels[_NAMES[0]] = bad
        manifest = _census(route_labels=labels)
        assert not manifest["ok"], (bad, manifest)
        assert any("is not a non-empty string" in f
                   for f in manifest["findings"]), (bad, manifest)
    # The connected labels carry the same type discipline.
    for bad in (123, "", ["unhashable"]):
        routes = dict(CONNECTED_ORDER_ROUTES)
        routes["hot_scalp"] = bad
        manifest = _census(connected_routes=routes)
        assert not manifest["ok"], (bad, manifest)
        assert any("connected route" in f
                   and ("non-empty string" in f or "no label" in f)
                   for f in manifest["findings"]), (bad, manifest)


def test_wrong_connected_group_key_and_label_named():
    routes = ("hot_scalp", "arrival_zone")
    wrong_key = _census(connected_groups=(
        ("bogus", "connected routes", routes),))
    assert not wrong_key["ok"], wrong_key
    assert any("connected group key mismatch" in f
               for f in wrong_key["findings"]), wrong_key
    wrong_label = _census(connected_groups=(
        ("connected", "bogus label", routes),))
    assert not wrong_label["ok"], wrong_label
    assert any("connected group label mismatch" in f
               for f in wrong_label["findings"]), wrong_label
    for bad_group in ((123, "connected routes", routes),
                      ("connected", 123, routes),
                      ("connected", "connected routes",
                       ("hot_scalp", ["unhashable"])),
                      ("connected", "connected routes"),
                      "connected"):
        manifest = _census(connected_groups=(bad_group,))
        assert not manifest["ok"], (bad_group, manifest)
        assert manifest["findings"], (bad_group, manifest)


def test_unregistered_label_declaration_named():
    labels = dict(_LABELS)
    labels["not_a_playbook_xyz"] = "some_route"
    manifest = _census(route_labels=labels)
    assert not manifest["ok"], manifest
    assert any("unregistered name" in f
               for f in manifest["findings"]), manifest
